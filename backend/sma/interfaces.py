"""The only calls between modules (docs/ARCHITECTURE.md section 12).

Each Protocol describes a package: `sma.scan` must export the functions of `ScanModule` from its `__init__`,
with the same parameter names. `tests/core/test_import_direction.py` compares the signatures.
Callers import the package function directly; until it exists, stub it against these signatures.

Rules for every function: inputs are never changed, results are deterministic unless a model is involved, and
only the listed exceptions (from `sma.errors`) may escape. `ArtifactMissing` may come from any function that
reads file contents, so it is not repeated.
"""

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Protocol

from sma.contracts import (
    Abstention,
    Approval,
    Budget,
    CallSite,
    ChangeSpec,
    Check,
    Delivery,
    DeliveryTarget,
    Edit,
    Plan,
    PullRequestDraft,
    Release,
    Repo,
    RepoArchive,
    ReviewResult,
    RunBundle,
    ScanReport,
    SiteContract,
    Snapshot,
    TestRunner,
    VerificationReport,
)

# Raises KillSwitchEngaged or RunCancelled when work must stop; otherwise returns.
StopCheck = Callable[[], None]


class ArtifactStore(Protocol):
    """Content-addressed bytes. File contents of every Snapshot, both sides of every Release and all patches
    are here under their SHA-256, so a hash in a contract is enough to read the content."""

    def put(self, data: bytes) -> str:
        """Save and return the SHA-256. Saving the same bytes twice is not an error."""
        ...

    def get(self, sha256: str) -> bytes:
        """Raises ArtifactMissing if the content is absent or does not match its hash."""
        ...


_store: ArtifactStore | None = None


def set_artifact_store(store: ArtifactStore | None) -> None:
    """Called once at startup by the CLI or server, and by the `store` test fixture."""
    global _store
    _store = store


def artifacts() -> ArtifactStore:
    """The process-wide store. Look it up on each use; do not keep it in a module variable."""
    if _store is None:
        raise RuntimeError("no artifact store: call set_artifact_store() first")
    return _store


class DetectModule(Protocol):
    def build_release(
        self, provider: str, from_version: str, to_version: str, old_path: Path, new_path: Path
    ) -> Release:
        """Diff two local files (spec, wheel or npm tarball) and merge the provider's reviewed pack.

        Before anything is compared, each file has to prove that it is this package in this version. The proof
        is in `Release.from_identity` and `to_identity`. After a failure nothing is saved.
        Puts both files in the artifact store; `from_sha` and `to_sha` are their hashes. A missing oasdiff is
        a note in `crosscheck_notes`, never a failure. Anything not covered is a change of kind `unknown`.
        Raises UnknownProvider, ArtifactIdentityError, InvalidSpec, InputLimitExceeded, ReferenceRefused,
        DetectError.
        """
        ...


class SafetyModule(Protocol):
    def take_snapshot(self, repo: Repo, archive: RepoArchive | None = None) -> Snapshot:
        """List and store the repository's files without following links or running git.

        `archive` is required for a GitHub repository and refused for any other. Omissions go to `skipped`.
        Raises SnapshotError.
        """
        ...

    def apply_edits(self, snapshot: Snapshot, edits: Sequence[Edit]) -> Snapshot:
        """Return a new Snapshot with all edits applied, from the end of each file backwards.

        All or nothing. Two insertions at the same offset count as an overlap. No edits returns an equal
        Snapshot. Raises EditError for an unknown path, wrong hash, span outside the file or overlap.
        """
        ...

    def make_patch(self, before: Snapshot, after: Snapshot) -> str:
        """Unified diff with `a/` and `b/` paths, sorted by path; empty when nothing changed.

        `compute_patch_id` hashes this exact string. Raises EditError if a changed file is not UTF-8.
        """
        ...

    def check_patch(
        self, before: Snapshot, after: Snapshot, scan: ScanReport, edits: Sequence[Edit], release: Release
    ) -> list[Check]:
        """The gate: exactly `edits_apply`, `allowed_paths`, `edit_windows`, `forbidden_content` and
        `secrets`, in that order. A violation is a `failed` Check. If a check cannot run, it is
        `inconclusive`, which also rejects the patch. Raises nothing."""
        ...


