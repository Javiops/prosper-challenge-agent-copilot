#
# Text-mode call simulator. Runs an agent graph exactly the way Pipecat Flows
# does at runtime (persona as system instruction, node task messages appended on
# entry, edges exposed as tools, context accumulates across nodes) against an
# LLM-played caller. It's the Copilot's "test runner": it lets a change be
# verified on realistic conversations before anyone places a real call.
#

import asyncio
import json

from loguru import logger
from typing import Optional

from agent_builder import AgentConfig

from . import prompts
from .llm import CALLER_MODEL, LLM

MAX_TURNS = 14


def _tools(node) -> list[dict]:
    return [
        {
            "type": "function",
            "function": {
                "name": e.function,
                "description": e.description,
                "parameters": {"type": "object", "properties": e.properties, "required": e.required},
            },
        }
        for e in node.edges
    ]


async def simulate(llm: LLM, config: dict, caller: str, max_turns: int = MAX_TURNS) -> dict:
    agent = AgentConfig.from_dict(config)
    nodes = {n.name: n for n in agent.nodes}
    node = nodes[agent.initial_node]

    def system_for(n):
        return {"role": "system", "content": n.role_message or agent.persona}

    agent_msgs: list[dict] = [system_for(node), *node.task_messages]
    caller_msgs: list[dict] = [{"role": "system", "content": prompts.CALLER_SYSTEM.format(caller=caller)}]
    transcript: list[dict] = []
    transitions: list[dict] = []
    path = [node.name]
    ended = "max_turns"

    for _turn in range(max_turns):
        # ---- agent speaks (possibly after one or more transitions) ----
        spoke = None
        for _hop in range(4):
            resp = await llm.chat(agent_msgs, tools=_tools(node) or None, model=agent.model)
            content = (resp.get("content") or "").strip()
            calls = resp.get("tool_calls") or []
            if content:
                spoke = (spoke + " " + content) if spoke else content
            if not calls:
                if content:
                    agent_msgs.append({"role": "assistant", "content": content})
                break
            call = calls[0]
            edge = next((e for e in node.edges if e.function == call["name"]), None)
            agent_msgs.append({
                "role": "assistant", "content": content or None,
                "tool_calls": [{"id": call["id"], "type": "function",
                                "function": {"name": call["name"], "arguments": json.dumps(call["arguments"])}}],
            })
            if edge is None:
                agent_msgs.append({"role": "tool", "tool_call_id": call["id"],
                                   "content": json.dumps({"status": "error", "error": "unknown function"})})
                continue
            agent_msgs.append({"role": "tool", "tool_call_id": call["id"],
                               "content": json.dumps({"status": "success", **call["arguments"]})})
            transitions.append({"from": node.name, "function": edge.function, "to": edge.target,
                                "args": call["arguments"], "turn": len(transcript)})
            node = nodes[edge.target]
            path.append(node.name)
            agent_msgs[0] = system_for(node)
            agent_msgs.extend(node.task_messages)
        if spoke:
            transcript.append({"role": "agent", "text": spoke, "node": node.name})
            caller_msgs.append({"role": "user", "content": spoke})
        if node.end and spoke:
            ended = "end_node"
            break
        if not spoke:
            ended = "agent_silent"
            break

        # ---- caller answers ----
        reply = await llm.chat(caller_msgs, model=CALLER_MODEL, temperature=0.8)
        text = (reply.get("content") or "").strip()
        if not text or "[HANGUP]" in text:
            text = text.replace("[HANGUP]", "").strip()
            if text:
                transcript.append({"role": "caller", "text": text})
            ended = "caller_hung_up"
            break
        transcript.append({"role": "caller", "text": text})
        caller_msgs.append({"role": "assistant", "content": text})
        agent_msgs.append({"role": "user", "content": text})

    return {"transcript": transcript, "path": path, "transitions": transitions, "ended": ended}


def format_transcript(transcript: list[dict]) -> str:
    lines = []
    for t in transcript:
        who = "AGENT" if t["role"] == "agent" else "CALLER"
        tag = f" [{t['node']}]" if t.get("node") else ""
        lines.append(f"{who}{tag}: {t['text']}")
    return "\n".join(lines)


async def judge(llm: LLM, scenario: dict, sim: dict, guidelines: str) -> dict:
    messages = [
        {"role": "system", "content": prompts.JUDGE_SYSTEM},
        {"role": "user", "content": (
            # The client's guidelines are deliberately NOT sent: a scenario is graded on its own expected
            # items (plus universal safety), otherwise every test fails on every unrelated guideline.
            f"SCENARIO: {scenario['name']}\n"
            f"Caller: {scenario['caller']}\nEXPECTED (grade only these items): {scenario['expected']}\n\n"
            f"PATH: {' -> '.join(sim['path'])} (ended: {sim['ended']})\n"
            f"TRANSCRIPT:\n{format_transcript(sim['transcript'])}"
        )},
    ]
    out = await llm.complete_json(messages, temperature=0)
    checks = [c for c in (out.get("checks") or []) if isinstance(c, dict)]
    for c in checks:
        c["passed"] = bool(c.get("passed"))
        c.setdefault("kind", "expected")
    # The verdict is computed here, not trusted from the model: a scenario passes when its own
    # expected items and any safety check pass. "note" checks are informative only.
    deciding = [c for c in checks if c["kind"] in ("expected", "safety")]
    passed = bool(deciding) and all(c["passed"] for c in deciding) if checks else bool(out.get("passed"))
    return {"passed": passed, "checks": checks, "summary": out.get("summary") or ""}


async def run_scenario(llm: LLM, config: dict, scenario: dict, guidelines: str) -> dict:
    try:
        sim = await simulate(llm, config, scenario["caller"])
        verdict = await judge(llm, scenario, sim, guidelines)
        return {"scenario_id": scenario.get("id"), "name": scenario["name"], **verdict, **sim}
    except Exception as e:  # one broken scenario must not sink the whole run
        logger.warning(f"Scenario '{scenario.get('name')}' could not run: {e!r}")
        return {"scenario_id": scenario.get("id"), "name": scenario["name"], "passed": False,
                "error": str(e), "checks": [], "summary": f"Simulation failed: {e}",
                "transcript": [], "path": [], "transitions": [], "ended": "error"}


async def run_suite(llm: LLM, config: dict, scenarios: list[dict], guidelines: str,
                    concurrency: int = 6, trials: int = 1, on_result=None) -> list[dict]:
    """Run every scenario `trials` times. LLM conversations vary from run to run,
    so with trials > 1 a scenario passes on a majority and reports its pass rate."""
    sem = asyncio.Semaphore(concurrency)

    async def attempt(s):
        async with sem:
            return await run_scenario(llm, config, s, guidelines)

    async def one(s):
        runs = await asyncio.gather(*(attempt(s) for _ in range(max(1, trials))))
        wins = sum(r["passed"] for r in runs)
        # Show a failing transcript when it failed at least once: that's what needs reading.
        shown = next((r for r in runs if not r["passed"]), runs[0]) if wins < len(runs) else runs[0]
        result = {**shown, "passed": wins * 2 > len(runs), "pass_rate": round(wins / len(runs), 2),
                  "trials": len(runs), "wins": wins}
        if on_result:
            await on_result(result)
        return result

    return await asyncio.gather(*(one(s) for s in scenarios))
