#
# The detection half of the Copilot: reads calls (real or mocked production
# calls, test calls) and turns them into attributed, actionable issues. Then it
# turns an issue into (1) a regression scenario and (2) a fix proposal.
#

import json
from typing import Optional

from . import prompts
from .scenarios import bind, catalog_block, clean_requirements, normalize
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


def _graph_outline(config: Optional[dict]) -> str:
    if not config:
        return "(no agent yet)"
    lines = []
    for n in config.get("nodes", []):
        edges = ", ".join(f"{e['function']} -> {e['target']}" for e in n.get("edges", []))
        lines.append(f"- {n['name']}{' (end)' if n.get('end') else ''}: {edges or 'no transitions'}")
    return "\n".join(lines)


async def scenario_from_call(llm: LLM, call: dict, issue: Optional[dict], config: Optional[dict] = None,
                             requirements: Optional[list[dict]] = None) -> dict:
    focus = f"\n\nISSUE TO REPRODUCE: {issue['title']} - {issue.get('evidence', '')}\nExpected fix: {issue.get('fix', '')}" if issue else ""
    out = await llm.complete_json([
        {"role": "system", "content": prompts.SCENARIO_FROM_CALL_SYSTEM},
        {"role": "user", "content": f"REQUIREMENTS:\n{catalog_block(requirements or []) or '(empty)'}\n\n"
                                    f"CURRENT AGENT (nodes and transitions):\n{_graph_outline(config)}\n\n" + _call_block(call) + focus},
    ])
    out.setdefault("name", (issue or {}).get("title", "Regression"))
    return bind(out, requirements or []) or {}


async def requirements_from_guidelines(llm: LLM, guidelines: str) -> list[dict]:
    out = await llm.complete_json([
        {"role": "system", "content": prompts.REQUIREMENTS_SYSTEM},
        {"role": "user", "content": f"GUIDELINES:\n{guidelines}"},
    ], temperature=0)
    return clean_requirements(out.get("requirements"))


async def scenarios_from_guidelines(llm: LLM, guidelines: str, config: Optional[dict],
                                    requirements: Optional[list[dict]] = None) -> list[dict]:
    out = await llm.complete_json([
        {"role": "system", "content": prompts.SCENARIOS_FROM_GUIDELINES_SYSTEM},
        {"role": "user", "content": f"REQUIREMENTS:\n{catalog_block(requirements or []) or '(empty)'}\n\n"
                                    f"GUIDELINES:\n{guidelines}\n\nAGENT (for context):\n{_graph_outline(config)}"},
    ])
    return [b for b in (bind(s, requirements or []) for s in out.get("scenarios") or []) if b]


def suspect_graph_findings(scenarios: list[dict], last_run: Optional[dict]) -> list[dict]:
    """Deterministic: graph checks that failed while every assertion passed in the last run."""
    out = []
    names = {sc["id"] for sc in scenarios}
    with_graph = {sc["id"] for sc in scenarios if normalize(sc)["graph"]}
    for r in (last_run or {}).get("results", []):
        if r.get("suspect_graph") and r.get("scenario_id") in names & with_graph:
            out.append({"kind": "overconstrained", "scenario_ids": [r["scenario_id"]], "keep": r["scenario_id"],
                        "why": "In the last run every assertion passed but this graph check failed: "
                               + "; ".join(r["suspect_graph"]) + ". The agent behaved correctly by another path.",
                        "suggestion": "Remove the graph checks and keep the assertions.", "fix": "drop_graph"})
    return out


