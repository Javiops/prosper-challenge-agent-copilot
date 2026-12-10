#
# The detection half of the Copilot: reads calls (real or mocked production
# calls, test calls) and turns them into attributed, actionable issues. Then it
# turns an issue into (1) a regression scenario and (2) a fix proposal.
#

import json
from typing import Optional

from . import prompts
from .author import propose
from .llm import LLM
from .simulator import format_transcript


def _call_block(call: dict) -> str:
    parts = [f"CALL {call.get('id')} ({call.get('source', 'production')}, agent version {call.get('version')})"]
    if call.get("path"):
        parts.append("Path: " + " -> ".join(p["node"] if isinstance(p, dict) else p for p in call["path"]))
    if call.get("client_flag"):
        parts.append(f"CLIENT FLAG: {call['client_flag']}")
    parts.append("TRANSCRIPT:\n" + format_transcript(call.get("transcript", [])))
    return "\n".join(parts)


async def review_call(llm: LLM, call: dict, config: dict, guidelines: str) -> dict:
    messages = [
        {"role": "system", "content": prompts.REVIEW_SYSTEM},
        {"role": "user", "content": (
            f"GUIDELINES:\n{guidelines or '(none)'}\n\nAGENT:\n{json.dumps(config, indent=2)}\n\n{_call_block(call)}"
        )},
    ]
    out = await llm.complete_json(messages, temperature=0)
    issues = []
    for i, iss in enumerate(out.get("issues") or []):
        issues.append({
            "id": f"{call['id']}#{i + 1}",
            "title": iss.get("title", "Issue"),
            "severity": iss.get("severity", "medium"),
            "category": iss.get("category", "other"),
            "node": iss.get("node"),
            "evidence": iss.get("evidence", ""),
            "guideline": iss.get("guideline"),
            "fix": iss.get("fix", ""),
            "status": "open",
        })
    return {"summary": out.get("summary", ""), "outcome": out.get("outcome", "unresolved"),
            "issues": issues}


async def scenario_from_call(llm: LLM, call: dict, issue: Optional[dict]) -> dict:
    focus = f"\n\nISSUE TO REPRODUCE: {issue['title']} - {issue.get('evidence', '')}\nExpected fix: {issue.get('fix', '')}" if issue else ""
    out = await llm.complete_json([
        {"role": "system", "content": prompts.SCENARIO_FROM_CALL_SYSTEM},
        {"role": "user", "content": _call_block(call) + focus},
    ])
    return {"name": out.get("name") or (issue or {}).get("title", "Regression"),
            "caller": out.get("caller", ""), "expected": out.get("expected", "")}


async def scenarios_from_guidelines(llm: LLM, guidelines: str, config: Optional[dict]) -> list[dict]:
    out = await llm.complete_json([
        {"role": "system", "content": prompts.SCENARIOS_FROM_GUIDELINES_SYSTEM},
        {"role": "user", "content": f"GUIDELINES:\n{guidelines}\n\nAGENT (for context):\n{json.dumps(config or {}, indent=2)}"},
    ])
    return [s for s in out.get("scenarios") or [] if s.get("caller")]


async def propose_fix(llm: LLM, issues: list[tuple[dict, dict]], config: dict, guidelines: str) -> dict:
    """issues: list of (issue, call). Several issues can be fixed in one change."""
    evidence = []
    for issue, call in issues:
        evidence.append(
            f"ISSUE ({issue['severity']}, {issue['category']}, node: {issue.get('node')}): {issue['title']}\n"
            f"Evidence: {issue.get('evidence')}\nGuideline: {issue.get('guideline')}\nSuggested fix: {issue.get('fix')}\n"
            + _call_block(call)
        )
    instruction = (
        "Fix the issue(s) described in PRODUCTION EVIDENCE with the smallest change that addresses the root cause, "
        "without breaking the other paths. Explain the root cause in `changes`. Include a scenario that reproduces each issue."
    )
    return await propose(llm, instruction, config, guidelines, evidence="\n\n---\n\n".join(evidence))
