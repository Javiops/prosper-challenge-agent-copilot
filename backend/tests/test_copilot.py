import copy
import json
from pathlib import Path

import pytest

from copilot import author, reviewer, simulator
from copilot.diff import diff_configs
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
