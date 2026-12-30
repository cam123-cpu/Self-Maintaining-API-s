"""Turn stored rows and artifacts into the response contracts. Reads only."""

from sma.contracts import (
    Abstention,
    Approval,
    CallSite,
    ChangeSpec,
    ChangeView,
    Edit,
    EffectCount,
    MoveResponseField,
    PullRequestDraft,
    PullRequestView,
    Release,
    ReleaseDetail,
    ReleaseSummary,
    RenameRequestField,
    RenameSymbol,
    RepoView,
    RunBundle,
    RunDetail,
    SetVersionPin,
    SiteView,
    SkippedFile,
    decide_outcome,
)
from sma.db import Database, RunRecord
from sma.errors import ArtifactMissing, ReleaseOutdated
from sma.interfaces import artifacts
from sma.pipeline import DeliverResult, RunState, load_state, safe_patch

SNIPPET_LIMIT = 20_000
CUT = "\n[cut: too long to show]"

_TITLES = {
    "operation.removed": "Operation removed",
    "operation.moved": "Operation moved",
    "request.field_removed": "Request field removed",
    "request.field_renamed": "Request field renamed",
    "request.field_required": "Request field now required",
    "request.type_changed": "Request type changed",
    "request.constraint_tightened": "Request rule tightened",
    "request.default_changed": "Request default changed",
    "response.field_removed": "Response field removed",
    "response.field_renamed_or_moved": "Response field moved",
    "response.type_changed": "Response type changed",
    "response.enum_added": "New response value",
    "response.status_or_media_changed": "Response status or format changed",
    "auth.changed": "Authentication changed",
    "server.changed": "Server or API version changed",
    "sdk.symbol_removed_or_renamed": "SDK name removed or renamed",
    "sdk.signature_changed": "SDK arguments changed",
    "sdk.type_changed": "SDK type changed",
    "lifecycle.deprecated": "Deprecated",
    "behavior.changed": "Behaviour changed",
    "unknown": "Change of an unknown kind",
}


def change_title(change: ChangeSpec) -> str:
    where = change.location
    parts = []
    if where.symbol is not None:
        parts.append(where.symbol.name)
    if where.pointer:
        parts.append(where.pointer.strip("/").replace("/", ".") or "body")
    if where.method is not None:
        parts.append(f"{where.method} {where.path}")
    place = " in ".join(parts)
    title = f"{_TITLES[change.kind]}: {place}" if place else _TITLES[change.kind]
    new = _new_name(change)
    title = f"{title}, now {new}" if new else title
    return title if len(title) <= 300 else title[:297] + "..."


def _new_name(change: ChangeSpec) -> str | None:
    match change.transform:
        case RenameSymbol(new_name=name) | RenameRequestField(new_name=name) | SetVersionPin(to_value=name):
            return name
        case MoveResponseField(to_path=path):
            return ".".join(path)
        case _:
            return None


def change_view(change: ChangeSpec, approval: Approval | None) -> ChangeView:
    usable = change.replacement is not None and change.basis != "prose" and change.kind != "auth.changed"
    return ChangeView(
        change=change,
        title=change_title(change),
        fixability="codemod" if change.transform is not None else "model" if usable else "report",
        approval=approval,
    )


def release_summary(db: Database, release: Release, created_at: object) -> ReleaseSummary:
    effects = [change.contract_effect for change in release.changes]
    decided = db.approvals(release)
    waiting = [item for item in release.changes if item.replacement is not None and item.basis != "prose"]
    return ReleaseSummary.model_validate(
        {
            "id": release.id,
            "provider": release.provider,
            "package": release.package,
            "surface": release.surface,
            "from_version": release.from_version,
            "to_version": release.to_version,
            "effective_at": release.effective_at,
            "created_at": created_at,
            "changes_total": len(effects),
            "by_effect": [EffectCount(effect=e, count=effects.count(e)) for e in dict.fromkeys(effects)],
            "fixable": sum(change.transform is not None for change in release.changes),
            "awaiting_decision": sum(change.id not in decided for change in waiting),
        }
    )


