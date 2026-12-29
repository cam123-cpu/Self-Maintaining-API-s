"""The ledger from start to end, with the scanner and the tests replaced by stubs."""

from collections.abc import Callable

import make_samples
import pytest

from sma import contracts as c
from sma import scan as scanner
from sma.errors import RunnerRefused, WorkerError
from sma.interfaces import artifacts
from sma.safety import apply_edits
from sma.verify import checks, verify
from sma.verify.checks import parses
from sma.verify.execution import optional_lines

PY = make_samples.BUNDLES["verified"]
TS = make_samples.BUNDLES["draft"]


class FakeRunner:
    __test__ = False
    is_security_boundary = False

    def __init__(self, before: c.SuiteResult, after: c.SuiteResult) -> None:
        self.results = [before, after]
        self.calls: list[tuple[str, str]] = []

    def run(self, snapshot: c.Snapshot, original: c.Snapshot, timeout_s: int = 600) -> c.SuiteResult:
        self.calls.append((snapshot.id, original.id))
        return self.results[len(self.calls) - 1]


def suite(
    lines: tuple[int, ...] = tuple(range(1, 40)), path: str = "app/payments.py", **statuses: str
) -> c.SuiteResult:
    cases = statuses or {"a": "passed", "b": "passed"}
    return c.SuiteResult(
        command="pytest",
        exit_code=1 if "failed" in cases.values() else 0,
        duration_ms=5,
        cases=tuple(c.CaseResult(name=name, status=status) for name, status in cases.items()),
        executed=(c.ExecutedLines(path=path, lines=lines),),
    )


@pytest.fixture(autouse=True)
def clean_scanner(store: object, monkeypatch: pytest.MonkeyPatch) -> None:
    for text in (make_samples.SHOP_PY, make_samples.SHOP_TS):
        artifacts().put(text.encode())
    set_scan(monkeypatch)
    set_contract(monkeypatch)


def set_scan(
    patch: pytest.MonkeyPatch, sites: tuple[c.CallSite, ...] = (), skipped: tuple[c.SkippedFile, ...] = ()
) -> None:
    def scan(snapshot: c.Snapshot, release: c.Release) -> c.ScanReport:
        return c.ScanReport(
            snapshot_id=snapshot.id, release_id=release.id, sites=sites, skipped=skipped, complete=not skipped
        )

    patch.setattr(scanner, "scan", scan, raising=False)


def set_contract(
    patch: pytest.MonkeyPatch, answer: Callable[[c.CallSite], str | None] = lambda site: "passed"
) -> None:
    def check_contract(
        snapshot: c.Snapshot, sites: list[c.CallSite], release: c.Release
    ) -> list[c.SiteContract]:
        found = [(site, answer(site)) for site in sites]
        return [c.SiteContract(site_id=s.id, status=status, detail="stub") for s, status in found if status]

    patch.setattr(scanner, "check_contract", check_contract, raising=False)


def run(
    runner: FakeRunner | None = None, bundle: c.RunBundle = PY, **changes: object
) -> c.VerificationReport:
    values = {
        "before": bundle.snapshot,
        "scan": bundle.scan,
        "plan": bundle.plan,
        "edits": bundle.edits,
        "release": bundle.release,
        "runner": runner,
    } | changes
    if "after" not in values:
        values["after"] = apply_edits(bundle.snapshot, values["edits"])
    return verify(**values)  # type: ignore[arg-type]


def status(report: c.VerificationReport) -> dict[str, str]:
    return {check.name: check.status for check in report.checks}


def not_passed(report: c.VerificationReport) -> dict[str, str]:
    return {name: value for name, value in status(report).items() if value != "passed"}


def after_site(index: int, text: str) -> c.CallSite:
    """A rescan site in the patched sample, found by its text."""
    data = apply_edits(PY.snapshot, PY.edits)
    body = artifacts().get(data.files[0].sha256)
    start = body.index(text.encode())
    values = PY.scan.sites[index].model_dump() | {"start_byte": start, "end_byte": start + len(text.encode())}
    values["window"] = {"start_byte": 0, "end_byte": len(body)}
    return c.CallSite.model_validate(values)


# --- Labels ---


def test_everything_passes() -> None:
    runner = FakeRunner(suite(), suite())
    report = run(runner)
    assert not_passed(report) == {"types_delta": "not_run"}
    assert report.label == "verified"
    assert report.patch_id == c.compute_patch_id(PY.patch)
    assert all(site.executed and site.contract == "passed" for site in report.sites)
    after = apply_edits(PY.snapshot, PY.edits)
    assert runner.calls == [(PY.snapshot.id, PY.snapshot.id), (after.id, PY.snapshot.id)]
    c.RunBundle.model_validate(
        PY.model_dump() | {"verification": report.model_dump(), "after": after.model_dump()}
    )


