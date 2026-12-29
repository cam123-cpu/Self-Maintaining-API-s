"""Find affected call sites, and compare edited sites with the new API or SDK (interfaces.ScanModule)."""

from collections.abc import Sequence

from sma.contracts import CallSite, Release, ScanReport, SiteContract, SkippedFile, Snapshot
from sma.errors import ArtifactMissing, ScanError
from sma.interfaces import artifacts

from .files import (
    PY_SUFFIXES,
    Selection,
    host_is_mentioned,
    select,
    suffixes_for,
    unread_kinds,
    unread_sources,
)
from .nodeworker import TS_SUFFIXES
from .openapi import Spec, Verdict, load_spec
from .operations import OperationMatcher
from .project import Project
from .pycontract import PythonContract
from .pysites import PythonScanner
from .typescript import check_typescript, scan_typescript
from .values import Tracker
from .versions import detect_version

__all__ = ["check_contract", "scan"]


def scan(snapshot: Snapshot, release: Release) -> ScanReport:
    python, script = _select(snapshot, release)
    mentioned = release.surface != "openapi" or host_is_mentioned({**python.files, **script.files}, release)
    matcher = OperationMatcher(release.base_urls, _read_spec(release, release.from_sha), mentioned)

    project = Project(python.files)
    found = PythonScanner(Tracker(project, _packages(release)), release, matcher).run()
    scripts = scan_typescript(snapshot, release, script, matcher)

    skipped: dict[str, SkippedFile] = {}
    for item in (
        *unread_sources(snapshot, release),
        *unread_kinds(snapshot, release),
        *python.skipped,
        *script.skipped,
        *project.skipped,
        *scripts.skipped,
    ):
        skipped.setdefault(item.path, item)
    sites = sorted(
        [*found.sites.values(), *scripts.sites], key=lambda site: (site.path, site.start_byte, site.change_id)
    )
    return ScanReport(
        snapshot_id=snapshot.id,
        release_id=release.id,
        detected_version=detect_version(snapshot, release, [*found.pins, *scripts.pins]),
        sites=tuple(sites),
        skipped=tuple(skipped[path] for path in sorted(skipped)),
        complete=not skipped,
    )


def check_contract(snapshot: Snapshot, sites: Sequence[CallSite], release: Release) -> list[SiteContract]:
    changes = {change.id: change for change in release.changes}
    if any(site.change_id not in changes for site in sites):
        raise ScanError("A site points to a change outside this release")
    spec = _read_spec(release, release.to_sha)
    python, script = _select(snapshot, release)
    verdicts: dict[str, Verdict] = {}
    of_python = [site for site in sites if site.language == "python"]
    of_script = [site for site in sites if site.language != "python"]
    if of_python:
        _add_missing(snapshot, python, of_python)
        artifact = artifacts().get(release.to_sha) if release.surface == "python_sdk" else b""
        checker = PythonContract(Tracker(Project(python.files), _packages(release)), release, artifact, spec)
        verdicts |= {site.id: checker.check(site, changes[site.change_id]) for site in of_python}
    if of_script:
        _add_missing(snapshot, script, of_script)
        verdicts |= check_typescript(snapshot, release, script, of_script, spec)
    return [
        SiteContract(site_id=site.id, status=verdicts[site.id][0], detail=verdicts[site.id][1])
        for site in sites
    ]


def _select(snapshot: Snapshot, release: Release) -> tuple[Selection, Selection]:
    wanted = suffixes_for(release)
    python = select(snapshot, release, PY_SUFFIXES) if PY_SUFFIXES[0] in wanted else Selection()
    script = select(snapshot, release, TS_SUFFIXES) if TS_SUFFIXES[0] in wanted else Selection()
    return python, script


def _packages(release: Release) -> set[str]:
    symbols = [change.location.symbol for change in release.changes if change.location.symbol is not None]
    return {access.replace(":", ".").split(".")[0] for symbol in symbols for access in symbol.access}


def _add_missing(snapshot: Snapshot, selection: Selection, sites: Sequence[CallSite]) -> None:
    """An edit can remove the text that made us read a file, so files with a site are always read."""
    hashes = {file.path: file.sha256 for file in snapshot.files}
    for path in {site.path for site in sites} - selection.files.keys():
        if path not in hashes:
            raise ScanError(f"A site is in a file that is not in the snapshot: {path}")
        selection.files[path] = artifacts().get(hashes[path])


def _read_spec(release: Release, sha256: str) -> Spec | None:
    if release.surface != "openapi":
        return None
    try:
        return load_spec(artifacts().get(sha256))
    except ArtifactMissing:
        if sha256 == release.to_sha:
            raise
        return None
