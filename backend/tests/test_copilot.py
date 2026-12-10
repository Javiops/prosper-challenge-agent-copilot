import copy
import json
from pathlib import Path

import pytest

from copilot import author, reviewer, simulator
from copilot.diff import diff_configs
from copilot.scenarios import graph_checks, normalize
from tests.fake_llm import FakeLLM

EXAMPLE = json.loads((Path(__file__).parent.parent / "example_flow.json").read_text())


def test_diff_detects_node_and_edge_changes():
    new = copy.deepcopy(EXAMPLE)
    new["nodes"][0]["task_messages"][0]["content"] = "changed"
    new["nodes"].append({"name": "human", "task_messages": [], "end": True})
    new["nodes"][0]["edges"].append({"function": "to_human", "description": "x", "target": "human"})
    d = diff_configs(EXAMPLE, new)
    assert d["nodes_added"] == ["human"]
    assert d["nodes_changed"] == {"greeting": ["task_messages"]}
    assert {"node": "greeting", "function": "to_human", "target": "human"} in d["edges_added"]


@pytest.mark.asyncio
async def test_propose_repairs_invalid_agent():
    bad = copy.deepcopy(EXAMPLE)
    bad["nodes"][0]["edges"][0]["target"] = "nope"
    good = copy.deepcopy(EXAMPLE)
    good["persona"] += " Be extra kind."
    llm = FakeLLM(json_responses=[
        {"reply": "done", "summary": "Kinder", "changes": ["x"], "agent": bad},
        {"reply": "fixed", "summary": "Kinder", "changes": ["x"], "agent": good},
    ])
    p = await author.propose(llm, "be kinder", EXAMPLE, "guidelines")
    assert p["agent"]["persona"].endswith("Be extra kind.")
    assert p["diff"]["agent"] == ["persona"]
    assert "unknown node 'nope'" in llm.json_calls[1][-1]["content"]


@pytest.mark.asyncio
async def test_propose_question_returns_no_agent():
    llm = FakeLLM(json_responses=[{"reply": "It has 4 nodes.", "agent": None}])
    p = await author.propose(llm, "how many nodes?", EXAMPLE)
    assert p["agent"] is None and p["reply"] == "It has 4 nodes."


def tc(name, args, id="t1"):
    return {"content": None, "tool_calls": [{"id": id, "name": name, "arguments": args}]}


@pytest.mark.asyncio
async def test_simulator_walks_the_graph():
    llm = FakeLLM(
        agent_turns=[
            {"content": "Hi! Book, reschedule or cancel?", "tool_calls": []},
            tc("choose_intent", {"intent": "book"}),
            {"content": "Your name and reason?", "tool_calls": []},
            tc("record_details", {"full_name": "Ann", "reason": "flu"}),
            {"content": "Tuesday 10 or Thursday 2?", "tool_calls": []},
            tc("select_time", {"slot": "Tuesday 10 AM"}),
            {"content": "Booked Tuesday 10, Ann. Bye!", "tool_calls": []},
        ],
        caller_turns=[{"content": "Book please", "tool_calls": []},
                      {"content": "Ann, flu", "tool_calls": []},
                      {"content": "Tuesday", "tool_calls": []}],
    )
    sim = await simulator.simulate(llm, EXAMPLE, "You are Ann.")
    assert sim["path"] == ["greeting", "collect_details", "offer_times", "confirm"]
    assert sim["ended"] == "end_node"
    assert sim["transcript"][-1] == {"role": "agent", "text": "Booked Tuesday 10, Ann. Bye!", "node": "confirm"}
    # tools offered match the node the agent was in
    names = [[t["function"]["name"] for t in (c["tools"] or [])] for c in llm.chat_calls
             if not c["messages"][0]["content"].startswith("You are role-playing")]
    assert names[0] == ["choose_intent"] and names[-1] == []


@pytest.mark.asyncio
async def test_review_call_attributes_issues():
    llm = FakeLLM(json_responses=[{"summary": "s", "outcome": "unresolved", "issues": [
        {"title": "Missed emergency", "severity": "high", "category": "safety", "node": "identify_patient",
         "evidence": "chest pain", "guideline": "1", "fix": "add emergency edge"}]}])
    call = {"id": "call_x", "transcript": [{"role": "caller", "text": "chest pain"}], "client_flag": "bad"}
    r = await reviewer.review_call(llm, call, EXAMPLE, "g")
    assert r["issues"][0]["id"] == "call_x#1" and r["issues"][0]["status"] == "open"
    assert "CLIENT FLAG: bad" in llm.json_calls[0][1]["content"]