async def review_suite(llm: LLM, scenarios: list[dict], guidelines: str, last_run: Optional[dict] = None) -> list[dict]:
    """A linter for the test suite: duplicates, contradictions, untestable or over-constrained scenarios."""
    evidence = suspect_graph_findings(scenarios, last_run)
    by_reqs: dict = {}
    for s in scenarios:  # deterministic: same requirements = same expected results
        if s.get("requirements"):
            by_reqs.setdefault(frozenset(s["requirements"]), []).append(s["id"])
    evidence += [{"kind": "duplicate", "scenario_ids": ids, "keep": ids[0], "fix": "delete", "suggestion": "Keep the first.",
                  "why": "These tests check exactly the same requirements."} for ids in by_reqs.values() if len(ids) > 1]
    if len(scenarios) < 2:
        return evidence
    listing = "\n\n".join(
        f"[{s['id']}] {s['name']}\nCaller: {s['caller']}\nAssertions: " + " | ".join(normalize(s)["assertions"])
        + (f"\nGraph checks: {json.dumps(normalize(s)['graph'])}" if normalize(s)["graph"] else "")
        for s in scenarios
    )
    out = await llm.complete_json([
        {"role": "system", "content": prompts.SUITE_REVIEW_SYSTEM},
        {"role": "user", "content": f"GUIDELINES:\n{guidelines or '(none)'}\n\nSCENARIOS:\n{listing}"},
    ], temperature=0)
    known = {s["id"] for s in scenarios}
    findings = []
    for f in out.get("findings") or []:
        ids = [i for i in f.get("scenario_ids") or [] if i in known]
        if f.get("kind") == "duplicate" and (len(ids) < 2 or f.get("keep") not in ids):
            continue  # a duplicate must say which test to keep, or it is not a duplicate
        if ids and f.get("kind") in ("duplicate", "conflict", "unclear", "overconstrained"):
            findings.append({"kind": f["kind"], "scenario_ids": ids, "keep": f.get("keep") if f.get("keep") in known else None,
                             "why": f.get("why", ""), "suggestion": f.get("suggestion", ""),
                             "fix": "drop_graph" if f["kind"] == "overconstrained" else "delete"})
    flagged = {i for f in evidence for i in f["scenario_ids"]}
    return evidence + [f for f in findings if not (f["kind"] == "overconstrained" and set(f["scenario_ids"]) <= flagged)]


async def propose_fix(llm: LLM, issues: list[tuple[dict, dict]], config: dict, guidelines: str,
                      requirements: Optional[list[dict]] = None) -> dict:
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
    return await propose(llm, instruction, config, guidelines, evidence="\n\n---\n\n".join(evidence),
                         requirements=requirements)


async def cluster_issues(llm: LLM, issues: list[dict]) -> list[dict]:
    """Group open issues by root cause. Every issue ends up in exactly one cluster."""
    if not issues:
        return []
    listing = "\n".join(
        f"- {i['id']} [{i['severity']}, {i['category']}, node {i.get('node')}] {i['title']}: {i.get('fix', '')}"
        for i in issues
    )
    out = await llm.complete_json([
        {"role": "system", "content": prompts.CLUSTER_SYSTEM},
        {"role": "user", "content": "ISSUES:\n" + listing},
    ], temperature=0)
    known = {i["id"]: i for i in issues}
    seen: set[str] = set()
    clusters = []
    for c in out.get("clusters") or []:
        ids = []
        for x in c.get("issue_ids") or []:
            if x in known and x not in seen:
                ids.append(x)
                seen.add(x)
        if not ids:
            continue
        clusters.append({
            "title": c.get("title") or known[ids[0]]["title"],
            "root_cause": c.get("root_cause", ""),
            "node": c.get("node"),
            "severity": c.get("severity") or known[ids[0]]["severity"],
            "fix": c.get("fix", ""),
            "issue_ids": ids,
            "calls": len({x.split("#")[0] for x in ids}),
        })
    for i in issues:  # anything the model dropped stays visible as its own cluster
        if i["id"] not in seen:
            clusters.append({"title": i["title"], "root_cause": "", "node": i.get("node"), "severity": i["severity"],
                             "fix": i.get("fix", ""), "issue_ids": [i["id"]], "calls": 1})
    order = {"high": 0, "medium": 1, "low": 2}
    return sorted(clusters, key=lambda c: (order.get(c["severity"], 3), -c["calls"]))
