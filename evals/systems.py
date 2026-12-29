"""The compared systems. Each turns one repository and one release into edits and reported sites."""

import json
import re
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path

from evals.cases import ROOT, SPECS, Case, ReleaseFiles, change_key
from evals.score import FoundSite, Outcome
from sma.config import Settings
from sma.contracts import (
    Approval,
    CallSite,
    ChangeSpec,
    Edit,
    MoveResponseField,
    Release,
    RenameRequestField,
    RenameSymbol,
    Repo,
    ScanReport,
    SetVersionPin,
    Snapshot,
    Span,
    TestRunner,
    decide_outcome,
    encode_replacement,
)
from sma.db import Database, DiskStore, now
from sma.detect import build_release
from sma.errors import RunnerError, RunnerRefused
from sma.interfaces import artifacts, set_artifact_store
from sma.pipeline import Pipeline, load_state
from sma.safety import apply_edits, check_patch, take_snapshot
from sma.verify.labels import languages_of
from sma.verify.suites import compare_tests

SOURCE_SUFFIXES = (".py", ".ts", ".tsx", ".js", ".mjs", ".cjs")
BROKEN_FIXTURE = "the tests of this fixture fail before any change"
# New text from a spec that may be put into code. Anything else could be code itself.
_NAME = re.compile(r"[A-Za-z_$][\w$-]*", re.ASCII)
_IDENTIFIER = re.compile(r"[A-Za-z_$][\w$]*", re.ASCII)
_VERSION = re.compile(r"[\w.:-]+", re.ASCII)


@dataclass(frozen=True)
class Bench:
    """One temporary database and artifact store, shared by all cases of a run."""

    db: Database
    pipeline: Pipeline
    releases: dict[ReleaseFiles, Release]

    def release(self, files: ReleaseFiles) -> Release:
        if files not in self.releases:
            release = build_release(
                files.provider, files.from_version, files.to_version, SPECS / files.old, SPECS / files.new
            )
            self.db.save_release(release)
            for change in release.changes:
                self._approve(release, change.id)
            self.releases[files] = release
        return self.releases[files]

    def _approve(self, release: Release, change_id: str) -> None:
        """The hardest case for the fixers: an operator who approves and confirms everything."""
        change = next(item for item in release.changes if item.id == change_id)
        approval = Approval(
            change_id=change_id,
            fingerprint=change.fingerprint,
            decision="approve",
            replacement_confirmed=True,
            decided_at=now(),
        )
        if approval.permits(change):
            self.db.decide(change_id, approval, "evals")

    def repo(self, case: Case) -> Repo:
        repo = Repo(
            id=f"repo_{case.id}",
            numeric_id=self.db.next_local_id(),
            name=case.id,
            source="fixture",
            root=str(ROOT / case.repo),
            allow_unverified_draft=True,
        )
        self.db.save_repo(repo, "evals")
        return repo


@contextmanager
def open_bench() -> Iterator[Bench]:
    # `ignore_cleanup_errors`: Windows may hold the database file for a moment.
    with tempfile.TemporaryDirectory(prefix="sma-evals-", ignore_cleanup_errors=True) as name:
        settings = Settings(data_dir=Path(name), offline=True)  # no key, no tests, no publishing
        set_artifact_store(DiskStore(settings.data_dir / "artifacts"))
        db = Database(settings.data_dir / "sma.db")
        try:
            yield Bench(db, Pipeline(db, settings), {})
        finally:
            db.close()
            set_artifact_store(None)


def rules_only(bench: Bench, repo: Repo, release: Release) -> Outcome:
    """The product itself, from snapshot to delivery files, without a model."""
    run_id = bench.db.create_run(repo.id, release.id, "evals").summary.id
    bench.pipeline.execute(run_id)
    record = bench.db.run(run_id)
    bundle = load_state(bench.db, record).bundle()
    if record.summary.status != "finished" or bundle is None:
        error = record.summary.error
        return Outcome(error=f"{error.code}: {error.message}" if error else record.summary.status)
    keys = {change.id: change_key(change) for change in release.changes}
    of_body = {change.id for change in release.changes if _is_about_the_body(change)}
    reasons = {item.site_id: f"{item.code}: {item.detail}" for item in bundle.abstentions}
    sites = tuple(
        FoundSite(
            path=site.path,
            start=site.start_byte,
            end=site.end_byte,
            line=site.line,
            window=(site.window.start_byte, site.window.end_byte),
            change=keys[site.change_id],
            certain=site.confidence != "possible",
            left_because=reasons.get(site.id),
            of_body=site.change_id in of_body,
        )
        for site in bundle.scan.sites
    )
    rejected = None
    if decide_outcome(bundle) == "rejected" and bundle.verification is not None:
        failed = [check for check in bundle.verification.checks if check.status in ("failed", "inconclusive")]
        rejected = "; ".join(f"{check.name}: {check.detail}" for check in failed)[:2000]
    return Outcome(edits=bundle.edits, sites=sites, rejected=rejected, scan=bundle.scan)


def _is_about_the_body(change: ChangeSpec) -> bool:
    return change.location.direction == "request" and (change.location.pointer or "").startswith("/")


