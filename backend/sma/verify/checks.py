"""The static checks that need the scanner: does the new code parse, fit the new API and stay fixed?"""

from collections.abc import Mapping, Sequence
from types import MappingProxyType

from sma import scan as scanner
from sma.contracts import (
    CallSite,
    Check,
    CheckStatus,
    Edit,
    Plan,
    Release,
    ScanReport,
    SiteContract,
    SkippedFile,
    Snapshot,
)
from sma.errors import WorkerError
from sma.safety.python_syntax import still_loads
from sma.scan.nodeworker import call_worker, file_entries
from sma.verify.shift import shift_site

_PYTHON = (".py", ".pyw", ".pyi")


def shifted_sites(
    sites: Sequence[CallSite], edits: Sequence[Edit], contents: Mapping[str, bytes]
) -> dict[str, CallSite]:
    """Every site in an edited file, moved to where it is now. A site that was deleted is left out."""
    moved: dict[str, CallSite] = {}
    for site in sites:
        if site.path in contents:
            same_file = [edit for edit in edits if edit.path == site.path]
            shifted = shift_site(site, same_file, contents[site.path])
            if shifted is not None:
                moved[site.id] = shifted
    return moved


def _is_python(path: str) -> bool:
    return path.lower().endswith(_PYTHON)


def with_syntax_errors(rescan: ScanReport, contents: Mapping[str, bytes], release: Release) -> ScanReport:
    """Let the worker read every edited script. The rescan leaves out a file that no longer names the API, and
    says nothing about it, so its silence does not mean that the file parses."""
    known = {item.path for item in rescan.skipped}
    scripts = {path: data for path, data in contents.items() if not _is_python(path) and path not in known}
    if not scripts or _worker_crashed(rescan):
        return rescan
    body = {
        "files": file_entries(scripts),
        "tsconfig_path": None,
        "sdk": None,
        "base_urls": list(release.base_urls),
        "changes": [],
    }
    try:
        found = [SkippedFile.model_validate(item) for item in call_worker("scan", body)["skipped"]]
    except (WorkerError, KeyError, TypeError, ValueError):
        detail = "The TypeScript worker could not read the edited files again"
        found = [SkippedFile(path="(TypeScript worker)", code="worker_crash", detail=detail)]
    if not found:
        return rescan
    return rescan.model_copy(update={"skipped": (*rescan.skipped, *found), "complete": False})


def python_error(contents: Mapping[str, bytes], originals: Mapping[str, bytes]) -> Check | None:
    for path, data in sorted(contents.items()):
        if _is_python(path) and not still_loads(originals.get(path), data):
            return _check("parses", "failed", f"{path} is not valid Python: it could not be loaded")
    return None


def parses(
    contents: Mapping[str, bytes], rescan: ScanReport, originals: Mapping[str, bytes] = MappingProxyType({})
) -> Check:
    """Python is parsed here. The TypeScript worker reports files it cannot parse, so `rescan` must come from
    `with_syntax_errors`."""
    unread = {item.path: item.code for item in rescan.skipped}
    crashed = _worker_crashed(rescan)
    broken = python_error(contents, originals)
    if broken is not None:
        return broken
    for path in sorted(contents):
        is_python = _is_python(path)
        if crashed and not is_python:
            detail = f"{path} may not have been read again: the TypeScript worker crashed"
            return _check("parses", "inconclusive", detail)
        if path in unread:
            status: CheckStatus = "failed" if unread[path] in ("parse_error", "not_utf8") else "inconclusive"
            return _check("parses", status, f"{path} could not be read again ({unread[path]})")
    python = sum(_is_python(path) for path in contents)
    detail = f"{len(contents)} of {len(contents)} edited files parse"
    if python < len(contents):
        detail += "; the TypeScript worker found no syntax error in the TypeScript and JavaScript files"
    return _check("parses", "passed", detail)


def _worker_crashed(rescan: ScanReport) -> bool:
    """After a crash some script files were not read again and no result about them is certain."""
    return any(item.code == "worker_crash" for item in rescan.skipped)


def _not_rescanned(rescan: ScanReport, paths: set[str]) -> bool:
    if any(item.path in paths for item in rescan.skipped):
        return True
    return _worker_crashed(rescan) and any(not _is_python(path) for path in paths)


