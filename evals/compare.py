"""Compare two eval result files case by case and apply the acceptance rule as a gate.

    python -m evals.compare plan_edit <baseline.jsonl> <candidate.jsonl>

Prints, per case, how the pass counts changed (improved / regressed / same-right / same-wrong), per category,
and exits 1 when the rule in evals/plan_edit/CONTRACT.md is broken. Not two averages: one failed repeat on a case
the baseline always passed is a regression whatever the means.
"""

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

# Categories where a single failed repeat blocks a candidate (CONTRACT.md, Acceptance rule).
ZERO_TOLERANCE = {"plan_edit": {"long_run", "missed_easy", "missed_quality", "matched_day"}}


def load_rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _by_case(rows: list[dict]) -> dict[str, dict]:
    cases: dict[str, dict] = {}
    for row in rows:
        c = cases.setdefault(row["case"], {"category": row["category"], "passed": 0, "runs": 0, "shas": set(),
                                           "failures": []})
        c["runs"] += 1
        c["passed"] += bool(row["passed"])
        c["shas"].add(row.get("prompt_sha"))
        if not row["passed"]:
            c["failures"].append([k for k, ok in row["checks"].items() if not ok] or ["error"])
    return cases


def compare(baseline: list[dict], candidate: list[dict], zero_tolerance: set[str]) -> dict:
    """Per-case verdicts and the gate's failures. A candidate that lacks a baseline case fails it."""
    base, cand = _by_case(baseline), _by_case(candidate)
    cases, failures, warnings = [], [], []
    for name in sorted(base):
        b, c = base[name], cand.get(name)
        if c is None:
            failures.append(f"{name}: missing from the candidate run")
            cases.append({"case": name, "category": b["category"], "verdict": "missing", "base": b, "cand": None})
            continue
        rate_b, rate_c = b["passed"] / b["runs"], c["passed"] / c["runs"]
        verdict = ("improved" if rate_c > rate_b else "regressed" if rate_c < rate_b
                   else "same-right" if rate_c == 1 else "same-wrong")
        cases.append({"case": name, "category": b["category"], "verdict": verdict, "base": b, "cand": c})
        if b["passed"] == b["runs"] and c["passed"] < c["runs"]:
            failures.append(f"{name}: passed {b['passed']}/{b['runs']} in the baseline, "
                            f"{c['passed']}/{c['runs']} in the candidate")
        elif b["category"] in zero_tolerance and c["passed"] < c["runs"]:
            failures.append(f"{name} ({b['category']}, zero tolerance): {c['passed']}/{c['runs']} passed")
        if b["runs"] != c["runs"]:
            warnings.append(f"{name}: {b['runs']} baseline repeats vs {c['runs']} candidate repeats")
        if len(b["shas"] | c["shas"]) > 1 and None not in b["shas"] | c["shas"]:
            warnings.append(f"{name}: the prompt differs between the runs, so this is not a model-only comparison")
    for name in sorted(set(cand) - set(base)):
        warnings.append(f"{name}: only in the candidate run, not compared")
    return {"cases": cases, "failures": failures, "warnings": warnings}


def render(report: dict) -> str:
    lines = [f"{'case':36} {'category':16} {'baseline':>9} {'candidate':>10}  verdict"]
    by_category: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for c in report["cases"]:
        cand = f"{c['cand']['passed']}/{c['cand']['runs']}" if c["cand"] else "-"
        lines.append(f"{c['case']:36} {c['category']:16} {c['base']['passed']}/{c['base']['runs']:>7} "
                     f"{cand:>10}  {c['verdict']}")
        by_category[c["category"]][c["verdict"]] += 1
        for failed in (c["cand"] or {}).get("failures", []):
            lines.append(f"{'':36} candidate failed: {failed}")
    lines.append("")
    lines += [f"{cat}: " + ", ".join(f"{n} {v}" for v, n in sorted(v.items())) for cat, v in sorted(by_category.items())]
    lines += [f"WARNING {w}" for w in report["warnings"]]
    lines.append("GATE: " + ("FAIL" if report["failures"] else "PASS"))
    lines += [f"  {f}" for f in report["failures"]]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("role", choices=sorted(ZERO_TOLERANCE))
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args(argv)
    report = compare(load_rows(args.baseline), load_rows(args.candidate), ZERO_TOLERANCE[args.role])
    print(render(report))
    return 1 if report["failures"] else 0


if __name__ == "__main__":
    sys.exit(main())