def search_replace(bench: Bench, repo: Repo, release: Release) -> Outcome:
    """What one gets from the same change list with a text editor: every match in every source file."""
    snapshot = take_snapshot(repo)
    keys = {change.id: change_key(change) for change in release.changes}
    edits: dict[tuple[str, int], Edit] = {}
    sites: list[FoundSite] = []
    places: list[CallSite] = []
    for file in snapshot.files:
        if not file.path.endswith(SOURCE_SUFFIXES):
            continue
        content = artifacts().get(file.sha256)
        for change in release.changes:
            for start, end, text in _matches(change.transform, change.location.symbol, content):
                if any(
                    path == file.path and start < e.end_byte for (path, at), e in edits.items() if at <= start
                ):
                    continue
                edits[file.path, start] = Edit(
                    path=file.path,
                    file_sha256=file.sha256,
                    start_byte=start,
                    end_byte=end,
                    replacement_b64=encode_replacement(text),
                    site_id=f"site_{len(edits):016x}",
                    author="codemod",
                )
                line = content.count(b"\n", 0, start) + 1
                key = keys[change.id]
                sites.append(FoundSite(file.path, start, end, line, (start, end), key, True, None))
                edit = edits[file.path, start]
                places.append(
                    CallSite(
                        id=edit.site_id,
                        change_id=change.id,
                        language=languages_of([edit])[0],
                        path=file.path,
                        start_byte=start,
                        end_byte=end,
                        line=line,
                        end_line=line,
                        target="text match",
                        confidence="possible",
                        reason="The text matches",
                        window=Span(start_byte=start, end_byte=end),
                    )
                )
    scan = ScanReport(snapshot_id=snapshot.id, release_id=release.id, sites=tuple(places), complete=True)
    return Outcome(edits=tuple(edits.values()), sites=tuple(sites), scan=scan)


def _matches(transform: object, symbol: object, content: bytes) -> Iterator[tuple[int, int, bytes]]:
    """Changes to argument lists cannot be expressed as search and replace, so they give nothing. Nor does a
    new name that is not plain: it comes from a data file and would become code."""
    pairs: list[tuple[str, str]] = []
    if isinstance(transform, RenameSymbol):
        old = str(getattr(symbol, "name", "")).rpartition(".")[2]
        if _IDENTIFIER.fullmatch(transform.new_name):
            pairs = [(rf"\b{re.escape(old)}\b", transform.new_name)]
    elif isinstance(transform, RenameRequestField):
        if _NAME.fullmatch(transform.new_name):
            pairs = [(rf"\b{re.escape(transform.old_name)}\b", transform.new_name)]
    elif isinstance(transform, MoveResponseField):
        old = re.escape(transform.from_path[-1])
        if all(_IDENTIFIER.fullmatch(key) for key in transform.to_path):
            pairs.append((rf"\.{old}\b", "." + ".".join(transform.to_path)))
        quoted = "".join(f"[{json.dumps(key)}]" for key in transform.to_path)
        pairs.append((rf"\[[\"']{old}[\"']\]", quoted))
    elif isinstance(transform, SetVersionPin) and _VERSION.fullmatch(transform.to_value):
        pairs = [(re.escape(value), transform.to_value) for value in transform.from_values]
    for pattern, new in pairs:
        for match in re.finditer(pattern.encode(), content):
            yield match.start(), match.end(), new.encode()


SYSTEMS: Mapping[str, Callable[[Bench, Repo, Release], Outcome]] = {
    "search_replace": search_replace,
    "rules_only": rules_only,
}


def run_case(
    bench: Bench, case: Case, system: str, runner: TestRunner | None
) -> tuple[Outcome, dict[str, bytes]]:
    """The outcome, and the original content of every file. An exception is a tool error, never a pass."""
    repo = bench.repo(case)
    snapshot = take_snapshot(repo)
    contents = {file.path: artifacts().get(file.sha256) for file in snapshot.files}
    started = time.monotonic()
    try:
        outcome = SYSTEMS[system](bench, repo, bench.release(case.release))
    except Exception as error:  # one broken case must not hide the others
        outcome = Outcome(error=f"{type(error).__name__}: {error}")
    duration = round((time.monotonic() - started) * 1000)
    tests, reason = None, None
    if case.tests is not None and outcome.error is None:
        if runner is None:
            reason = "test execution is off (SMA_TEST_EXECUTION)"
        elif not _may_run(snapshot, outcome, bench.release(case.release)):
            reason = "the edits did not pass the product's checks, and code that did not is never run"
            _check_baseline(snapshot, runner)
        else:
            tests = tests_pass(snapshot, outcome.edits, runner)
            if tests is None:
                reason = "the runner refused: see the reviewed list (backend/sma/verify/allowlist.py)"
    return replace(outcome, duration_ms=duration, tests=tests, not_tested=reason), contents


def _may_run(snapshot: Snapshot, outcome: Outcome, release: Release) -> bool:
    """The list of rule R5 covers a fixture as it is. What a system wrote into it has to pass the gate."""
    if not outcome.edits:
        return True
    if outcome.rejected is not None or outcome.scan is None:
        return False
    after = apply_edits(snapshot, outcome.edits)
    checks = check_patch(snapshot, after, outcome.scan, outcome.edits, release)
    return all(check.status == "passed" for check in checks)


def _check_baseline(snapshot: Snapshot, runner: TestRunner) -> None:
    """A broken fixture is an error of the benchmark, also where the edits are not tested."""
    try:
        result = runner.run(snapshot, snapshot)
    except (RunnerRefused, RunnerError):
        return
    if result.exit_code != 0 or not result.cases:
        raise ValueError(BROKEN_FIXTURE)


def tests_pass(snapshot: Snapshot, edits: tuple[Edit, ...], runner: TestRunner) -> bool | None:
    """Null when the runner refuses: only fixtures on the reviewed list of rule R5 may run."""
    try:
        baseline, after, _ = compare_tests(snapshot, apply_edits(snapshot, edits), runner)
    except (RunnerRefused, RunnerError):
        return None
    if baseline.status != "passed":
        raise ValueError(BROKEN_FIXTURE)
    return after.status == "passed"
