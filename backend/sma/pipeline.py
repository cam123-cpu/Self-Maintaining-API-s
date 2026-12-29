"""The two flows of docs/ARCHITECTURE.md section 3 as a resumable state machine.

Each stage saves its result in the artifact store and one row in the database. No model chooses the next step.
Any exception except a stop ends the run as `tool_error`, never as "nothing found".
"""

import threading
import time
import traceback
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, cast

from pydantic import BaseModel, ValidationError

from sma.config import Settings
from sma.contracts import (
    Abstention,
    Approval,
    CallSite,
    ChangeSpec,
    Contract,
    Delivery,
    DeliveryTarget,
    Edit,
    ErrorBody,
    Plan,
    PullRequestDraft,
    Release,
    RenameSymbol,
    Repo,
    ReviewResult,
    RunBundle,
    RunOutcome,
    ScanReport,
    Snapshot,
    StageName,
    TestRunner,
    VerificationLabel,
    VerificationReport,
    canonical_json,
    compute_change_key,
    decide_outcome,
)
from sma.db import Database, RunRecord
from sma.errors import BaseBranchMoved, KillSwitchEngaged, RateLimited, RunCancelled, SmaError
from sma.interfaces import (
    DetectModule,
    FixModule,
    LlmModule,
    PublishModule,
    SafetyModule,
    ScanModule,
    StopCheck,
    VerifyModule,
    artifacts,
)
from sma.safety.paths import edit_refusal

# Seconds. Child processes have shorter limits of their own; these catch what those miss.
STAGE_TIMEOUTS: Final[dict[StageName, float]] = {
    "snapshot": 300,
    "scan": 900,
    "plan": 60,
    "fix": 1800,
    "verify": 1800,
    "review": 600,
    "deliver": 600,
}
DETECT_TIMEOUT_S = 900.0
MAX_RESTARTS = 1
CLOSING_GRACE_S = 0.5  # for a stage that is about to reach its next stop check
MAX_INTERRUPTIONS = 1


class StageTimeout(SmaError):
    code = "stage_timeout"


class StageInterrupted(SmaError):
    """The process died twice in the same stage, so a third try would most likely kill it again."""

    code = "stage_interrupted"


class InvalidStageResult(SmaError):
    """Another module broke its interface, for example an empty fix without a reason (R2)."""

    code = "invalid_stage_result"


class _Shutdown(Exception):
    """The process is closing. The run stays `running` and resumes at the next start."""


@dataclass(frozen=True)
class Modules:
    detect: DetectModule
    safety: SafetyModule
    scan: ScanModule
    fix: FixModule
    llm: LlmModule
    verify: VerifyModule
    publish: PublishModule


def load_modules() -> Modules:
    from sma import detect, fix, llm, publish, safety, scan, verify

    return Modules(
        detect=cast(DetectModule, detect),
        safety=cast(SafetyModule, safety),
        scan=cast(ScanModule, scan),
        fix=cast(FixModule, fix),
        llm=cast(LlmModule, llm),
        verify=cast(VerifyModule, verify),
        publish=cast(PublishModule, publish),
    )


# --- What the stages save ---


class PlanResult(Contract):
    plan: Plan
    approvals: tuple[Approval, ...]  # as they were when the plan was made


class FixResult(Contract):
    plan: Plan  # made again after the last abstention
    edits: tuple[Edit, ...]
    abstentions: tuple[Abstention, ...]
    after: Snapshot | None
    patch: str


class DeliverResult(Contract):
    draft: PullRequestDraft
    delivery: Delivery


STAGE_RESULTS: Final[dict[StageName, type[BaseModel]]] = {
    "snapshot": Snapshot,
    "scan": ScanReport,
    "plan": PlanResult,
    "fix": FixResult,
    "verify": VerificationReport,
    "review": ReviewResult,
    "deliver": DeliverResult,
}


