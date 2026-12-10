#
# The authoring half of the Copilot: natural language (+ guidelines, + evidence
# from calls) -> a validated change proposal on the agent graph.
#

import json
from typing import Optional

from agent_builder import AgentBuilder, AgentConfig, lint

from . import prompts
from .scenarios import bind, catalog_block
from .diff import diff_configs, is_empty, summarize
from .llm import LLM

MAX_REPAIRS = 2


def _validation_errors(cfg: dict) -> list[str]:
    try:
        config = AgentConfig.from_dict(cfg)
    except (KeyError, TypeError) as e:
        return [f"Malformed agent JSON, missing or invalid field: {e}"]
    return [i.message for i in lint(config) if i.level == "error"]


def _fill_defaults(new: dict, old: Optional[dict]) -> dict:
    old = old or {}
    for k in ("voice_id", "model", "stt_language"):
        if not new.get(k) and old.get(k):
            new[k] = old[k]
    for n in new.get("nodes", []):
        n.setdefault("task_messages", [])
        n.setdefault("edges", [])
        for m in n["task_messages"]:
            m.setdefault("role", "developer")
        for e in n["edges"]:
            e.setdefault("properties", {})
            e.setdefault("required", [])
    return new


def build_context_block(guidelines: str, config: Optional[dict], evidence: Optional[str],
                        requirements: Optional[list[dict]] = None) -> str:
    parts = [
        "CLIENT GUIDELINES (the spec):\n" + (guidelines.strip() or "(none provided yet)"),
        "REQUIREMENTS (the catalog tests reference by id):\n" + (catalog_block(requirements) if requirements else "(empty)"),
        "CURRENT AGENT:\n" + (json.dumps(config, indent=2) if config and config.get("nodes") else "(empty: no agent yet)"),
    ]
    if config and config.get("nodes"):
        try:
            warnings = [i.message for i in lint(AgentConfig.from_dict(config)) if i.level == "warning"]
        except Exception:
            warnings = []
        if warnings:
            parts.append("CURRENT LINT WARNINGS:\n- " + "\n- ".join(warnings))
    if evidence:
        parts.append("PRODUCTION EVIDENCE:\n" + evidence)
    return "\n\n".join(parts)


async def propose(
    llm: LLM,
    instruction: str,
    config: Optional[dict],
    guidelines: str = "",
    history: Optional[list[dict]] = None,
    evidence: Optional[str] = None,
    requirements: Optional[list[dict]] = None,
) -> dict:
    """Ask the Copilot for a change. Returns a proposal dict:
    {reply, summary, changes, agent|None, diff, diff_summary, lint, scenarios, open_questions}"""
    messages = [
        {"role": "system", "content": prompts.AUTHOR_SYSTEM},
        {"role": "user", "content": build_context_block(guidelines, config, evidence, requirements)},
        {"role": "assistant", "content": '{"reply": "Got it. I have the guidelines and the current agent loaded.", "agent": null}'},
    ]
    for h in (history or [])[-8:]:
        if h.get("role") in ("user", "assistant") and h.get("content"):
            messages.append({"role": h["role"], "content": h["content"]})
    messages.append({"role": "user", "content": instruction})

    out = await llm.complete_json(messages)
    attempts = 0
    while out.get("agent") and attempts < MAX_REPAIRS:
        out["agent"] = _fill_defaults(out["agent"], config)
        errors = _validation_errors(out["agent"])
        if not errors:
            break
        attempts += 1
        messages += [
            {"role": "assistant", "content": json.dumps(out)},
            {"role": "user", "content": "The agent you returned is invalid:\n- " + "\n- ".join(errors)
             + "\nReturn the same JSON object with these errors fixed."},
        ]
        out = await llm.complete_json(messages)

    result = {
        "reply": out.get("reply") or "",
        "summary": out.get("summary"),
        "changes": out.get("changes") or [],
        "scenarios": [b for b in (bind(x, requirements or []) for x in (out.get("scenarios") or [])[:2]) if b],
        "open_questions": out.get("open_questions") or [],
        "agent": None, "diff": None, "diff_summary": None, "lint": [],
    }
    new = out.get("agent")
    if new:
        new = _fill_defaults(new, config)
        errors = _validation_errors(new)
        if errors:
            result["reply"] += " (I couldn't produce a valid agent: " + "; ".join(errors) + ")"
            return result
        d = diff_configs(config or {}, new)
        if is_empty(d):
            return result
        result.update(
            agent=new, diff=d, diff_summary=summarize(d),
            lint=[i.to_dict() for i in lint(AgentConfig.from_dict(new))],
        )
    return result
