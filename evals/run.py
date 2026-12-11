"""Run a role's eval against a real model. Costs real API calls, so it is not in CI.

    python -m evals.run plan_edit --model gemini:gemini-4-hydrogen --repeats 3 [--case long_run]
    python -m evals.run week_detail --model gemini:gemini-4-hydrogen --repeats 3

Writes one JSON line per case per repeat to evals/<role>/results/<UTC time>-<model>.jsonl.
"""

import argparse
import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path

from app.ai.factory import get_ai_client
from evals.plan_edit import grade as plan_edit
from evals.week_detail import grade as week_detail

ROLES = {"plan_edit": plan_edit, "week_detail": week_detail}


async def main(role: str, model: str, repeats: int, pattern: str | None) -> Path:
    module = ROLES[role]
    cases = module.load_cases(pattern)
    if not cases:
        raise SystemExit(f"No {role} cases match {pattern!r}")
    ai = get_ai_client(model)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = Path(__file__).parent / role / "results" / f"{stamp}-{model.replace(':', '_').replace('/', '_')}.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w") as f:
        for case in cases:
            passes = 0
            for repeat in range(1, repeats + 1):
                row = {"model": model, "repeat": repeat, **await module.run_case(case, ai)}
                f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
                passes += row["passed"]
                if not row["passed"]:
                    failed = [k for k, ok in row["checks"].items() if not ok]
                    print(f"  {case['name']} #{repeat}: FAIL {failed} {row['error'] or row['reasons'] or row.get('problems')}")
            print(f"{case['name']} ({case['category']}): {passes}/{repeats} passed")
    print(f"Results: {out}")
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("role", choices=sorted(ROLES))
    parser.add_argument("--model", required=True, help="provider:model, as in PLAN_EDIT_AI_PROVIDER")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--case", dest="pattern", help="only cases whose file name contains this")
    args = parser.parse_args()
    asyncio.run(main(args.role, args.model, args.repeats, args.pattern))
