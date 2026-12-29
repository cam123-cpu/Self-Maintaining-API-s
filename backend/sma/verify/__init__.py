"""Verification: every check, in order, and the label that follows from them."""

from collections.abc import Mapping, Sequence

from sma import safety
from sma import scan as scanner
from sma.contracts import (
    CHECK_NAMES,
    Check,
    CheckName,
    Edit,
    Plan,
    Release,
    ScanReport,
    SiteVerification,
    Snapshot,
    SuiteComparison,
    TestRunner,
    VerificationReport,
    compute_patch_id,
)
from sma.errors import EditError
from sma.interfaces import artifacts
from sma.verify import checks
from sma.verify.execution import executed_sites
from sma.verify.labels import label_for, languages_of
from sma.verify.runner import FixtureRunner
from sma.verify.suites import compare_tests

__all__ = ["FixtureRunner", "verify"]


def verify(
    before: Snapshot,
    after: Snapshot,
    scan: ScanReport,
    plan: Plan,
    edits: Sequence[Edit],
    release: Release,
    runner: TestRunner | None,
) -> VerificationReport:
    if not edits:
        raise ValueError("verify needs at least one edit")
    edited_ids = {edit.site_id for edit in edits}
    edited = [site for site in scan.sites if site.id in edited_ids]
    ledger = {check.name: check for check in safety.check_patch(before, after, scan, edits, release)}
    contracts = {site.id: "not_run" for site in edited}
    executed: dict[str, bool] = {}
    tests: SuiteComparison | None = None
    stopped = _first_failure(ledger)
    paths = {edit.path for edit in edits}

    def contents_of(snapshot: Snapshot) -> dict[str, bytes]:
        return {file.path: artifacts().get(file.sha256) for file in snapshot.files if file.path in paths}

    if stopped is not None and ledger["edits_apply"].status == "passed":
        # The gate cannot read broken Python either. This is the reason that helps a person.
        broken = checks.python_error(contents_of(after), contents_of(before))
        if broken is not None:
            ledger["parses"] = broken
    if stopped is None:
        contents = contents_of(after)
        moved = checks.shifted_sites(scan.sites, edits, contents)
        rescan = checks.with_syntax_errors(scanner.scan(after, release), contents, release)
        results = checks.site_contracts(after, edited, moved, release)
        contracts = {item.site_id: item.status for item in results}
        for check in (
            checks.parses(contents, rescan, contents_of(before)),
            checks.idempotent(rescan, release, plan, moved, paths),
            checks.old_usage_gone(rescan, edited, moved),
            checks.new_contract(results, edited),
            checks.types_delta(languages_of(edits)),
            checks.sites_resolved(scan, plan, edited),
        ):
            ledger[check.name] = check
        stopped = _first_failure(ledger)
        if stopped is None and runner is not None:
            ledger["tests_baseline"], ledger["tests_after"], tests = compare_tests(before, after, runner)
            if tests is not None and not tests.after.timed_out:
                executed = executed_sites(edited, edits, contents, tests.after)
                ledger["changed_lines_executed"] = _executed_check(executed, languages_of(edits))

    if stopped is not None:
        reason = f"Not reached: the patch was already rejected by {stopped}"
    elif runner is None:
        reason = "Test execution is off for this repository"
    else:
        reason = "The tests gave no usable result"
    complete = tuple(
        ledger.get(name) or Check(name=name, status="not_run", detail=reason) for name in CHECK_NAMES
    )
    sites = tuple(
        SiteVerification.model_validate(
            {
                "site_id": site.id,
                "contract": contracts[site.id],
                "executed": executed.get(site.id, False) if tests is not None else None,
            }
        )
        for site in edited
    )
    languages = languages_of(edits)
    return VerificationReport(
        snapshot_id=before.id,
        patch_id=_patch_id(before, after),
        languages=languages,
        has_model_edits=any(edit.author == "model" for edit in edits),
        checks=complete,
        sites=sites,
        tests=tests,
        label=label_for(complete, sites, languages, edits),
    )


def _first_failure(ledger: Mapping[CheckName, Check]) -> str | None:
    """A check that already forbids a pull request, so that nothing more is run."""
    for name, check in ledger.items():
        if check.status == "failed" and name != "sites_resolved":
            return name
        if check.status == "inconclusive" and name not in ("new_contract", "types_delta", "sites_resolved"):
            return name
    return None


def _executed_check(executed: dict[str, bool], languages: Sequence[str]) -> Check:
    count = sum(executed.values())
    detail = f"A test ran the changed lines of {count} of {len(executed)} edited sites"
    if any(language != "python" for language in languages):
        detail += ". In JavaScript and TypeScript this includes a call that only ended in an error"
    status = "passed" if count == len(executed) else "failed"
    return Check.model_validate({"name": "changed_lines_executed", "status": status, "detail": detail})


def _patch_id(before: Snapshot, after: Snapshot) -> str:
    try:
        return compute_patch_id(safety.make_patch(before, after))
    except EditError:
        return compute_patch_id("")  # the gate has already refused this patch