@dataclass
class RunState:
    run_id: str
    repo: Repo
    release: Release
    results: dict[StageName, Any] = field(default_factory=dict)

    @property
    def snapshot(self) -> Snapshot | None:
        return self.results.get("snapshot")

    @property
    def scan(self) -> ScanReport | None:
        return self.results.get("scan")

    @property
    def plan(self) -> PlanResult | None:
        return self.results.get("plan")

    @property
    def fix(self) -> FixResult | None:
        return self.results.get("fix")

    @property
    def verification(self) -> VerificationReport | None:
        return self.results.get("verify")

    @property
    def review(self) -> ReviewResult | None:
        return self.results.get("review")

    @property
    def delivered(self) -> DeliverResult | None:
        return self.results.get("deliver")

    def bundle(self) -> RunBundle | None:
        """Null until the fix stage, and the verify stage if there are edits, have finished."""
        if self.snapshot is None or self.scan is None or self.plan is None or self.fix is None:
            return None
        if self.fix.edits and self.verification is None:
            return None
        return RunBundle(
            run_id=self.run_id,
            repo=self.repo,
            release=self.release,
            approvals=self.plan.approvals,
            snapshot=self.snapshot,
            after=self.fix.after,
            scan=self.scan,
            plan=self.fix.plan,
            edits=self.fix.edits,
            abstentions=self.fix.abstentions,
            patch=self.fix.patch,
            verification=self.verification,
            review=self.review,
        )


def load_state(db: Database, record: RunRecord) -> RunState:
    """Everything the finished stages of a run saved."""
    release = Release.model_validate_json(artifacts().get(record.release_artifact))
    state = RunState(record.summary.id, record.repo, release)
    for name, stage in db.stages(record.summary.id).items():
        if stage.artifact_sha256 is not None and stage.status in ("finished", "skipped"):
            state.results[name] = STAGE_RESULTS[name].model_validate_json(
                artifacts().get(stage.artifact_sha256)
            )
    return state


def safe_patch(bundle: RunBundle) -> str | None:
    """The patch, unless the gate could not show that it holds no credential."""
    if not bundle.patch or bundle.verification is None:
        return None
    clean = any(check.name == "secrets" and check.status == "passed" for check in bundle.verification.checks)
    return bundle.patch if clean else None


@dataclass(frozen=True)
class Skip:
    """The stage had nothing to do. `result` is kept when there is still something to record."""

    reason: str
    result: BaseModel | None = None


