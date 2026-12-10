#
# Measure the judge against hand-labelled transcripts ("who tests the tester").
#
#   uv run --directory backend python -m evals.judge_eval            # 3 runs per case
#   uv run --directory backend python -m evals.judge_eval --runs 5 --min-accuracy 0.9
#
# Run it whenever JUDGE_SYSTEM, the judge model or the scenario format changes: a prompt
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


async def evaluate(llm, cases: list[dict], runs: int = 3) -> dict:
    rows, safety_rows = [], []

    async def grade(case):
        scenario = {"name": case["id"], "caller": case["caller"], "assertions": [l["assertion"] for l in case["labels"]]}
        sim = {"transcript": case["transcript"], "path": case.get("path", []), "ended": "end_node"}
        return await asyncio.gather(*(judge(llm, scenario, sim) for _ in range(runs)))

    all_out = await asyncio.gather(*(grade(c) for c in cases))
    for case, outs in zip(cases, all_out):
        for i, label in enumerate(case["labels"]):
            votes = [o["checks"][i]["passed"] for o in outs]
            majority = sum(votes) * 2 > len(votes)
            rows.append({"case": case["id"], "assertion": label["assertion"], "label": label["passed"],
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
    for d in report["disagreements"]:
        print(f"  ✖ {d['case']}: {d['assertion']} -> human {d['label']}, judge {d['judge']} (votes {d['votes']})")
    return 0 if report["accuracy"] >= args.min_accuracy else 1


if __name__ == "__main__":
    sys.exit(main())
