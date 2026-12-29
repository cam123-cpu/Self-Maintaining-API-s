"""Turn two test runs into checks. Nothing here trusts what a test printed."""

from sma.contracts import Check, Snapshot, SuiteComparison, SuiteResult, TestRunner
from sma.verify.runner import is_repeat


def compare_tests(
    before: Snapshot, after: Snapshot, runner: TestRunner
) -> tuple[Check, Check, SuiteComparison | None]:
    """`tests_baseline`, `tests_after`, and both runs when the second one took place."""
    old = runner.run(before, before)
    baseline = _baseline(old)
    if baseline.status == "inconclusive":
        reason = "There is no usable run from before the change to compare with"
        return baseline, Check(name="tests_after", status="not_run", detail=reason), None
    new = runner.run(after, before)
    return baseline, _compare(old, new), SuiteComparison(before=old, after=new)


def _count(result: SuiteResult, status: str) -> int:
    return sum(case.status == status for case in result.cases)


def _problem(result: SuiteResult) -> str | None:
    """Why this run proves nothing, whatever its cases say."""
    if result.timed_out:
        return "The test run was stopped because it took too long"
    if not result.cases:
        return f"No test results were recorded (exit code {result.exit_code})"
    if (result.exit_code == 0) != (_count(result, "failed") == 0):
        return f"The exit code {result.exit_code} does not fit the recorded results"
    if _count(result, "passed") == 0:
        return "No test passed"
    return None


def _baseline(result: SuiteResult) -> Check:
    problem = _problem(result)
    passed, failed, total = _count(result, "passed"), _count(result, "failed"), len(result.cases)
    detail = problem or f"{passed} of {total} tests passed before the change, {failed} failed"
    return Check(
        name="tests_baseline",
        status="inconclusive" if problem else "failed" if failed else "passed",
        detail=detail,
        command=result.command,
        duration_ms=result.duration_ms,
    )


def _compare(old: SuiteResult, new: SuiteResult) -> Check:
    comparison = SuiteComparison(before=old, after=new)
    failed_before = {case.name for case in old.cases if case.status == "failed"}
    # This counts a test that was skipped before, and a new name: that is a file that no longer loads.
    broken = [c.name for c in new.cases if c.status == "failed" and c.name not in failed_before]
    problem = _problem(new)
    if broken:
        shown = ", ".join(broken[:5])[:1500]
        status, detail = "failed", f"{len(broken)} tests fail that did not fail before: {shown}"
    elif problem is not None:
        status, detail = "inconclusive", problem
    elif comparison.broken() or len(new.cases) < len(old.cases):
        missing = len(comparison.broken())
        status, detail = "inconclusive", f"{missing} tests that passed before did not run or were skipped"
    elif unclear := [case.name for case in new.cases if case.status != "passed" and is_repeat(case.name)]:
        # One of them may have failed before and another one now.
        shown = ", ".join(unclear[:5])[:1500]
        status = "inconclusive"
        detail = f"Several tests have the same name and not all passed, so a new failure can hide: {shown}"
    else:
        status = "passed"
        detail = f"{_count(new, 'passed')} of {len(new.cases)} tests passed after the change, no new failure"
    return Check.model_validate(
        {
            "name": "tests_after",
            "status": status,
            "detail": detail,
            "command": new.command,
            "duration_ms": new.duration_ms,
        }
    )