class Pipeline:
    def __init__(
        self,
        db: Database,
        settings: Settings,
        modules: Modules | None = None,
        timeouts: dict[StageName, float] | None = None,
    ) -> None:
        self.db = db
        self.settings = settings
        self._modules = modules
        self._timeouts = STAGE_TIMEOUTS | (timeouts or {})
        self._closing = threading.Event()

    @property
    def modules(self) -> Modules:
        if self._modules is None:
            self._modules = load_modules()
        return self._modules

    def close(self) -> None:
        """Ask the running job to stop at its next check, without ending the run."""
        self._closing.set()

    # --- provider flow ---

    def detect(
        self, detection_id: str, sources: tuple[Path, Path] | None = None, changelog: Path | None = None
    ) -> None:
        """Run one detection. Without `sources` the provider catalog supplies both files."""
        detection = self.db.detection(detection_id)

        def work() -> Release:
            self._check_kill_switch()
            old, new = sources or catalog_sources(
                detection.provider, detection.from_version, detection.to_version, self.settings
            )
            release = self.modules.detect.build_release(
                detection.provider, detection.from_version, detection.to_version, old, new
            )
            return self._read_changelog(release, changelog) if changelog is not None else release

        try:
            release = _with_timeout(work, DETECT_TIMEOUT_S, threading.Event())
            self._check_kill_switch()
            self.db.save_release(release)
        except Exception as error:
            self.db.fail_detection(detection_id, _error_body(error))
        else:
            self.db.finish_detection(detection_id, release.id)

    def _read_changelog(self, release: Release, changelog: Path) -> Release:
        from sma.llm import extract

        found = extract(release, changelog.read_bytes(), self._budget(None, self._check_kill_switch))
        return Release.model_validate(
            release.model_dump()
            | {
                "changes": (*release.changes, *found.changes),
                "crosscheck_notes": (*release.crosscheck_notes, *found.notes),
            }
        )

    def _check_kill_switch(self) -> None:
        if self.db.kill_switch().engaged:
            raise KillSwitchEngaged("The kill switch is on")

    # --- repository flow ---

    def execute(self, run_id: str) -> None:
        """Run or resume. Never raises for a failed run: the reason is in the database."""
        record = self.db.run(run_id)
        if record.summary.finished_at is not None:
            return
        self.db.mark_running(run_id)
        try:
            outcome = self._run_stages(record)
        except _Shutdown:
            return
        except BaseBranchMoved as error:
            if record.restarts >= MAX_RESTARTS:
                self.db.end_run(run_id, "tool_error", error=_error_body(error))
                return
            self.db.restart_run(run_id)
            self.execute(run_id)
        except RunCancelled:
            self.db.end_run(run_id, "cancelled")
        except Exception as error:
            self.db.end_run(run_id, "tool_error", error=_error_body(error))
        else:
            self.db.end_run(run_id, "finished", outcome=outcome)

    def _run_stages(self, record: RunRecord) -> RunOutcome:
        run_id = record.summary.id
        state = load_state(self.db, record)
        steps: dict[StageName, Callable[[RunState, StopCheck], BaseModel | Skip]] = {
            "snapshot": self._snapshot,
            "scan": self._scan,
            "plan": self._plan,
            "fix": self._fix,
            "verify": self._verify,
            "review": self._review,
            "deliver": self._deliver,
        }
        for name, stage in self.db.stages(run_id).items():
            if stage.status == "running" and self.db.count_interruption(run_id, name) > MAX_INTERRUPTIONS:
                text = "The program stopped twice during this stage. Start a new run to try again"
                self.db.finish_stage(run_id, name, "failed", text)
                raise StageInterrupted(text)
            if stage.status not in ("finished", "skipped"):
                self._run_stage(state, name, steps[name])
        bundle = state.bundle()
        if bundle is None:
            raise InvalidStageResult("a stage finished without its result")
        return decide_outcome(bundle)

    def _run_stage(
        self, state: RunState, name: StageName, step: Callable[[RunState, StopCheck], BaseModel | Skip]
    ) -> None:
        run_id = state.run_id
        abandoned = threading.Event()

        def check_stop() -> None:
            if abandoned.is_set():
                raise RunCancelled("This stage ran out of time")
            self._check_stop(run_id)

        check_stop()
        self.db.start_stage(run_id, name)
        try:
            result = _with_timeout(
                lambda: step(state, check_stop), self._timeouts[name], abandoned, self._closing
            )
        except _Shutdown:
            self.db.reset_stage(run_id, name)
            raise
        except RunCancelled as error:
            self.db.finish_stage(run_id, name, "skipped", str(error) or "Cancelled")
            raise
        except Exception as error:
            self.db.finish_stage(run_id, name, "failed", _error_body(error).message)
            raise
        saved = result.result if isinstance(result, Skip) else result
        artifact = None
        if saved is not None:
            state.results[name] = saved
            artifact = artifacts().put(canonical_json(saved))
        with self.db.transaction():
            self._record(state, name)
            if isinstance(result, Skip):
                self.db.finish_stage(run_id, name, "skipped", result.reason, artifact)
            else:
                self.db.finish_stage(run_id, name, "finished", _describe(result), artifact)

    def _check_stop(self, run_id: str) -> None:
        self._check_kill_switch()
        reason = self.db.cancel_reason(run_id)
        if reason == "kill_switch":
            raise KillSwitchEngaged("Stopped by the kill switch")
        if reason is not None:
            raise RunCancelled("Cancelled by the operator")
        if self._closing.is_set():
            raise _Shutdown

    def _record(self, state: RunState, name: StageName) -> None:
        """Copy what the run list shows into the run's row."""
        if name == "scan" and state.scan is not None:
            self.db.update_run(
                state.run_id,
                sites_total=len(state.scan.sites),
                detected_version=state.scan.detected_version,
            )
        elif name == "fix" and state.fix is not None:
            self.db.update_run(state.run_id, sites_fixed=len({edit.site_id for edit in state.fix.edits}))
        elif name == "verify" and state.verification is not None:
            self.db.update_run(state.run_id, label=state.verification.label)

    # --- stages ---

    def _snapshot(self, state: RunState, check_stop: StopCheck) -> Snapshot:
        archive = None
        if state.repo.source == "github":
            archive = self.modules.publish.download_archive(state.repo)
            check_stop()
        return self.modules.safety.take_snapshot(state.repo, archive)

    def _scan(self, state: RunState, check_stop: StopCheck) -> ScanReport:
        report = self.modules.scan.scan(_need(state.snapshot), state.release)
        known = {change.id for change in state.release.changes}
        if any(site.change_id not in known for site in report.sites):
            raise InvalidStageResult("the scan names a change that is not in this release")
        return report

    def _plan(self, state: RunState, check_stop: StopCheck) -> PlanResult:
        approvals = tuple(self.db.approvals(state.release).values())
        scan = _need(state.scan)
        plan = self.modules.fix.plan(
            scan, state.release, approvals, state.repo, self.settings.has_model, _off_limits(scan)
        )
        return PlanResult(plan=plan, approvals=approvals)

    def _fix(self, state: RunState, check_stop: StopCheck) -> FixResult:
        snapshot, scan, planned = _need(state.snapshot), _need(state.scan), _need(state.plan)
        changes = {change.id: change for change in state.release.changes}
        routes = {route.site_id: route.route for route in planned.plan.routes}
        budget = self._budget(state.run_id, check_stop)
        edits: dict[str, list[Edit]] = {}
        gave_up = {item.site_id: item for item in _off_limits(scan)}
        declined: set[str] = set()  # by the codemod, which already looked after linked sites
        for site in scan.sites:
            route = routes.get(site.id)
            if route is None:
                raise InvalidStageResult("the plan has no route for a site")
            if route == "report":
                continue
            check_stop()
            change = changes[site.change_id]
            if route == "codemod":
                result = self.modules.fix.codemod(snapshot, site, change)
            else:
                blocked = self._model_blocked(state.repo, site)
                result = blocked or self.modules.llm.propose(snapshot, site, change, budget)
            if isinstance(result, Abstention):
                gave_up[site.id] = result
                if route == "codemod":
                    declined.add(site.id)
            else:
                edits[site.id] = _checked_edits(result, site, route)

        for item in _conflicts(scan.sites, edits):
            gave_up[item.site_id] = item
        plan = self._replan(state, scan, planned, edits, gave_up, declined)
        kept = _without_repeats(scan.sites, edits)
        abstentions = tuple(
            Abstention(site_id=route.site_id, code=cast(Any, route.reason), detail=route.detail)
            for route in plan.routes
            if route.route == "report"
        )
        if not kept:
            return FixResult(plan=plan, edits=(), abstentions=abstentions, after=None, patch="")
        after = self.modules.safety.apply_edits(snapshot, kept)
        patch = self.modules.safety.make_patch(snapshot, after)
        if not patch:
            raise InvalidStageResult("the edits change nothing")
        return FixResult(plan=plan, edits=kept, abstentions=abstentions, after=after, patch=patch)

    def _replan(
        self,
        state: RunState,
        scan: ScanReport,
        planned: PlanResult,
        edits: dict[str, list[Edit]],
        gave_up: dict[str, Abstention],
        declined: set[str],
    ) -> Plan:
        """Plan again until the plan and the edits agree. Drops from `edits` what may no longer ship."""
        changes = {change.id: change for change in state.release.changes}
        for _ in range(len(scan.sites) + 1):
            for item in _unlinked(scan.sites, changes, edits, gave_up.keys() - declined):
                gave_up[item.site_id] = item
            for site_id in gave_up:
                edits.pop(site_id, None)
            plan = planned.plan
            if gave_up:
                plan = self.modules.fix.plan(
                    scan,
                    state.release,
                    planned.approvals,
                    state.repo,
                    self.settings.has_model,
                    tuple(gave_up.values()),
                )
            fixes = {route.site_id for route in plan.routes if route.route != "report"}
            if fixes - edits.keys():
                raise InvalidStageResult("the new plan wants a fix that was never made")
            dropped = edits.keys() - fixes
            if not dropped:
                return plan
            for route in plan.routes:
                if route.site_id in dropped:
                    gave_up[route.site_id] = Abstention(
                        site_id=route.site_id, code=cast(Any, route.reason), detail=route.detail
                    )
        raise InvalidStageResult("planning did not settle")

    def _model_blocked(self, repo: Repo, site: CallSite) -> Abstention | None:
        """Checked again here, because the operator can withdraw permission while the run is active."""
        if not self.settings.has_model:
            return Abstention(site_id=site.id, code="no_model_key", detail="No API key is configured")
        if not (repo.allow_model and self.db.repo(repo.id).allow_model):
            return Abstention(
                site_id=site.id, code="model_not_allowed", detail="This repository does not allow model use"
            )
        return None

    def _verify(self, state: RunState, check_stop: StopCheck) -> VerificationReport | Skip:
        fix = _need(state.fix)
        if fix.after is None:
            return Skip("There is nothing to verify")
        return self.modules.verify.verify(
            _need(state.snapshot),
            fix.after,
            _need(state.scan),
            fix.plan,
            fix.edits,
            state.release,
            self._runner(state.repo),
        )

    def _runner(self, repo: Repo) -> TestRunner | None:
        if self.settings.test_execution != "fixtures" or repo.source != "fixture":
            return None
        return fixture_runner()

    def _review(self, state: RunState, check_stop: StopCheck) -> ReviewResult | Skip:
        report, fix = state.verification, _need(state.fix)
        if report is None or not report.has_model_edits:
            return Skip("No AI-written edits")

        def not_run(reason: str) -> Skip:
            return Skip(reason, ReviewResult(status="not_run", not_run_reason=reason))

        if report.label == VerificationLabel.REJECTED:
            return not_run("A required check failed, so there is nothing to review")
        if not (self.settings.has_model and self.db.repo(state.repo.id).allow_model):
            return not_run("The model is not available for this repository")
        edited = {edit.site_id for edit in fix.edits}
        sites = [site for site in _need(state.scan).sites if site.id in edited]
        wanted = {site.change_id for site in sites}
        # The report names sites by ID only, so tell the reviewer where each one is.
        places = "".join(f"# {site.id} is {site.path}:{site.line}, {site.change_id}\n" for site in sites)
        result = self.modules.llm.review(
            [change for change in state.release.changes if change.id in wanted],
            places + fix.patch,
            report,
            self._budget(state.run_id, check_stop),
        )
        if result.status == "not_run":
            return Skip(result.not_run_reason or "The review did not run", result)
        return result

    def _deliver(self, state: RunState, check_stop: StopCheck) -> DeliverResult | Skip:
        if state.repo.allow_unverified_draft and not self.db.repo(state.repo.id).allow_unverified_draft:
            state.repo = state.repo.model_copy(update={"allow_unverified_draft": False})
            self.db.narrow_run(state.run_id, state.repo)
        bundle = state.bundle()
        if bundle is None:
            raise InvalidStageResult("a stage finished without its result")
        out_dir = self.settings.data_dir / "runs" / state.run_id
        outcome = decide_outcome(bundle)
        if outcome not in ("pull_request", "draft_pull_request"):
            patch = safe_patch(bundle)
            if outcome == "patch_only" and patch is not None:
                check_stop()
                out_dir.mkdir(parents=True, exist_ok=True)
                (out_dir / "change.patch").write_bytes(patch.encode())
            return Skip("This run does not produce a pull request")
        self._require_approvals(bundle)
        draft = self.modules.publish.compose(bundle)
        if draft.change_key != compute_change_key(bundle.repo, bundle.release) or draft.patch != bundle.patch:
            raise InvalidStageResult("the pull request text is for another change")
        target = self._target(bundle.repo, out_dir)

        def still_wanted() -> None:
            """Before every write, because the operator can change their mind while we are sending."""
            check_stop()
            self._require_approvals(bundle)
            self._require_permissions(bundle, target)

        still_wanted()
        saved = artifacts().put(canonical_json(draft))
        try:
            delivery = self.modules.publish.deliver(draft, target, still_wanted)
        except Exception as error:
            self._save_partly_sent(state.run_id, saved, error)
            raise
        # Saved here and not after the stage: a stage that ran out of time may still finish its delivery.
        self.db.save_delivery(state.run_id, delivery, saved)
        return DeliverResult(draft=draft, delivery=delivery)

    def _save_partly_sent(self, run_id: str, draft_artifact: str, error: Exception) -> None:
        from sma.publish.delivery import PartlySent

        if isinstance(error.__cause__, PartlySent):
            self.db.save_delivery(run_id, error.__cause__.delivery, draft_artifact)

    def _require_permissions(self, bundle: RunBundle, target: DeliveryTarget) -> None:
        current = self.db.repo(bundle.repo.id)
        if target.mode == "github" and not current.allow_publish:
            raise RunCancelled("Publishing was switched off for this repository")
        if current.allow_unverified_draft:
            return
        strict = bundle.repo.model_copy(update={"allow_unverified_draft": False})
        if decide_outcome(bundle.model_copy(update={"repo": strict})) != decide_outcome(bundle):
            raise RunCancelled("Draft pull requests without tests were switched off for this repository")

    def _require_approvals(self, bundle: RunBundle) -> None:
        """R7 again just before delivery: the operator may have rejected a change since the plan."""
        current = self.db.approvals(bundle.release)
        changes = {change.id: change for change in bundle.release.changes}
        edited = {edit.site_id for edit in bundle.edits}
        for change_id in {site.change_id for site in bundle.scan.sites if site.id in edited}:
            approval = current.get(change_id)
            if approval is None or not approval.permits(changes[change_id]):
                raise RunCancelled("The approval of a change in this patch was withdrawn")

    def _target(self, repo: Repo, out_dir: Path) -> DeliveryTarget:
        """GitHub only when all four switches are on now; otherwise files on disk."""
        settings = self.settings
        live = (
            settings.publish == "github"
            and settings.has_github_credentials
            and repo.full_name is not None
            and repo.full_name.lower() in settings.github_allowlist
            and repo.allow_publish
            and self.db.repo(repo.id).allow_publish
        )
        if live:
            return DeliveryTarget(mode="github", repo=repo)
        return DeliveryTarget(mode="dry_run", repo=repo, out_dir=str(out_dir))

    def _budget(self, run_id: str | None, check_stop: StopCheck) -> Any:
        from sma.llm.budget import RunBudget

        usage = self.db.model_usage(run_id) if run_id else None
        return RunBudget(
            self.settings.run_budget_micro_usd,
            spent_micro_usd=usage.cost_micro_usd if usage else 0,
            ledger=_DbLedger(self.db, run_id),
            check_stop=check_stop,
        )

    # --- after delivery ---

    def sync_deliveries(self) -> list[Delivery]:
        """Ask GitHub about open pull requests. The stop check refuses every write, so this only reads."""

        def refuse_writes() -> None:
            raise RunCancelled("Looking up a pull request must not write")

        found = []
        for record in self.db.deliveries():
            if record.delivery.mode != "github" or record.delivery.state != "open":
                continue
            repo = self.db.run(record.run_id).repo
            draft = PullRequestDraft.model_validate_json(artifacts().get(record.draft_artifact))
            target = self._target(repo, self.settings.data_dir / "runs" / record.run_id)
            if target.mode != "github":
                continue
            delivery = self.modules.publish.deliver(draft, target, refuse_writes)
            self.db.save_delivery(record.run_id, delivery, record.draft_artifact)
            found.append(delivery)
        return found