def test_tests_off_is_not_verified() -> None:
    report = run(None)
    assert not_passed(report) == {
        "types_delta": "not_run",
        "tests_baseline": "not_run",
        "tests_after": "not_run",
        "changed_lines_executed": "not_run",
    }
    assert report.label == "not_verified" and report.tests is None
    assert all(site.executed is None for site in report.sites)


def test_typescript_without_a_type_check_is_never_verified() -> None:
    runner = FakeRunner(suite(path="src/checkout.ts"), suite(path="src/checkout.ts"))
    report = run(runner, TS)
    assert status(report)["types_delta"] == "not_run"
    assert report.languages == ("typescript",)
    assert report.label == "partly_verified"


def test_site_that_no_test_ran() -> None:
    report = run(FakeRunner(suite(), suite(lines=(1, 2, 3, 4, 8))))
    assert not_passed(report)["changed_lines_executed"] == "failed"
    assert [site.executed for site in report.sites] == [True, True, False]
    assert report.label == "partly_verified"


# --- Failures before the tests: nothing is run ---


def never() -> FakeRunner:
    return FakeRunner(suite(), suite())


def assert_rejected(
    report: c.VerificationReport, name: str, runner: FakeRunner, value: str = "failed"
) -> None:
    assert status(report)[name] == value
    assert report.label == "rejected"
    assert runner.calls == [], "tests of a rejected patch must not run"
    assert status(report)["tests_after"] == "not_run"
    assert [check.name for check in report.checks] == list(c.CHECK_NAMES)


def test_gate_failure_stops_everything(monkeypatch: pytest.MonkeyPatch) -> None:
    def crash(*_: object) -> None:
        raise AssertionError("the scanner must not run on a refused patch")

    monkeypatch.setattr(scanner, "scan", crash)
    runner = never()
    bad = PY.edits[0].model_copy(update={"replacement_b64": c.encode_replacement(b'eval("x")')})
    report = run(runner, edits=(bad, *PY.edits[1:]))
    assert_rejected(report, "forbidden_content", runner)
    assert {site.contract for site in report.sites} == {"not_run"}
    assert "forbidden_content" in report.checks[-1].detail


def test_edit_in_a_file_without_a_site_still_gives_a_report() -> None:
    runner = never()
    edit = PY.edits[0].model_copy(update={"path": "ci.yml"})
    report = run(runner, edits=(edit,), after=PY.snapshot)
    assert_rejected(report, "edits_apply", runner)


def test_broken_python() -> None:
    runner = never()
    bad = PY.edits[0].model_copy(update={"replacement_b64": c.encode_replacement(b'"2026-10-01')})
    assert_rejected(run(runner, edits=(bad, *PY.edits[1:])), "parses", runner)


@pytest.mark.parametrize(("code", "value"), [("parse_error", "failed"), ("timeout", "inconclusive")])
def test_typescript_the_worker_cannot_read(monkeypatch: pytest.MonkeyPatch, code: str, value: str) -> None:
    set_scan(monkeypatch, skipped=(c.SkippedFile(path="src/checkout.ts", code=code, detail="x"),))
    runner = never()
    report = run(runner, TS)
    assert_rejected(report, "parses", runner, value)
    assert status(report)["idempotent"] == status(report)["old_usage_gone"] == "inconclusive"


def test_a_worker_crash_on_the_rescan_proves_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    crash = c.SkippedFile(path="(TypeScript worker)", code="worker_crash", detail="x")
    set_scan(monkeypatch, skipped=(crash,))
    runner = never()
    report = run(runner, TS)
    assert_rejected(report, "parses", runner, "inconclusive")
    assert status(report)["idempotent"] == status(report)["old_usage_gone"] == "inconclusive"
    # The crash says nothing about Python files, which another scanner reads.
    assert status(run(None))["parses"] == "passed"


def test_old_usage_found_again(monkeypatch: pytest.MonkeyPatch) -> None:
    again = after_site(1, 'requests.post(f"{API}/payments", headers=HEADERS, json=body, timeout=10)')
    set_scan(monkeypatch, (again,))
    runner = never()
    report = run(runner)
    assert_rejected(report, "old_usage_gone", runner)
    assert status(report)["idempotent"] == "failed"