def release_detail(db: Database, release_id: str) -> ReleaseDetail:
    release, created_at = db.release(release_id)
    decided = db.approvals(release)
    return ReleaseDetail(
        summary=release_summary(db, release, created_at),
        from_identity=release.from_identity,
        to_identity=release.to_identity,
        crosscheck_notes=release.crosscheck_notes,
        changes=tuple(change_view(change, decided.get(change.id)) for change in release.changes),
    )


def repo_view(db: Database, repo_id: str) -> RepoView:
    runs = db.runs_of_repo(repo_id)
    version = next((run.detected_version for run in runs if run.detected_version is not None), None)
    return RepoView(
        repo=db.repo(repo_id),
        detected_version=version,
        last_run_id=runs[0].summary.id if runs else None,
    )


def _not_searched(state: RunState) -> tuple[SkippedFile, ...]:
    """What the scan could not read, and what the snapshot left out on purpose."""
    found = {item.path: item for item in state.scan.skipped} if state.scan is not None else {}
    for item in state.snapshot.skipped if state.snapshot is not None else ():
        if item.code != "vcs_dir":
            found.setdefault(item.path, item)
    return tuple(found[path] for path in sorted(found))


def _delivered(db: Database, state: RunState) -> DeliverResult | None:
    """A run that was stopped while it was sending has no result of that stage, but may have sent one."""
    if state.delivered is not None:
        return state.delivered
    record = db.delivery_of_run(state.run_id)
    if record is None:
        return None
    draft = PullRequestDraft.model_validate_json(artifacts().get(record.draft_artifact))
    return DeliverResult(draft=draft, delivery=record.delivery)


def _saved_state(db: Database, record: RunRecord) -> RunState:
    try:
        return load_state(db, record)
    except ReleaseOutdated:
        raise ReleaseOutdated(
            "This run used a release that was saved before we checked which package and version its files "
            "are, so it can only be listed. Nothing was deleted: if it wrote a patch, that is still in "
            f"runs/{record.summary.id} in the data folder. "
            "Compare the two versions again and start a new run to see a current result"
        ) from None


def run_detail(db: Database, run_id: str) -> RunDetail:
    # Rows are read twice: a stage may finish between the two reads, so take the stages first.
    stages = db.stages(run_id)
    record = db.run(run_id)
    state = _saved_state(db, record)
    plan = state.fix.plan if state.fix is not None else state.plan.plan if state.plan is not None else None
    bundle = state.bundle()
    label = state.verification.label if state.verification is not None else None
    delivered = _delivered(db, state)
    return RunDetail(
        run=record.summary.model_copy(update={"label": label}),
        stages=tuple(stages.values()),
        detected_version=state.scan.detected_version if state.scan is not None else None,
        scan_complete=state.scan.complete if state.scan is not None else None,
        skipped=_not_searched(state),
        delivery_mode=plan.delivery_mode if plan is not None else None,
        delivery_reason=plan.reason if plan is not None else None,
        required_upgrade=plan.required_upgrade if plan is not None else None,
        sites=_site_views(state),
        patch=safe_patch(bundle) if bundle is not None else None,
        verification=state.verification,
        review=state.review,
        delivery=delivered.delivery if delivered is not None else None,
        model_usage=db.model_usage(run_id),
        error=record.error,
    )


def _site_views(state: RunState) -> tuple[SiteView, ...]:
    if state.fix is None or state.scan is None or state.snapshot is None:
        return ()
    titles = {change.id: change_title(change) for change in state.release.changes}
    hashes = {file.path: file.sha256 for file in state.snapshot.files}
    abstentions = {item.site_id: item for item in state.fix.abstentions}
    views = []
    for site in state.scan.sites:
        raw = _content(hashes.get(site.path))
        in_file = [edit for edit in state.fix.edits if edit.path == site.path]
        views.append(_site_view(site, titles[site.change_id], raw, in_file, abstentions.get(site.id)))
    return tuple(views)


def _content(sha256: str | None) -> bytes | None:
    try:
        return artifacts().get(sha256) if sha256 is not None else None
    except ArtifactMissing:
        return None


