import copy
import json
from pathlib import Path

import pytest

from agent_builder import AgentBuilder, AgentConfig, lint

EXAMPLE = json.loads((Path(__file__).parent.parent / "example_flow.json").read_text())


def issues(cfg):
    return [(i.level, i.message) for i in lint(AgentConfig.from_dict(cfg))]


def test_example_is_clean():
    assert issues(EXAMPLE) == []
    assert AgentBuilder.from_dict(EXAMPLE).build_initial_node()["name"] == "greeting"


def test_unknown_target_is_error():
    cfg = copy.deepcopy(EXAMPLE)
    cfg["nodes"][0]["edges"][0]["target"] = "nowhere"
    with pytest.raises(ValueError, match="unknown node 'nowhere'"):
        AgentBuilder.from_dict(cfg)


def test_warnings_for_dead_end_and_unreachable():
    cfg = copy.deepcopy(EXAMPLE)
    cfg["nodes"].append({"name": "orphan", "task_messages": [{"role": "developer", "content": "x"}]})
    msgs = [m for lvl, m in issues(cfg) if lvl == "warning"]
    assert any("can't be reached" in m for m in msgs)
    assert any("no transitions" in m for m in msgs)
    AgentBuilder.from_dict(cfg)  # warnings don't block


def test_required_must_be_defined():
    cfg = copy.deepcopy(EXAMPLE)
    cfg["nodes"][0]["edges"][0]["required"] = ["missing"]
    assert any(lvl == "error" and "requires 'missing'" in m for lvl, m in issues(cfg))


@pytest.mark.asyncio
async def test_transition_hook_called():
    seen = []

    async def hook(src, edge, args):
        seen.append((src, edge.target, args))

    b = AgentBuilder.from_dict(EXAMPLE, on_transition=hook)
    fn = b.build_initial_node()["functions"][0]

    class FM:
        state = {}

    result, next_node = await fn.handler({"intent": "book"}, FM())
    assert next_node["name"] == "collect_details"
    assert seen == [("greeting", "collect_details", {"intent": "book"})]
