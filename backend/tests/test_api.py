import copy
import shutil

import pytest
from fastapi.testclient import TestClient

import server
from store import SEED, Store
from tests.fake_llm import FakeLLM


@pytest.fixture
def client(tmp_path):
    server.store = Store(root=tmp_path / "data", seed=SEED)
    yield TestClient(server.app)
    server.set_llm(None)


def test_seeded_agent_and_calls(client):
    agents = client.get("/api/agents").json()
    assert agents[0]["id"] == "agt_bayview"
    a = client.get("/api/agents/agt_bayview").json()
    assert a["version"] == 1 and a["lint"] == [] and len(a["scenarios"]) == 3
    assert len(client.get("/api/agents/agt_bayview/calls").json()) == 8


def test_save_creates_version_and_restore(client):
    a = client.get("/api/agents/agt_bayview").json()
    cfg = copy.deepcopy(a["config"])
    cfg["persona"] += " Extra."
    a2 = client.put("/api/agents/agt_bayview", json={"config": cfg, "message": "tweak"}).json()
    assert a2["version"] == 2 and a2["versions"][-1]["message"] == "tweak"
    # saving identical config doesn't create a version
    assert client.put("/api/agents/agt_bayview", json={"config": cfg}).json()["version"] == 2
    a3 = client.post("/api/agents/agt_bayview/restore/1").json()
    assert a3["version"] == 3 and a3["config"]["persona"] == a["config"]["persona"]


def test_invalid_save_rejected(client):
    cfg = copy.deepcopy(client.get("/api/agents/agt_bayview").json()["config"])
    cfg["initial_node"] = "nope"
    r = client.put("/api/agents/agt_bayview", json={"config": cfg})
    assert r.status_code == 422


def test_review_fix_and_accept_loop(client):
    def json_fn(messages):
        sys = messages[0]["content"]
        if sys.startswith("You are a QA analyst"):
            return {"summary": "s", "outcome": "unresolved", "issues": [
                {"title": "Missed emergency", "severity": "high", "category": "safety",
                 "node": "identify_patient", "evidence": "chest", "guideline": "1", "fix": "911"}]}
        if sys.startswith("You turn a problematic"):
            # free text is ignored and unknown ids dropped: expected results only come from the catalog
            return {"name": "Chest pain regression", "caller": "You are Bob with chest pain.",
                    "assertions": ["Says something nice"], "requirements": ["R1", "R3", "R99"],
                    "graph": {"avoid": ["confirm"]}}
        if sys.startswith("You are the Agent Copilot"):
            cfg = copy.deepcopy(server._current(server.store.get_agent("agt_bayview")))
            cfg["nodes"].append({"name": "emergency", "task_messages": [{"role": "developer", "content": "Tell them to call 911."}], "end": True})
            cfg["nodes"][1]["edges"].append({"function": "report_emergency", "description": "Emergency symptoms.", "target": "emergency"})
            return {"reply": "Added emergency path", "summary": "Add emergency escalation", "changes": ["..."], "agent": cfg, "scenarios": []}
        if sys.startswith("You grade"):
            return {"assertions": [{"n": i, "passed": True} for i in range(1, 6)], "summary": "ok"}
        if sys.startswith("You group issues"):
            ids = [line.split()[1] for line in messages[1]["content"].splitlines()[1:]]
            return {"clusters": [{"title": "No emergency path", "severity": "high", "issue_ids": ids}]}
        raise AssertionError(sys[:40])

    server.set_llm(FakeLLM(json_fn=json_fn))
    calls = client.post("/api/agents/agt_bayview/calls/review", json={}).json()
    assert all(c.get("review") for c in calls)
    issue_id = calls[0]["review"]["issues"][0]["id"]
    clusters = client.get("/api/agents/agt_bayview").json()["issue_clusters"]
    assert len(clusters) == 1 and len(clusters[0]["issue_ids"]) == 8 and clusters[0]["calls"] == 8

    p = client.post("/api/agents/agt_bayview/copilot/fix", json={"issue_ids": [issue_id]}).json()
    assert p["diff"]["nodes_added"] == ["emergency"]
    assert p["scenarios"][0]["origin"].startswith("call:")
    reqs = {r["id"]: r["text"] for r in client.get("/api/agents/agt_bayview").json()["requirements"]}
    assert p["scenarios"][0]["requirements"] == ["R1", "R3"]
    assert p["scenarios"][0]["assertions"] == [reqs["R1"], reqs["R3"]]
    assert p["scenarios"][0]["graph"] == {}      # the Copilot doesn't write graph checks either

    run = client.post("/api/agents/agt_bayview/tests/run",
                      json={"config": p["agent"], "compare_with_current": True}).json()
    assert len(run["results"]) == 3 and len(run["baseline"]) == 3

    a = client.put("/api/agents/agt_bayview", json={"config": p["agent"], "message": p["summary"],
                                                     "source": "copilot", "resolves": [issue_id]}).json()
    assert a["version"] == 2 and a["versions"][-1]["source"] == "copilot"
    call = client.get(f"/api/calls/{issue_id.split('#')[0]}").json()
    assert call["review"]["issues"][0]["status"] == "fixed"


def test_copilot_without_key(client, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    server.set_llm(None)
    r = client.post("/api/agents/agt_bayview/copilot/chat", json={"instruction": "hi"})
    assert r.status_code == 400 and "OPENAI_API_KEY" in r.json()["detail"]


def test_calls_without_caller_turns_are_not_reviewed(client):
    server.store.save_call({"agent_id": "agt_bayview", "version": 1, "source": "test_call",
                            "transcript": [{"role": "agent", "text": "Hello!", "node": "greeting"}]})
    llm = FakeLLM(json_fn=lambda m: {"summary": "s", "outcome": "resolved", "issues": [], "clusters": []})
    server.set_llm(llm)
    calls = client.post("/api/agents/agt_bayview/calls/review", json={}).json()
    silent = [c for c in calls if c["source"] == "test_call"][0]
    assert silent["review"]["issues"] == [] and "didn't say anything" in silent["review"]["summary"]
    assert len(llm.json_calls) == 8  # only the seeded calls hit the LLM


def test_editing_a_requirement_updates_every_test_that_uses_it(client):
    a = client.get("/api/agents/agt_bayview").json()
    reqs = [dict(r) for r in a["requirements"]]
    reqs[0]["text"] = "Sends emergency callers to 911 immediately"
    reqs = [r for r in reqs if r["id"] != "R12"]          # scn_human only checks R12 -> it has nothing left
    a = client.put("/api/agents/agt_bayview/requirements", json={"requirements": reqs}).json()
    emergency = next(s for s in a["scenarios"] if s["id"] == "scn_emergency")
    assert emergency["assertions"][0] == "Sends emergency callers to 911 immediately"
    human = next(s for s in a["scenarios"] if s["id"] == "scn_human")
    assert human["requirements"] == [] and human["assertions"] == [] and human["graph"]  # graph checks remain


def test_manual_test_with_catalog_text_is_linked_to_the_requirement(client):
    reqs = client.get("/api/agents/agt_bayview").json()["requirements"]
    out = client.post("/api/agents/agt_bayview/scenarios", json=[{
        "name": "Spanish caller", "caller": "Hablas español.", "requirements": ["R16"],
        "assertions": [reqs[4]["text"], "Says hola"]}]).json()
    assert out[-1]["requirements"] == ["R16", reqs[4]["id"]] and out[-1]["custom"] == ["Says hola"]