def test_uncertain_old_usage_counts_too(monkeypatch: pytest.MonkeyPatch) -> None:
    again = after_site(1, 'requests.post(f"{API}/payments", headers=HEADERS, json=body, timeout=10)')
    set_scan(monkeypatch, (again.model_copy(update={"confidence": "possible"}),))
    report = run(never())
    assert status(report)["old_usage_gone"] == "failed" and status(report)["idempotent"] == "passed"


def test_second_run_would_edit_somewhere_else(monkeypatch: pytest.MonkeyPatch) -> None:
    set_scan(monkeypatch, (after_site(1, "import requests"),))
    runner = never()
    report = run(runner)
    assert_rejected(report, "idempotent", runner)
    assert status(report)["old_usage_gone"] == "passed"


def test_site_left_for_a_person_does_not_break_idempotence(monkeypatch: pytest.MonkeyPatch) -> None:
    """The third site is reported, so finding it again, shifted by the other edits, is expected."""
    keep = PY.scan.sites[2]
    routes = tuple(
        route
        if route.site_id != keep.id
        else c.SiteRoute(site_id=keep.id, route="report", reason="ambiguous_value", detail="x")
        for route in PY.plan.routes
    )
    plan = PY.plan.model_copy(update={"routes": routes})
    edits = tuple(edit for edit in PY.edits if edit.site_id != keep.id)
    before = artifacts().get(PY.snapshot.files[0].sha256)
    after = artifacts().get(apply_edits(PY.snapshot, edits).files[0].sha256)
    text = before[keep.start_byte : keep.end_byte]
    start = after.index(text)
    assert start != keep.start_byte
    found = keep.model_dump() | {"start_byte": start, "end_byte": start + len(text)}
    found["window"] = {"start_byte": start, "end_byte": start + len(text)}
    set_scan(monkeypatch, (c.CallSite.model_validate(found),))
    report = run(FakeRunner(suite(), suite()), plan=plan, edits=edits)
    assert not_passed(report) == {"types_delta": "not_run", "sites_resolved": "failed"}
    assert report.label == "partly_verified"


@pytest.mark.parametrize(
    ("answer", "value", "label"),
    [
        ("failed", "failed", "rejected"),
        ("inconclusive", "inconclusive", "partly_verified"),
        (None, "inconclusive", "partly_verified"),
    ],
)
def test_new_contract(monkeypatch: pytest.MonkeyPatch, answer: str | None, value: str, label: str) -> None:
    first = PY.scan.sites[0].id
    set_contract(monkeypatch, lambda site: answer if site.id == first else "passed")
    report = run(FakeRunner(suite(), suite()))
    assert status(report)["new_contract"] == value
    assert report.label == label


def test_contract_is_checked_at_the_shifted_place(monkeypatch: pytest.MonkeyPatch) -> None:
    after = apply_edits(PY.snapshot, PY.edits)
    body = artifacts().get(after.files[0].sha256)
    seen: list[bytes] = []
    set_contract(monkeypatch, lambda site: seen.append(body[site.start_byte : site.end_byte]) or "passed")
    run(None)
    assert seen[0] == b'"2026-10-01"' and seen[2].startswith(b"payment[")


def test_incomplete_scan_leaves_sites_unresolved() -> None:
    skipped = (c.SkippedFile(path="x.py", code="parse_error", detail="x"),)
    scan = PY.scan.model_copy(update={"skipped": skipped, "complete": False})
    report = run(FakeRunner(suite(), suite()), scan=scan)
    assert status(report)["sites_resolved"] == "inconclusive" and report.label == "partly_verified"


# --- Test results ---


@pytest.mark.parametrize(
    ("before", "after", "baseline", "result", "label"),
    [
        (suite(), suite(a="passed", b="failed"), "passed", "failed", "rejected"),
        (suite(), suite(a="passed"), "passed", "inconclusive", "not_verified"),
        (suite(), suite(a="passed", b="skipped"), "passed", "inconclusive", "not_verified"),
        (suite(), suite(**{"x (could not be loaded)": "failed"}), "passed", "failed", "rejected"),
        (suite(a="passed", b="failed"), suite(a="passed", b="failed"), "failed", "passed", "partly_verified"),
        (suite(a="passed", b="failed"), suite(), "failed", "passed", "partly_verified"),
        (suite(a="passed", b="skipped"), suite(a="passed", b="failed"), "passed", "failed", "rejected"),
        (suite(a="passed", b="skipped"), suite(), "passed", "passed", "verified"),
        (suite(a="skipped"), suite(), "inconclusive", "not_run", "not_verified"),
        (suite().model_copy(update={"cases": ()}), suite(), "inconclusive", "not_run", "not_verified"),
        (suite(), suite().model_copy(update={"cases": ()}), "passed", "inconclusive", "not_verified"),
        (suite(), suite().model_copy(update={"exit_code": 3}), "passed", "inconclusive", "not_verified"),
        (
            suite(),
            suite(a="passed", b="failed").model_copy(update={"exit_code": 0}),
            "passed",
            "failed",
            "rejected",
        ),
        (
            suite(),
            suite().model_copy(update={"cases": (), "timed_out": True, "exit_code": None}),
            "passed",
            "inconclusive",
            "not_verified",
        ),
        (
            suite().model_copy(update={"cases": (), "timed_out": True, "exit_code": None}),
            suite(),
            "inconclusive",
            "not_run",
            "not_verified",
        ),
    ],
)
def test_comparison(
    before: c.SuiteResult, after: c.SuiteResult, baseline: str, result: str, label: str
) -> None:
    report = run(FakeRunner(before, after))
    assert (status(report)["tests_baseline"], status(report)["tests_after"]) == (baseline, result)
    assert report.label == label


