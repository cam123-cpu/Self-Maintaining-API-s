"""Choose a route for every site and one delivery mode (docs/ARCHITECTURE.md section 4.4). Pure."""

import re
from collections.abc import Sequence
from typing import NamedTuple

from packaging.version import InvalidVersion, Version

from sma.contracts import (
    Abstention,
    AbstentionCode,
    Approval,
    CallSite,
    ChangeSpec,
    MoveResponseField,
    Plan,
    Release,
    RenameSymbol,
    Repo,
    RewriteArgs,
    ScanReport,
    SetVersionPin,
    SiteRoute,
)

_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
# Two sites of these transforms that overlap would edit the same bytes.
_EXCLUSIVE = (RenameSymbol, RewriteArgs, MoveResponseField)


class _Report(NamedTuple):
    code: AbstentionCode
    detail: str


def plan(
    scan: ScanReport,
    release: Release,
    approvals: Sequence[Approval],
    repo: Repo,
    has_model: bool,
    abstentions: Sequence[Abstention] = (),
) -> Plan:
    changes = {change.id: change for change in release.changes}
    gave_up = {item.site_id: _Report(item.code, item.detail) for item in abstentions}
    routes: dict[str, SiteRoute] = {}
    for site in scan.sites:
        change = changes[site.change_id]
        reason = gave_up.get(site.id) or _blocked(site, change, approvals)
        routes[site.id] = _report(site.id, reason) if reason else _fixer(site, change, repo, has_model)
    _separate_overlaps(scan.sites, changes, routes)

    pins = {site.id for site in scan.sites if isinstance(changes[site.change_id].transform, SetVersionPin)}
    if not scan.complete:
        blocked = "Some source files could not be scanned, so the version cannot move"
    elif any(route.route == "report" for route in routes.values()):
        blocked = "The version cannot move while another affected site is not fixed"
    else:
        blocked = ""
    if blocked:
        for site_id in pins:
            if routes[site_id].route != "report":
                routes[site_id] = _report(site_id, _Report("pin_blocked", blocked))
    fixes = [site for site in scan.sites if routes[site.id].route != "report"]
    moves = tuple(site.id for site in fixes if site.id in pins)
    mode, reason_text = _delivery(scan, release, [changes[site.change_id] for site in fixes], bool(moves))
    needs_upgrade = f"Merge this together with the move to {release.package} {release.to_version}"
    return Plan(
        snapshot_id=scan.snapshot_id,
        release_id=release.id,
        delivery_mode=mode,
        reason=reason_text,
        routes=tuple(routes[site.id] for site in scan.sites),
        pin_moves=moves,
        required_upgrade=needs_upgrade if mode == "patch_only" else None,
    )


def _report(site_id: str, reason: _Report) -> SiteRoute:
    return SiteRoute(site_id=site_id, route="report", reason=reason.code, detail=reason.detail)


def _blocked(site: CallSite, change: ChangeSpec, approvals: Sequence[Approval]) -> _Report | None:
    """Reasons that hold for every fixer."""
    if change.basis == "prose":
        return _Report("prose_only", "This change comes only from text, so it can never drive an edit")
    if change.kind == "auth.changed":
        return _Report("auth_change", "A change of authentication is left to a person")
    if change.replacement is None:
        if change.kind == "request.field_required":
            return _Report("business_choice", "Someone must choose the value of the new required field")
        return _Report("no_replacement", "The provider names no replacement")
    if change.kind == "behavior.changed" and change.transform is None:
        return _Report("business_choice", "The code still runs, but someone must decide what it should do")
    decisions = [item for item in approvals if item.change_id == change.id]
    current = [item for item in decisions if item.fingerprint == change.fingerprint]
    latest = max(current, key=lambda item: item.decided_at, default=None)
    if latest is None or latest.decision != "approve":
        return _Report("not_approved", "The change is not approved")
    if not latest.permits(change):
        return _Report("replacement_unconfirmed", "The replacement was inferred and nobody confirmed it")
    if site.confidence == "possible":
        return _Report("low_confidence", "Only the text matches; it may be something else")
    if isinstance(change.transform, SetVersionPin) and site.confidence != "exact":
        return _Report("low_confidence", "The version pin could not be fully resolved")
    return None


def _fixer(site: CallSite, change: ChangeSpec, repo: Repo, has_model: bool) -> SiteRoute:
    if site.confidence == "exact" and change.transform is not None:
        return SiteRoute(
            site_id=site.id,
            route="codemod",
            reason="codemod_ready",
            detail="The change is approved and a rule exists for it",
        )
    if not repo.allow_model:
        return _report(
            site.id, _Report("model_not_allowed", "This fix needs a model, which is off for this repository")
        )
    if not has_model:
        return _report(site.id, _Report("no_model_key", "This fix needs a model, and no key is set"))
    return SiteRoute(
        site_id=site.id,
        route="model",
        reason="model_ready",
        detail="The change is approved and has a stated replacement",
    )


def _separate_overlaps(
    sites: Sequence[CallSite], changes: dict[str, ChangeSpec], routes: dict[str, SiteRoute]
) -> None:
    ready = [site for site in sites if routes[site.id].route == "codemod"]
    ready.sort(key=lambda site: (site.path, site.start_byte, -site.end_byte))
    clashing: set[str] = set()
    outer: list[CallSite] = []
    for site in ready:
        outer = [item for item in outer if item.path == site.path and item.end_byte > site.start_byte]
        transform = changes[site.change_id].transform
        for item in outer:
            same = type(changes[item.change_id].transform) is type(transform)
            if same and isinstance(transform, _EXCLUSIVE):
                clashing |= {item.id, site.id}
        outer.append(site)
    for site_id in clashing:
        reason = _Report("conditions_not_met", "Another affected site overlaps this one")
        routes[site_id] = _report(site_id, reason)


def _delivery(
    scan: ScanReport, release: Release, fixes: list[ChangeSpec], pin_moves: bool
) -> tuple[str, str]:
    if not scan.sites and scan.complete:
        return (
            "no_action",
            "No affected code was found in the files we searched. Code we cannot follow can be affected",
        )
    if not fixes:
        if not scan.complete:
            return "report_only", "Nothing can be fixed, and some source files could not be scanned"
        return "report_only", "No affected site can be fixed automatically"
    if all(change.works_on == "both" for change in fixes):
        return "pull_request", "Every edit also works on the current version"
    detected = scan.detected_version
    if detected is None:
        return "patch_only", "The new code fails on the old version, and the version in use is unknown"
    if _is_at_least(detected.value, release.to_version):
        return "pull_request", f"The repository already uses {release.to_version}"
    # Moving an option such as `apiVersion` does not install a new SDK; a header does switch the API.
    if pin_moves and release.surface == "openapi":
        return "pull_request", "Every affected site is fixed, so the version pin moves too"
    return "patch_only", f"The new code fails on version {detected.value}, which is in use"


def _is_at_least(current: str, target: str) -> bool:
    if current == target:
        return True
    if _DATE.fullmatch(current) and _DATE.fullmatch(target):
        return current >= target
    try:
        return Version(current) >= Version(target)
    except InvalidVersion:
        return False