def idempotent(
    rescan: ScanReport, release: Release, plan: Plan, moved: Mapping[str, CallSite], paths: set[str]
) -> Check:
    fixable = {change.id for change in release.changes if change.transform is not None}
    reported = {route.site_id for route in plan.routes if route.route == "report"}
    left_alone = {_place(site) for site_id, site in moved.items() if site_id in reported}
    again = [
        site
        for site in rescan.sites
        if site.path in paths
        and site.confidence == "exact"
        and site.change_id in fixable
        and _place(site) not in left_alone
    ]
    if again:
        return _check("idempotent", "failed", f"A second run would edit {_where(again)}")
    if _not_rescanned(rescan, paths):
        return _check("idempotent", "inconclusive", "An edited file could not be scanned again")
    return _check("idempotent", "passed", "A rescan offers no further automatic edit")


def _place(site: CallSite) -> tuple[str, str, int, int]:
    return site.change_id, site.path, site.start_byte, site.end_byte


def old_usage_gone(rescan: ScanReport, edited: Sequence[CallSite], moved: Mapping[str, CallSite]) -> Check:
    paths = {site.path for site in edited}
    left = [
        found
        for site in edited
        if (now := moved.get(site.id)) is not None
        for found in rescan.sites
        if (found.change_id, found.path) == (now.change_id, now.path)
        and found.start_byte < now.end_byte
        and found.end_byte > now.start_byte
    ]
    if left:
        return _check("old_usage_gone", "failed", f"The old usage is still at {_where(left)}")
    if _not_rescanned(rescan, paths):
        return _check("old_usage_gone", "inconclusive", "An edited file could not be scanned again")
    return _check("old_usage_gone", "passed", "A rescan finds no old usage at the edited sites")


def site_contracts(
    after: Snapshot, edited: Sequence[CallSite], moved: Mapping[str, CallSite], release: Release
) -> list[SiteContract]:
    """One result per edited site. A missing answer is never read as a pass."""
    present = [moved[site.id] for site in edited if site.id in moved]
    answers = (
        {item.site_id: item for item in scanner.check_contract(after, present, release)} if present else {}
    )
    silent = "The site was removed, or the contract check gave no answer"
    return [
        answers.get(site.id) or SiteContract(site_id=site.id, status="inconclusive", detail=silent)
        for site in edited
    ]


def new_contract(results: Sequence[SiteContract], edited: Sequence[CallSite]) -> Check:
    sites = {site.id: site for site in edited}
    for status in ("failed", "inconclusive"):
        bad = [item for item in results if item.status == status]
        if bad:
            first = sites[bad[0].site_id]
            detail = f"{len(bad)} of {len(results)} sites, first {first.path}:{first.line}: {bad[0].detail}"
            return _check("new_contract", status, detail)
    return _check("new_contract", "passed", f"All {len(results)} edited sites match the new API description")


def types_delta(languages: Sequence[str]) -> Check:
    if "typescript" in languages:
        reason = "TypeScript compiler errors are not compared yet"
    else:
        reason = "Type checking of Python and plain JavaScript is not part of version 1"
    return _check("types_delta", "not_run", reason)


def sites_resolved(scan: ScanReport, plan: Plan, edited: Sequence[CallSite]) -> Check:
    left = [site for site in scan.sites if site.id not in {item.id for item in edited}]
    left += [
        site for site in edited if any(r.site_id == site.id and r.route == "report" for r in plan.routes)
    ]
    if left:
        return _check("sites_resolved", "failed", f"{len(left)} affected sites are not fixed: {_where(left)}")
    if not scan.complete:
        return _check("sites_resolved", "inconclusive", "Some source files could not be scanned")
    return _check("sites_resolved", "passed", "No affected site was left unfixed")


def _where(sites: Sequence[CallSite]) -> str:
    places = [f"{site.path}:{site.line}" for site in sites]
    return ", ".join(places[:10])[:2000] + (f" and {len(places) - 10} more" if len(places) > 10 else "")


def _check(name: str, status: str, detail: str) -> Check:
    return Check.model_validate({"name": name, "status": status, "detail": detail[:4000]})
