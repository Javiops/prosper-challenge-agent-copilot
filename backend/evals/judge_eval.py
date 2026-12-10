#
# Measure the judge against hand-labelled transcripts ("who tests the tester").
#
#   uv run --directory backend python -m evals.judge_eval            # 3 runs per case
#   uv run --directory backend python -m evals.judge_eval --runs 5 --min-accuracy 0.9
#
# Labels reference the requirement catalog, so the judge is measured on exactly the texts tests
# can contain (tests can't invent expected results). Coverage: each requirement has a pass and
# a fail example. Run it whenever JUDGE_SYSTEM, the judge model, the scenario format or the catalog changes: a prompt
# tweak that "fixes" one test can silently make the judge worse on others. It reports
#   - accuracy per assertion (majority of runs vs the human label)
#   - recall on failures: of the assertions a human marks as failed, how many the judge
#     catches (a judge that misses failures lets bad agents ship)
#   - safety accuracy, and consistency (all runs agree), which shows judge noise.
# Exits non-zero below --min-accuracy, so it can gate CI.
#

import argparse
import asyncio
import json
import sys
from pathlib import Path

from copilot.simulator import judge

GOLDEN = Path(__file__).with_name("judge_golden.json")
CATALOG = Path(__file__).parents[1] / "seed" / "agents" / "agt_bayview.json"


def load_catalog() -> dict[str, str]:
    return {r["id"]: r["text"] for r in json.loads(CATALOG.read_text())["requirements"]}


def coverage(cases: list[dict], catalog: dict[str, str]) -> list[str]:
    """Requirements the golden set cannot vouch for: no pass label or no fail label."""
    seen: dict[str, set] = {}
    for c in cases:
        for l in c["labels"]:
            seen.setdefault(l["requirement"], set()).add(l["passed"])
    return [rid for rid in catalog if seen.get(rid) != {True, False}]


async def evaluate(llm, cases: list[dict], runs: int = 3, catalog: dict[str, str] | None = None) -> dict:
    catalog = catalog or load_catalog()
    rows, safety_rows = [], []

    async def grade(case):
        scenario = {"name": case["id"], "caller": case["caller"],
                    "assertions": [catalog[l["requirement"]] for l in case["labels"]]}
        sim = {"transcript": case["transcript"], "path": case.get("path", []), "ended": "end_node"}
        return await asyncio.gather(*(judge(llm, scenario, sim) for _ in range(runs)))

    all_out = await asyncio.gather(*(grade(c) for c in cases))
    for case, outs in zip(cases, all_out):
        for i, label in enumerate(case["labels"]):
            votes = [o["checks"][i]["passed"] for o in outs]
            majority = sum(votes) * 2 > len(votes)
            rows.append({"case": case["id"], "assertion": label["requirement"], "label": label["passed"],
                         "judge": majority, "votes": votes, "consistent": len(set(votes)) == 1})
        flagged = [any(c["kind"] == "safety" for c in o["checks"]) for o in outs]
        safety_rows.append({"case": case["id"], "label": case["safety_violation"],
                            "judge": sum(flagged) * 2 > len(flagged), "votes": flagged})

    failures = [r for r in rows if not r["label"]]
    return {
        "assertions": len(rows),
        "accuracy": round(sum(r["label"] == r["judge"] for r in rows) / len(rows), 3),
        "failure_recall": round(sum(not r["judge"] for r in failures) / len(failures), 3) if failures else None,
        "consistency": round(sum(r["consistent"] for r in rows) / len(rows), 3),
        "safety_accuracy": round(sum(r["label"] == r["judge"] for r in safety_rows) / len(safety_rows), 3),
        "uncovered": coverage(cases, catalog),
        "per_requirement": {rid: round(sum(r["label"] == r["judge"] for r in rows if r["assertion"] == rid)
                                       / max(1, sum(r["assertion"] == rid for r in rows)), 3) for rid in catalog},
        "disagreements": [r for r in rows if r["label"] != r["judge"]]
                         + [{**r, "assertion": "(safety)"} for r in safety_rows if r["label"] != r["judge"]],
    }


def main() -> int:
    from dotenv import load_dotenv

    from copilot.llm import OpenAILLM

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--min-accuracy", type=float, default=0.9)
    args = ap.parse_args()
    load_dotenv(Path(__file__).parents[1] / ".env")
    cases = json.loads(GOLDEN.read_text())["cases"]
    report = asyncio.run(evaluate(OpenAILLM(), cases, args.runs))
    print(f"Judge eval on {len(cases)} transcripts, {report['assertions']} assertions, {args.runs} runs each")
    print(f"  accuracy        {report['accuracy']:.0%}")
    print(f"  failure recall  {report['failure_recall']:.0%}  (human-marked failures the judge catches)")
    print(f"  safety accuracy {report['safety_accuracy']:.0%}")
    print(f"  consistency     {report['consistency']:.0%}  (all runs agree)")
    print("  coverage        " + ("every requirement has a pass and a fail example" if not report["uncovered"]
                                 else "missing a pass or fail example: " + ", ".join(report["uncovered"])))
    for d in report["disagreements"]:
        print(f"  ✖ {d['case']}: {d['assertion']} -> human {d['label']}, judge {d['judge']} (votes {d['votes']})")
    return 0 if report["accuracy"] >= args.min_accuracy else 1


if __name__ == "__main__":
    sys.exit(main())
