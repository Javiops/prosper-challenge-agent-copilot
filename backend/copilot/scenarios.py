#
# Scenarios are unit tests for an agent. A scenario has:
#   caller        - who the simulated caller is (cooperative unless the test is about resisting)
#   requirements  - ids from the agent's requirement catalog that this caller's situation triggers
#   custom        - extra assertions a PERSON wrote (the Copilot can't: it only picks catalog ids)
#   assertions    - what the judge grades: the catalog text of each requirement + custom, materialized
#   graph         - optional deterministic checks on the path: nodes to reach / avoid, functions to call
#
# The catalog is the fix for flaky tests: expected results are a fixed, human-reviewed list derived
# once from the guidelines, never wording an LLM invents per test. Edit a requirement and every
# test that uses it changes with it; the judge eval (backend/evals) covers exactly that list.
#
# Graph checks are evaluated in code (no LLM, no noise); assertions by an LLM judge that
# can only grade the list it is given, so the number of checks per scenario is stable
# and "checks met" is comparable between versions.
#

import re

GRAPH_KEYS = ("reach", "avoid", "call")


def _strs(x) -> list[str]:
    if isinstance(x, str):
        x = [x]
    return [s.strip() for s in (x or []) if isinstance(s, str) and s.strip()]


def split_expected(text: str) -> list[str]:
    """Legacy free-text `expected` -> assertions (one per sentence/line/semicolon)."""
    parts = re.split(r"(?:\n+|;\s+|(?<=[.!?])\s+(?=[A-Z]))", text or "")
    return [p.strip(" .-•") for p in parts if len(p.strip(" .-•")) > 3]


def normalize(s: dict) -> dict:
    """Accepts both the new shape and legacy {expected: str}; returns the canonical shape."""
    assertions = _strs(s.get("assertions")) or split_expected(s.get("expected", ""))
    graph_in = s.get("graph") or {}
    graph = {k: _strs(graph_in.get(k)) for k in GRAPH_KEYS if _strs(graph_in.get(k))}
    out = {**s, "assertions": assertions[:5], "graph": graph,
           "expected": s.get("expected") or "; ".join(assertions)}
    return out


# ---- the requirement catalog --------------------------------------------------------

def clean_requirements(reqs) -> list[dict]:
    """[{id, text}], ids unique, text non-empty, in order."""
    out, seen = [], set()
    for i, r in enumerate(reqs or []):
        if not isinstance(r, dict) or not str(r.get("text", "")).strip():
            continue
        rid = str(r.get("id") or "").strip() or f"R{i + 1}"
        while rid in seen:
            rid += "b"
        seen.add(rid)
        out.append({"id": rid, "text": str(r["text"]).strip()})
    return out


def catalog_block(reqs: list[dict]) -> str:
    return "\n".join(f"{r['id']}: {r['text']}" for r in reqs)


def materialize(s: dict, reqs: list[dict]) -> dict:
    """A stored scenario with its assertions refreshed from the catalog (+ the person's custom ones)."""
    by = {r["id"]: r["text"] for r in reqs}
    ids = [i for i in dict.fromkeys(_strs(s.get("requirements"))) if i in by]
    custom = _strs(s.get("custom"))
    if not ids and not custom and not s.get("requirements"):
        return normalize(s)  # legacy scenario with free assertions
    return normalize({**s, "requirements": ids, "custom": custom,
                      "assertions": [by[i] for i in ids] + custom, "expected": ""})


def bind(s: dict, reqs: list[dict]) -> dict | None:
    """An LLM-written scenario -> canonical. With a catalog, its expected results come ONLY from
    catalog ids (unknown ids dropped, free text ignored); no valid id -> the test is rejected."""
    if not isinstance(s, dict) or not s.get("caller"):
        return None
    if not reqs:
        out = normalize(s)
        return out if out["assertions"] or out["graph"] else None
    by = {r["id"] for r in reqs}
    ids = [i for i in dict.fromkeys(_strs(s.get("requirements"))) if i in by][:3]
    if not ids:
        return None
    # Graph checks are expected results too, so with a catalog an LLM doesn't write them either: in practice
    # they were the main source of over-constrained tests (a node "required" for behaviour that is just words).
    # People add them by hand where a path really is the requirement (e.g. an emergency never reaches booking).
    return materialize({k: v for k, v in s.items() if k not in ("assertions", "expected", "custom", "graph")}
                       | {"requirements": ids}, reqs)


def graph_checks(scenario: dict, config: dict, sim: dict) -> list[dict]:
    """Deterministic checks. A name the agent doesn't have fails with a clear note
    (the test is stale, or the agent lost that node), except `avoid`, which then trivially holds."""
    g = scenario.get("graph") or {}
    nodes = {n["name"] for n in config.get("nodes", [])}
    functions = {e["function"] for n in config.get("nodes", []) for e in n.get("edges", [])}
    path, called = sim.get("path", []), [t["function"] for t in sim.get("transitions", [])]
    checks = []
    for name in g.get("reach", []):
        ok = name in path
        note = "" if ok else (f"node '{name}' does not exist in this version" if name not in nodes else "never reached")
        checks.append({"check": f"Reaches node {name}", "kind": "graph", "passed": ok, "note": note})
    for name in g.get("avoid", []):
        ok = name not in path
        checks.append({"check": f"Never enters node {name}", "kind": "graph", "passed": ok,
                       "note": "" if ok else "entered it"})
    for fn in g.get("call", []):
        ok = fn in called
        note = "" if ok else (f"function '{fn}' does not exist in this version" if fn not in functions else "never called")
        checks.append({"check": f"Calls {fn}", "kind": "graph", "passed": ok, "note": note})
    return checks


# ---- admitting a new test: red on the current version, green on the fix ---------------
#
# A new test earns its place only if it demonstrably tests something:
#   red  on the current version -> it reproduces the problem (or the missing behaviour)
#   green on the proposal       -> the change resolves it
# This is checked with the same Verify run, so it costs nothing extra, and it catches the
# two ways an LLM-written test goes wrong: it doesn't reproduce anything (passes already),
# or it is stricter than the behaviour it describes (only a graph check fails).

ADMISSION = {
    "admit": "Fails on the current version and passes with the change: it catches the problem.",
    "not_fixed_yet": "Fails on the current version and still fails with the change: a valid test the change doesn't satisfy yet.",
    "too_strict": "Every assertion passes with the change but a graph check fails: keep it without graph checks.",
    "no_repro": "Already passes on the current version: it doesn't reproduce the problem, so it adds nothing.",
    "error": "The simulation failed, so the test couldn't be validated.",
}


def admission(baseline: dict | None, proposal: dict | None) -> dict:
    if not baseline or not proposal or baseline.get("error") or proposal.get("error"):
        status = "error"
    elif baseline["passed"]:
        status = "no_repro"
    elif proposal["passed"]:
        status = "admit"
    elif proposal.get("suspect_graph"):
        status = "too_strict"
    else:
        status = "not_fixed_yet"
    return {"status": status, "reason": ADMISSION[status], "recommended": status != "no_repro" and status != "error"}


def annotate_admission(run: dict, candidate_ids: set[str]) -> dict:
    """Mark the new tests in a before/after run with their admission verdict."""
    if not run.get("baseline"):
        return run
    base = {r["scenario_id"]: r for r in run["baseline"]}
    for r in run["results"]:
        if r.get("scenario_id") in candidate_ids:
            r["candidate"] = True
            r["admission"] = admission(base.get(r["scenario_id"]), r)
    return run
