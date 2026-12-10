#
# Autopilot: the Copilot's agentic loop, like a coding agent that runs the tests
# and keeps fixing until they pass.
#
#   proposal -> simulate the whole suite -> read the failures -> revise -> ...
#
# It stops when every scenario passes, when a round brings no improvement, or
# after `max_rounds`. The best round wins (most scenarios passing). Nothing is
# applied: the result is still a proposal the user accepts or rejects.
#

import json
from typing import Awaitable, Callable, Optional

from agent_builder import AgentConfig, lint

from .author import propose
from .diff import diff_configs, summarize
from .llm import LLM
from .simulator import format_transcript, run_suite

Emit = Callable[[dict], Awaitable[None]]


def _failure_report(results: list[dict]) -> str:
    parts = []
    for r in results:
        if r["passed"]:
            continue
        failed_checks = [c for c in r.get("checks", []) if not c.get("passed")]
        checks = "\n".join(f"  - {c['check']}: {c.get('note', '')}" for c in failed_checks)
        transcript = format_transcript(r.get("transcript", []))
        if len(transcript) > 2500:
            transcript = transcript[:2500] + "\n  ..."
        caveat = ("\nNOTE: every assertion passed; only a graph check failed, which may be too strict. "
                  "Do not change the agent just to take a specific path.\n") if r.get("suspect_graph") else ""
        parts.append(
            f"FAILED: {r['name']}\nJudge: {r.get('summary', '')}\n{checks}{caveat}\n"
            f"Path: {' -> '.join(r.get('path', []))} (ended: {r.get('ended')})\nTranscript:\n{transcript}"
        )
    return "\n\n---\n\n".join(parts)


async def autopilot(
    llm: LLM,
    base: dict,
    proposal_agent: dict,
    scenarios: list[dict],
    guidelines: str,
    emit: Emit,
    max_rounds: int = 3,
    goal: str = "",
    trials: int = 1,
    verified: Optional[dict] = None,
) -> dict:
    """base: the agent before the change; proposal_agent: the first candidate."""
    async def say(stage: str, message: str, **extra):
        await emit({"stage": stage, "message": message, **extra})

    reuse = verified if verified and len(verified.get("results") or []) == len(scenarios) and verified.get("baseline") else None
    if reuse:
        await say("baseline", "Reusing the verification you just ran as the reference and round 1…")
        baseline = reuse["baseline"]
    else:
        await say("baseline", f"Simulating {len(scenarios)} scenario(s) on the current version for reference…")
        baseline = await run_suite(llm, base, scenarios, guidelines, trials=trials)
    base_pass = sum(r["passed"] for r in baseline)
    await say("baseline_done", f"Current version: {base_pass}/{len(scenarios)} passing.", passed=base_pass, total=len(scenarios))

    rounds: list[dict] = []
    candidate = proposal_agent
    best: Optional[dict] = None
    notes: list[str] = []

    for i in range(1, max_rounds + 1):
        if i == 1 and reuse:
            results = reuse["results"]
        else:
            await say("simulate", f"Round {i}: simulating {len(scenarios)} scenario(s) on the proposal…", round=i)
            results = await run_suite(llm, candidate, scenarios, guidelines, trials=trials)
        passed = sum(r["passed"] for r in results)
        rnd = {"round": i, "agent": candidate, "results": results, "passed": passed, "total": len(scenarios), "notes": list(notes)}
        rounds.append(rnd)
        await say("round_done", f"Round {i}: {passed}/{len(scenarios)} passing.", round=i, passed=passed, total=len(scenarios),
                  failing=[r["name"] for r in results if not r["passed"]])
        if best is None or passed > best["passed"]:
            best = rnd
        if passed == len(scenarios):
            break
        if i > 1 and passed <= rounds[-2]["passed"]:
            await say("stalled", "No improvement over the previous round; stopping here.")
            break
        if i == max_rounds:
            break

        await say("revise", f"Round {i + 1}: reading the failures and revising the proposal…", round=i + 1)
        revision = await propose(
            llm,
            "Your proposed agent (CURRENT AGENT below) was tested with simulated calls and some scenarios FAIL "
            "(see PRODUCTION EVIDENCE). Find the root cause of each failure in the graph and fix it with the smallest "
            "change that keeps the passing scenarios passing. If a failure comes from an unreasonable expectation in the "
            "scenario rather than from the agent, say so in `changes` and don't contort the agent for it."
            + (f"\nOriginal goal of the change: {goal}" if goal else ""),
            candidate,
            guidelines,
            evidence=_failure_report(results),
        )
        if not revision.get("agent"):
            await say("stalled", "The Copilot found nothing more to change: " + (revision.get("reply") or ""))
            break
        notes = revision.get("changes") or []
        candidate = revision["agent"]

    assert best is not None
    final = best["agent"]
    d = diff_configs(base, final)
    return {
        "agent": final,
        "diff": d,
        "diff_summary": summarize(d),
        "lint": [x.to_dict() for x in lint(AgentConfig.from_dict(final))],
        "best_round": best["round"],
        "rounds": [{k: v for k, v in r.items() if k != "agent"} | {"summary": f"{r['passed']}/{r['total']}"} for r in rounds],
        "run": {"id": "autopilot", "created_at": 0, "target": f"autopilot round {best['round']}",
                "results": best["results"], "baseline": baseline, "trials": trials},
    }


def dumps(x) -> str:
    return json.dumps(x, ensure_ascii=False)