class ScanModule(Protocol):
    def scan(self, snapshot: Snapshot, release: Release) -> ScanReport:
        """Find every place affected by `release.changes`, plus version pins, whether or not approved.

        The same token affected by two changes gives two sites. Sites are sorted by path, start_byte,
        change_id. A source file that cannot be read is listed in `skipped` and makes the scan incomplete; so
        does a worker crash, even when the retry succeeds. Raises ScanError, WorkerError (after the one
        retry)."""
        ...

    def check_contract(
        self, snapshot: Snapshot, sites: Sequence[CallSite], release: Release
    ) -> list[SiteContract]:
        """Compare each site with the new spec or SDK (`release.to_sha`). One result per site, in order.

        Spans must be valid in `snapshot`: after edits, the caller shifts them and keeps the site IDs.
        A value that is not literal is `inconclusive`, never `passed`. Raises ScanError, WorkerError.
        """
        ...


class FixModule(Protocol):
    def plan(
        self,
        scan: ScanReport,
        release: Release,
        approvals: Sequence[Approval],
        repo: Repo,
        has_model: bool,
        abstentions: Sequence[Abstention] = (),
    ) -> Plan:
        """Choose a route for every site and one delivery mode. Pure; use `Approval.permits` for R7.

        Call it again with `abstentions` after a fixer gave up on a site: those sites become `report` with the
        abstention's code, and the merge-safety rule runs again. If a pin can no longer move, its route
        becomes `report` with `pin_blocked` and the caller drops its edits. Raises nothing.
        """
        ...

    def codemod(self, snapshot: Snapshot, site: CallSite, change: ChangeSpec) -> list[Edit] | Abstention:
        """Apply `change.transform` at one site, following the rules in the transform's docstring.

        The list is never empty. Edits stay inside the site's window or its import spans and have author
        `codemod`. Raises ScanError, WorkerError; the caller turns either into a tool_error.
        """
        ...


class LlmModule(Protocol):
    def propose(
        self, snapshot: Snapshot, site: CallSite, change: ChangeSpec, budget: Budget
    ) -> list[Edit] | Abstention:
        """Ask the model for an edit at one site; at most three attempts. The list is never empty.

        Refusal, invalid output, API failure and an empty budget are all Abstentions. The result still has to
        pass the gate. Raises RunCancelled.
        """
        ...

    def review(
        self, changes: Sequence[ChangeSpec], patch_text: str, report: VerificationReport, budget: Budget
    ) -> ReviewResult:
        """Look for reasons not to send the patch. Any failure is status `not_run` with a reason.

        An objection to a site that is not in `report.sites` is dropped. Raises RunCancelled.
        """
        ...


class VerifyModule(Protocol):
    def verify(
        self,
        before: Snapshot,
        after: Snapshot,
        scan: ScanReport,
        plan: Plan,
        edits: Sequence[Edit],
        release: Release,
        runner: TestRunner | None,
    ) -> VerificationReport:
        """Run the gate (`safety.check_patch`) and every other check, and compute the label.

        Call it only with edits. All 14 checks are present even after an early failure; those not reached are
        `not_run` with the reason. `runner=None` means test execution is off.
        `idempotent` passes when a rescan of `after` finds no `exact` site with a transform in the edited
        files, except the sites that `plan` routes to `report`.
        Raises ScanError, WorkerError, RunnerRefused, RunnerError. Failing tests are a result, not an error.
        """
        ...


class PublishModule(Protocol):
    def download_archive(self, repo: Repo) -> RepoArchive:
        """Read-only: fetch a GitHub repository's tarball at the head of its base branch into the store.
        Raises PublishDisabled, RateLimited, DeliveryError."""
        ...

    def compose(self, bundle: RunBundle) -> PullRequestDraft:
        """Fill the fixed template from the bundle. Pure. `is_draft` comes from `decide_outcome`.

        Raises ComposeError if the outcome is not a pull request, SecretFound if outgoing text has a secret.
        """
        ...

    def deliver(self, draft: PullRequestDraft, target: DeliveryTarget, check_stop: StopCheck) -> Delivery:
        """Write the dry-run files, or create at most one branch and one pull request on GitHub.

        Calls `check_stop` before every write. Safe to call again after a failure. A human's push to our
        branch gives state `blocked`; a pull request closed by a human stays `closed_by_human`.
        Raises PublishDisabled, RouteRefused, BaseBranchMoved, RateLimited, DeliveryError, KillSwitchEngaged,
        RunCancelled.
        """
        ...