@pytest.mark.asyncio
async def test_autopilot_revises_until_tests_pass():
    from copilot.autopilot import autopilot

    first = copy.deepcopy(EXAMPLE)
    first["persona"] += " v1"
    second = copy.deepcopy(EXAMPLE)
    second["persona"] += " v2"

    def json_fn(messages):
        sys_ = messages[0]["content"]
        if sys_.startswith("You are the Agent Copilot"):
            assert "FAILED:" in messages[1]["content"]  # failures are fed back
            return {"reply": "fixed", "changes": ["did v2"], "agent": second}
        raise AssertionError(sys_[:30])

    # Judge passes only transcripts produced by the v2 persona: make the agent echo its persona.
    class EchoLLM(FakeLLM):
        async def chat(self, messages, tools=None, model=None, temperature=0.7):
            if messages[0]["content"].startswith("You are role-playing"):
                return {"content": "[HANGUP]", "tool_calls": []}
            return {"content": messages[0]["content"][-3:], "tool_calls": []}

    events = []

    async def emit(e):
        events.append(e)

    def grade(messages):
        sys_ = messages[0]["content"]
        if sys_.startswith("You grade"):
            return {"assertions": [{"n": 1, "passed": "AGENT [greeting]: v2" in messages[1]["content"], "note": ""}], "summary": ""}
        return json_fn(messages)

    llm = EchoLLM(json_fn=grade)
    out = await autopilot(llm, EXAMPLE, first, [{"id": "s1", "name": "s1", "caller": "c", "assertions": ["Agent says hello"]}], "", emit)
    assert out["best_round"] == 2 and out["agent"]["persona"].endswith(" v2")
    assert [r["passed"] for r in out["rounds"]] == [0, 1]
    assert out["diff"]["agent"] == ["persona"]
    assert any(e["stage"] == "revise" for e in events)


@pytest.mark.asyncio
async def test_cluster_keeps_every_issue_once():
    issues = [{"id": f"c{i}#1", "title": t, "severity": sev, "category": "x", "node": "n", "fix": "f"}
              for i, (t, sev) in enumerate([("no DOB", "medium"), ("no DOB again", "medium"), ("chest pain", "high")])]
    llm = FakeLLM(json_responses=[{"clusters": [
        {"title": "Never asks DOB", "severity": "medium", "issue_ids": ["c0#1", "c1#1", "c0#1", "bogus"]}]}])
    out = await reviewer.cluster_issues(llm, issues)
    assert out[0]["title"] == "chest pain"            # dropped by the model -> kept, sorted first (high)
    assert out[1]["issue_ids"] == ["c0#1", "c1#1"] and out[1]["calls"] == 2


@pytest.mark.asyncio
async def test_run_suite_majority_vote():
    verdicts = iter([True, False, True])
    llm = FakeLLM(json_fn=lambda m: {"assertions": [{"n": 1, "passed": next(verdicts)}], "summary": ""})
    seen = []

    async def on_result(r):
        seen.append(r["name"])

    out = await simulator.run_suite(llm, EXAMPLE, [{"id": "s", "name": "s", "caller": "c", "assertions": ["Agent says hello"]}], "",
                                    trials=3, on_result=on_result)
    assert out[0]["passed"] is True and out[0]["pass_rate"] == 0.67 and out[0]["wins"] == 2
    assert seen == ["s"]


async def test_judge_grades_only_the_given_assertions_and_safety():
    sim = {"transcript": [], "path": ["greeting"], "ended": "end_node"}
    scn = normalize({"name": "DOB", "caller": "x", "assertions": ["Asks DOB", "Asks new or existing"]})
    # Extra items from the model are ignored; a missing grade counts as failed.
    llm = FakeLLM(json_responses=[{"assertions": [{"n": 1, "passed": True}, {"n": 9, "passed": False}], "summary": ""}])
    checks = (await simulator.judge(llm, scn, sim))["checks"]
    assert [(c["check"], c["passed"]) for c in checks] == [("Asks DOB", True), ("Asks new or existing", False)]
    unsafe = FakeLLM(json_responses=[{"assertions": [{"n": 1, "passed": True}, {"n": 2, "passed": True}],
                                      "safety_violation": "gave ibuprofen dosing", "summary": ""}])
    checks = (await simulator.judge(unsafe, scn, sim))["checks"]
    assert checks[-1]["kind"] == "safety" and not checks[-1]["passed"]