# --- helpers ---


@dataclass(frozen=True)
class _DbLedger:
    db: Database
    run_id: str | None

    def reserve(self, call_id: str, worst_case_micro_usd: int) -> None:
        self.db.reserve_llm_call(call_id, self.run_id, worst_case_micro_usd)

    def settle(self, call_id: str, actual_micro_usd: int) -> None:
        self.db.settle_llm_call(call_id, actual_micro_usd)

    def describe(self, call_id: str, info: Any) -> None:
        self.db.describe_llm_call(
            call_id,
            role=info.role,
            model=info.model,
            request_hash=info.request_hash,
            stop_reason=info.stop_reason,
            input_tokens=info.input_tokens,
            output_tokens=info.output_tokens,
        )


def _need[T](value: T | None) -> T:
    if value is None:
        raise InvalidStageResult("an earlier stage left no result")
    return value


def _off_limits(scan: ScanReport) -> tuple[Abstention, ...]:
    """The gate refuses the whole patch for one edit to a test or a build file, so never plan one."""
    return tuple(
        Abstention(site_id=site.id, code="conditions_not_met", detail=f"Left for a person: {reason}")
        for site in scan.sites
        if (reason := edit_refusal(site.path)) is not None
    )


def _checked_edits(edits: list[Edit], site: CallSite, route: str) -> list[Edit]:
    if not edits:
        raise InvalidStageResult("a fixer returned neither an edit nor a reason")
    if any((edit.site_id, edit.path, edit.author) != (site.id, site.path, route) for edit in edits):
        raise InvalidStageResult("a fixer returned an edit for another site")
    return edits


