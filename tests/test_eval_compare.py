"""The eval comparison gate, on scripted result rows (no API calls, no database)."""

from evals.compare import ZERO_TOLERANCE, compare

ZT = ZERO_TOLERANCE["plan_edit"]


def _rows(case, category, results, sha="abc"):
    return [{"case": case, "category": category, "passed": ok, "prompt_sha": sha,
             "checks": {"one_call": True, "reasons": ok}} for ok in results]


def _verdict(report, case):
    return next(c["verdict"] for c in report["cases"] if c["case"] == case)


def test_an_identical_run_passes_the_gate():
    rows = _rows("a", "long_run", [True] * 3)
    report = compare(rows, rows, ZT)
    assert report["failures"] == [] and _verdict(report, "a") == "same-right"


def test_one_failed_repeat_on_a_case_the_baseline_always_passed_fails_the_gate_whatever_the_mean():
    base = _rows("a", "long_run", [True] * 3) + _rows("b", "other", [False] * 3)
    cand = _rows("a", "long_run", [True, True, False]) + _rows("b", "other", [True] * 3)
    report = compare(base, cand, ZT)
    assert _verdict(report, "a") == "regressed" and _verdict(report, "b") == "improved"
    assert len(report["failures"]) == 1 and report["failures"][0].startswith("a:")


def test_a_zero_tolerance_category_fails_even_when_the_baseline_also_failed():
    rows = _rows("a", "missed_easy", [True, True, False])
    report = compare(rows, rows, ZT)
    assert _verdict(report, "a") == "same-wrong" and "zero tolerance" in report["failures"][0]


def test_a_case_outside_the_zero_tolerance_categories_may_stay_wrong():
    rows = _rows("a", "other", [False] * 3)
    assert compare(rows, rows, ZT)["failures"] == []


def test_a_case_missing_from_the_candidate_fails_the_gate():
    report = compare(_rows("a", "long_run", [True] * 3), [], ZT)
    assert _verdict(report, "a") == "missing" and report["failures"]


def test_a_different_prompt_is_flagged_but_an_old_file_without_hashes_is_not():
    base, cand = _rows("a", "other", [True], sha="one"), _rows("a", "other", [True], sha="two")
    assert any("prompt differs" in w for w in compare(base, cand, ZT)["warnings"])
    assert compare(_rows("a", "other", [True], sha=None), cand, ZT)["warnings"] == []