def _site_view(
    site: CallSite, title: str, raw: bytes | None, edits: list[Edit], abstention: Abstention | None
) -> SiteView:
    own = [edit for edit in edits if edit.site_id == site.id]
    if raw is None:
        before, after = "[the file is no longer stored]", "[the file is no longer stored]"
    else:
        # Edits to imports are far away and are shown in the diff.
        near = [edit for edit in own if site.window.start_byte <= edit.start_byte <= site.window.end_byte]
        start = min([site.start_byte, *(edit.start_byte for edit in near)])
        end = max([site.end_byte, *(edit.end_byte for edit in near)])
        start = raw.rfind(b"\n", 0, start) + 1
        newline = raw.find(b"\n", end)
        end = len(raw) if newline == -1 else newline
        before = _text(raw[start:end])
        after = _text(_apply(raw, edits, start, end))
    group = "fixed"
    if abstention is not None:
        needs_model = abstention.code in ("model_not_allowed", "no_model_key")
        group = "needs_model" if needs_model else "left_alone"
    return SiteView.model_validate(
        {
            "site": site,
            "change_title": title,
            "group": group,
            "author": own[0].author if own else None,
            "abstention": abstention,
            "code_before": before,
            "code_after": after if own else None,
        }
    )


def _apply(raw: bytes, edits: list[Edit], start: int, end: int) -> bytes:
    result = raw[start:end]
    for edit in sorted(edits, key=lambda item: item.start_byte, reverse=True):
        if start <= edit.start_byte and edit.end_byte <= end:
            result = result[: edit.start_byte - start] + edit.replacement + result[edit.end_byte - start :]
    return result


def _text(data: bytes) -> str:
    text = data.decode("utf-8", "replace").replace("\r\n", "\n")
    return text if len(text) <= SNIPPET_LIMIT else text[: SNIPPET_LIMIT - len(CUT)] + CUT


def pull_request_view(db: Database, record: RunRecord) -> PullRequestView:
    state = _saved_state(db, record)
    bundle = state.bundle()
    delivered = _delivered(db, state)
    base = record.repo.base_branch
    if delivered is not None:
        draft = delivered.draft
        return PullRequestView(
            run_id=record.summary.id,
            kind="draft_pull_request" if draft.is_draft else "pull_request",
            dry_run=delivered.delivery.mode == "dry_run",
            title=draft.title,
            branch=draft.branch,
            base_branch=draft.base_branch,
            body=draft.body,
            patch=draft.patch,
            delivery=delivered.delivery,
        )
    body = None
    if bundle is not None and bundle.abstentions:
        body = "\n".join(f"- {item.detail}" for item in bundle.abstentions)
    return PullRequestView(
        run_id=record.summary.id,
        kind="none",
        dry_run=True,
        reason=_no_pull_request_reason(record, bundle),
        base_branch=base,
        body=body,
        patch=safe_patch(bundle) if bundle is not None else None,
    )


def _no_pull_request_reason(record: RunRecord, bundle: RunBundle | None) -> str:
    if record.summary.status != "finished" or bundle is None:
        return {
            "queued": "The run has not started",
            "running": "The run has not finished",
            "cancelled": "The run was cancelled",
        }.get(record.summary.status, "The run failed before it could produce a pull request")
    outcome, report = decide_outcome(bundle), bundle.verification
    if outcome == "rejected" and report is not None:
        failed = [check for check in report.checks if check.status == "failed"]
        failed = failed or [check for check in report.checks if check.status != "passed"]
        return f"A required check did not pass: {failed[0].name}. {failed[0].detail}"[:8000]
    if bundle.review is not None and bundle.review.status == "objections":
        return f"The review raised an objection: {bundle.review.objections[0].detail}"[:8000]
    if outcome == "patch_only" and bundle.plan.required_upgrade is None:
        return (
            "The patch was not tested, and this repository does not allow draft pull requests without tests"
        )
    return bundle.plan.required_upgrade or bundle.plan.reason