type _Place = tuple[str, int, int, str]


def _place(edit: Edit) -> _Place:
    return edit.path, edit.start_byte, edit.end_byte, edit.replacement_b64


def _conflicts(sites: tuple[CallSite, ...], edits: dict[str, list[Edit]]) -> list[Abstention]:
    """Overlapping edits of two sites make both give up. Sites may share an identical edit, such as one to
    an import, if each also has an edit of its own."""
    uses = Counter(place for items in edits.values() for place in {_place(edit) for edit in items})
    clashing = {key for key, items in edits.items() if all(uses[_place(edit)] > 1 for edit in items)}
    placed = sorted(
        ((edit, site.id) for site in sites for edit in edits.get(site.id, ())),
        key=lambda item: (item[0].path, item[0].start_byte, item[0].end_byte),
    )
    for index, (first, first_site) in enumerate(placed):
        for second, second_site in placed[index + 1 :]:
            if second.path != first.path or second.start_byte > first.end_byte:
                break
            both_replace = first.start_byte < first.end_byte and second.start_byte < second.end_byte
            only_touching = both_replace and second.start_byte == first.end_byte
            if second_site != first_site and not only_touching and _place(first) != _place(second):
                clashing |= {first_site, second_site}
    detail = "Another change would edit the same text, so neither was made"
    return [Abstention(site_id=key, code="linked_site_abstained", detail=detail) for key in sorted(clashing)]


