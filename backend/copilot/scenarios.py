#
# Scenarios are unit tests for an agent. A scenario has:
#   caller      - who the simulated caller is (cooperative unless the test is about resisting)
#   assertions  - 1-3 atomic, observable requirements, graded one by one by the judge
#   graph       - optional deterministic checks on the path: nodes to reach / avoid, functions to call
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