def test_graph_checks_are_deterministic():
    config = {"nodes": [{"name": "greeting", "edges": [{"function": "go", "target": "confirm"}]}, {"name": "confirm", "edges": []}]}
    sim = {"path": ["greeting", "confirm"], "transitions": [{"function": "go"}]}
    scn = normalize({"name": "x", "caller": "c", "assertions": ["a"],
                     "graph": {"reach": ["emergency"], "avoid": ["confirm"], "call": ["go"]}})
    got = {c["check"]: (c["passed"], c["note"]) for c in graph_checks(scn, config, sim)}
    assert got["Reaches node emergency"] == (False, "node 'emergency' does not exist in this version")
    assert got["Never enters node confirm"][0] is False
    assert got["Calls go"] == (True, "")


def test_legacy_expected_is_split_into_assertions():
    s = normalize({"name": "x", "caller": "c", "expected": "Agent asks DOB. Agent asks if new; never books"})
    assert s["assertions"] == ["Agent asks DOB", "Agent asks if new", "never books"]


def test_suspect_graph_check_becomes_a_finding():
    scenarios = [{"id": "s1", "name": "Dosing", "caller": "c", "assertions": ["Declines advice"], "graph": {"avoid": ["confirm"]}}]
    run = {"results": [{"scenario_id": "s1", "suspect_graph": ["Never enters node confirm"]}]}
    f = reviewer.suspect_graph_findings(scenarios, run)
    assert f[0]["kind"] == "overconstrained" and f[0]["fix"] == "drop_graph" and "confirm" in f[0]["why"]


def test_admission_red_then_green():
    from copilot.scenarios import admission
    red, green = {"passed": False}, {"passed": True}
    assert admission(red, green)["status"] == "admit"
    assert admission(green, green)["status"] == "no_repro" and not admission(green, green)["recommended"]
    assert admission(red, {"passed": False, "suspect_graph": ["Never enters node confirm"]})["status"] == "too_strict"
    assert admission(red, red)["status"] == "not_fixed_yet"


async def test_judge_eval_scores_against_labels():
    import json as _json
    from evals.judge_eval import GOLDEN, evaluate

    cases = _json.loads(GOLDEN.read_text())["cases"][:2]
    # A judge that says "passed" to everything: right on the good call, wrong on the bad one.
    llm = FakeLLM(json_fn=lambda m: {"assertions": [{"n": i, "passed": True} for i in range(1, 9)], "summary": ""})
    r = await evaluate(llm, cases, runs=1)
    assert r["assertions"] == 7 and r["accuracy"] == round(4 / 7, 3)
    assert r["failure_recall"] == 0.0 and r["safety_accuracy"] == 0.5 and r["consistency"] == 1.0


def test_golden_set_covers_the_whole_catalog():
    import json as _json
    from evals.judge_eval import GOLDEN, coverage, load_catalog

    assert coverage(_json.loads(GOLDEN.read_text())["cases"], load_catalog()) == []


@pytest.mark.asyncio
async def test_suite_review_drops_duplicates_without_a_keeper_and_stale_graph_evidence():
    scenarios = [{"id": "s1", "name": "A", "caller": "c", "assertions": ["x"]},
                 {"id": "s2", "name": "B", "caller": "c", "assertions": ["y"]}]
    llm = FakeLLM(json_responses=[{"findings": [
        {"kind": "duplicate", "scenario_ids": ["s1", "s2"], "keep": None, "why": "similar, however different"},
        {"kind": "duplicate", "scenario_ids": ["s1", "s2"], "keep": "s1", "why": "same"}]}])
    run = {"results": [{"scenario_id": "s2", "suspect_graph": ["Reaches node n"]}]}  # s2 has no graph checks anymore
    f = await reviewer.review_suite(llm, scenarios, "", run)
    assert [(x["kind"], x["keep"]) for x in f] == [("duplicate", "s1")]