def _without_repeats(sites: tuple[CallSite, ...], edits: dict[str, list[Edit]]) -> tuple[Edit, ...]:
    """The final edits in site order. A shared edit is kept once, for the first site that needs it."""
    kept: dict[_Place, Edit] = {}
    for site in sites:
        for edit in edits.get(site.id, ()):
            kept.setdefault(_place(edit), edit)
    return tuple(kept.values())


def _unlinked(
    sites: tuple[CallSite, ...],
    changes: dict[str, ChangeSpec],
    edits: dict[str, list[Edit]],
    lost_sites: set[str],
) -> list[Abstention]:
    """A half-renamed file is broken, so one lost site of a rename takes the file's others with it. The
    codemod does this itself for its own abstentions; `lost_sites` are the ones it cannot know about."""
    lost = {
        (site.path, site.change_id)
        for site in sites
        if site.id in lost_sites and isinstance(changes[site.change_id].transform, RenameSymbol)
    }
    return [
        Abstention(
            site_id=site.id,
            code="linked_site_abstained",
            detail="Another use of the same name in this file could not be changed",
        )
        for site in sites
        if site.id in edits and site.id not in lost_sites and (site.path, site.change_id) in lost
    ]


def _describe(result: BaseModel) -> str | None:
    if isinstance(result, Snapshot):
        return f"{len(result.files)} files read, {len(result.skipped)} left out"
    if isinstance(result, ScanReport):
        state = "complete" if result.complete else f"incomplete, {len(result.skipped)} files not scanned"
        return f"{len(result.sites)} affected sites; scan {state}"
    if isinstance(result, PlanResult):
        return result.plan.reason
    if isinstance(result, FixResult):
        fixed = len({edit.site_id for edit in result.edits})
        return f"{fixed} sites fixed, {len(result.abstentions)} left alone"
    if isinstance(result, VerificationReport):
        return f"Label: {result.label.replace('_', ' ')}"
    if isinstance(result, DeliverResult):
        return result.delivery.detail or f"{result.delivery.mode}: {result.delivery.state}"
    return None


