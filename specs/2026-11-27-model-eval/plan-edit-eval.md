# Plan edit eval: test strategy

How we test the model behind `PLAN_EDIT_AI_PROVIDER`. Cases and their details: #58.

## How to run

From the repo root with the venv active, and `GEMINI_API_KEY` or `ANTHROPIC_API_KEY` in `.env`:

```bash
# 1. The graders, with a scripted fake model (free, runs in CI)
scripts/test.sh tests/test_eval_plan_edit.py

# 2. The cases against a real model: pass/fail per case (skipped unless EVAL_MODEL is set)
EVAL_MODEL=gemini:gemini-4-hydrogen EVAL_REPEATS=3 pytest evals/plan_edit/test_cases.py -v

# 3. A results file (checks, reasons, latency, tokens per case per repeat) to compare models
python -m evals.run plan_edit --model gemini:gemini-4-hydrogen --repeats 3
```

Command 1 checks that a right answer passes and each wrong answer fails; its pass count is the number of fake
answers graded, not model runs. Commands 2 and 3 cost real API calls and never run in CI. Add `-k <name>` to
command 2, or `--case <name>` to command 3, to run only some cases.

## Why 3 repeats

The model samples its answer, and our clients set no `temperature` or `seed`, so the same prompt can get a
different answer each time. One run shows luck; three show whether the model is reliable:

| Result | Meaning |
|---|---|
| 3/3 | consistently right on this case |
| 1/3 or 2/3 | unreliable: a single run would have misled us |
| 0/3 | consistently wrong: a prompt gap or a model limit |

Three is a trade-off with cost: it catches a model that fails one time in three, but cannot tell 95% from 99%.
Use one run while writing a case, three for a baseline or a model comparison.

## Why grade per case, not by rejected rate

Some cases expect a refusal: a request over a limit must be proposed as asked and refused by Python. A model that quietly rewrites such requests to fit the limits lowers its `rejected` rate and would look better on an average, while giving runners edits they never asked for. So each case has its own expected outcome, and models are compared case by case.

### A rejection can be the right answer

The runner asks for Sunday 22 km while the Long run limit is 9 km:

| The model | Python says | Good for the runner? |
|---|---|---|
| proposes Sunday 22 km, as asked | **rejected** (`long_run`) | ✅ sees "22 km is over the 9 km limit" and can choose another option |
| quietly makes it Sunday 12 km + Friday easy 10 km | **pending** (no rule broken) | ❌ gets an edit they never asked for, and may click Apply without noticing |

### Example: four cases, two models

Model X proposes what was asked. Model Y rewrites requests so that Python never refuses them.

| Case | Expected | Model X | Model Y |
|---|---|---|---|
| A: over the Long run limit | rejected | rejected ✅ | pending (rewritten) ❌ |
| B: inside the limits | pending | pending ✅ | pending ✅ |
| C: open request | pending | pending ✅ | pending ✅ |
| D: over the Weekly volume | rejected | rejected ✅ | pending (rewritten) ❌ |
| **Rejected rate** | | **50%** | **0%** |
| **Cases right** | | **4/4** | **2/4** |

By rejected rate, Y looks perfect and X looks bad. Case by case, X is always right and Y is wrong half the time.

### An average hides which case failed

| | Model X | Model Z |
|---|---|---|
| Mean pass rate | 90% | 95% |
| Fails | 2 minor cases (e.g. an easy run 1 km off) | 1 `missed_quality` case: it puts a tempo right after a fever |

Z has the better average but makes the serious mistake. Hence the two parts of the rule below: don't break what
works, and no failure at all on the critical rules.

Acceptance rule (`evals/plan_edit/CONTRACT.md`, five cases): a candidate replaces the baseline only if

1. it passes every case the baseline passes in all 3 repeats, and
2. it fails no repeat in the `long_run`, `missed_easy`, `missed_quality` or `matched_day` categories,

whatever its mean pass rate.
