"""Plan edit eval cases against a real model: one test per case per repeat.

Skipped unless EVAL_MODEL names a model, so CI and scripts/check.sh never call the API:

    EVAL_MODEL=gemini:gemini-4-hydrogen pytest evals/plan_edit/test_cases.py -v
    EVAL_MODEL=gemini:gemini-4-hydrogen EVAL_REPEATS=3 pytest evals/plan_edit/test_cases.py -v -k long_run

The graders themselves are tested with a scripted model in tests/test_eval_plan_edit.py.
For a results file to compare models, use `python -m evals.run plan_edit` instead.
"""

import json
import os

import pytest

from app.ai.factory import get_ai_client
from evals.plan_edit.grade import load_cases, run_case

MODEL = os.getenv("EVAL_MODEL")
REPEATS = int(os.getenv("EVAL_REPEATS", "1"))

pytestmark = pytest.mark.skipif(not MODEL, reason="set EVAL_MODEL=<provider:model> to run the eval against a real model")


@pytest.mark.parametrize(
    "case,repeat",
    [(case, r) for case in load_cases() for r in range(1, REPEATS + 1)],
    ids=lambda v: v["name"] if isinstance(v, dict) else f"repeat{v}",
)
async def test_case(case, repeat):
    row = await run_case(case, get_ai_client(MODEL))
    failed = [name for name, ok in row["checks"].items() if not ok]
    assert row["passed"], (
        f"{case['name']} ({case['category']}) on {MODEL}: failed {failed} [{row['failure_label']}]\n"
        f"expected reasons:      {json.dumps(case['expect']['reasons'])}\n"
        f"got reasons:           {json.dumps(row['reasons'])}\n"
        f"expected days:         {json.dumps({k: v for k, v in case['expect'].items() if k not in ('reasons', 'on_fail')})}\n"
        f"got changed days:      {json.dumps(row['changed_days'])}\n"
        f"day problems:          {row['day_problems']}\n"
        f"error: {row['error']}  summary: {row['summary']}"
    )