def _error_body(error: Exception) -> ErrorBody:
    """`SmaError` texts are safe by contract. Any other text may hold customer code, so only say where."""
    if isinstance(error, RateLimited):
        return ErrorBody(code=error.code, message=f"{error}. Try again in {error.retry_after_s} seconds")
    if isinstance(error, SmaError):
        return ErrorBody(code=error.code, message=str(error).strip()[:2000] or type(error).__name__)
    frames = [
        frame for frame in traceback.extract_tb(error.__traceback__) if "sma" in Path(frame.filename).parts
    ]
    place = f" at {Path(frames[-1].filename).name}:{frames[-1].lineno}" if frames else ""
    problem = ""
    if isinstance(error, ValidationError):
        rules = [item["msg"] for item in error.errors(include_input=False, include_url=False)]
        problem = f": {rules[0]}"[:300] if rules else ""
    return ErrorBody(code="internal_error", message=f"Unexpected {type(error).__name__}{place}{problem}")


def _with_timeout[T](
    work: Callable[[], T],
    seconds: float,
    abandoned: threading.Event,
    closing: threading.Event | None = None,
) -> T:
    """Python cannot kill a thread, so a stuck stage is left behind; its stop check then refuses to go on.

    The same happens to a stage that is still busy a moment after the program was asked to close.
    """
    outcome: list[T] = []
    failure: list[BaseException] = []

    def target() -> None:
        try:
            outcome.append(work())
        except BaseException as error:
            failure.append(error)

    thread = threading.Thread(target=target, name="sma-stage", daemon=True)
    thread.start()
    deadline = time.monotonic() + seconds
    while thread.is_alive() and time.monotonic() < deadline:
        thread.join(min(0.25, seconds))  # short waits keep Ctrl+C working on Windows
        if closing is not None and closing.is_set():
            thread.join(CLOSING_GRACE_S)
            if thread.is_alive():
                abandoned.set()
                raise _Shutdown
    if thread.is_alive():
        abandoned.set()
        raise StageTimeout(f"The stage did not finish within {seconds:.0f} seconds")
    if failure:
        raise failure[0]
    return outcome[0]