def test_model_edits_are_never_verified() -> None:
    edits = tuple(edit.model_copy(update={"author": "model"}) for edit in PY.edits)
    report = run(FakeRunner(suite(), suite()), edits=edits)
    assert report.has_model_edits and report.label == "partly_verified"


def test_harness_and_worker_errors_are_not_results(monkeypatch: pytest.MonkeyPatch) -> None:
    class Refuses(FakeRunner):
        def run(self, *_: object, **__: object) -> c.SuiteResult:
            raise RunnerRefused("no")

    with pytest.raises(RunnerRefused):
        run(Refuses(suite(), suite()))

    def crash(*_: object) -> None:
        raise WorkerError("gone")

    monkeypatch.setattr(scanner, "scan", crash)
    with pytest.raises(WorkerError):
        run(None)
    with pytest.raises(ValueError, match="at least one edit"):
        run(None, edits=())


def test_lines_that_may_not_have_run() -> None:
    source = b'f = lambda p: p["a"]\ng = x if y else z\nh = 1\n'
    source += b"k = a and (\n    b\n)\nm = [\n    i.a\n    for i in h\n]\n"
    assert optional_lines(source) == {1, 2, 5, 8}


@pytest.mark.parametrize(
    "line",
    [
        "def fee(i): return i",
        "async def fee(i): return i",
        "class A: x = 1",
        "if a: b = 1",
        "for a in b: c = a",
        "while a: b = 1",
        "with a: b = 1",
        "[a for a in b if a.c]",
        "assert a, a.b",
    ],
)
def test_a_body_on_the_header_line_may_not_have_run(line: str) -> None:
    assert optional_lines(f"x = 1\n{line}\n".encode()) == {2}


@pytest.mark.parametrize("keyword", ["else", "elif c", "finally", "except E", "case 1"])
def test_every_kind_of_one_line_block(keyword: str) -> None:
    head = {
        "else": "if a:\n    b = 1\n",
        "elif c": "if a:\n    b = 1\n",
        "case 1": "match a:\n    ",
    }.get(keyword, "try:\n    b = 1\n")
    source = f"{head}{keyword}: d = 1\n"
    assert optional_lines(source.encode()) == {source.count("\n")}


# --- A file that the rescan says nothing about ---


@pytest.mark.parametrize("path", ["tool.pyw", "Tool.PY", "a.pyi"])
def test_every_kind_of_python_file_is_parsed(path: str) -> None:
    assert parses({path: b"x = = 1\n"}, clean_rescan()).status == "failed"
    assert parses({path: b"x = 1\n"}, clean_rescan()).status == "passed"


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ([], "passed"),
        ([{"path": "a.ts", "code": "parse_error", "detail": "x"}], "failed"),
        (WorkerError("gone"), "inconclusive"),
    ],
)
def test_the_worker_reads_every_edited_script(
    monkeypatch: pytest.MonkeyPatch, answer: list[dict[str, str]] | Exception, expected: str
) -> None:
    def call(op: str, body: dict[str, object]) -> dict[str, object]:
        if isinstance(answer, Exception):
            raise answer
        return {"skipped": answer}

    monkeypatch.setattr(checks, "call_worker", call)
    contents = {"a.ts": b"x"}
    rescan = checks.with_syntax_errors(clean_rescan(), contents, TS.release)
    assert parses(contents, rescan).status == expected
    assert rescan.complete == (expected == "passed")


def clean_rescan() -> c.ScanReport:
    return c.ScanReport(snapshot_id=TS.snapshot.id, release_id=TS.release.id, complete=True)