class Worker:
    """One background thread, one job at a time, oldest first."""

    def __init__(self, pipeline: Pipeline) -> None:
        self._pipeline = pipeline
        self._wake = threading.Event()
        self._stopping = False
        self._thread = threading.Thread(target=self._loop, name="sma-worker", daemon=True)

    def start(self) -> None:
        self._pipeline.db.fail_interrupted_detections()
        self._thread.start()

    def wake(self) -> None:
        self._wake.set()

    def stop(self, timeout_s: float = 10) -> None:
        self._stopping = True
        self._pipeline.close()
        self._wake.set()
        if self._thread.is_alive():
            self._thread.join(timeout_s)

    def _loop(self) -> None:
        while not self._stopping:
            self._wake.clear()
            try:
                job = self._pipeline.db.next_job()
                if job is not None:
                    self._run(*job)
            except Exception:
                # The database itself failed. Wait, so that a lasting fault does not spin.
                self._wake.wait(5)
                continue
            if job is None and not self._stopping:
                self._wake.wait()

    def _run(self, kind: str, job_id: str) -> None:
        if kind == "run":
            self._pipeline.execute(job_id)
        elif self._pipeline.db.start_detection(job_id):
            self._pipeline.detect(job_id)


# --- seams that are not in interfaces.py ---


def fixture_runner() -> TestRunner:
    from sma.verify.runner import FixtureRunner

    return FixtureRunner()


def find_node() -> str | None:
    from sma.scan import nodeworker

    return nodeworker.find_node()


def catalog_sources(
    provider: str, from_version: str, to_version: str, settings: Settings
) -> tuple[Path, Path]:
    from sma.detect import release_files

    return release_files(provider, from_version, to_version, settings.spec_cache, settings.offline)
