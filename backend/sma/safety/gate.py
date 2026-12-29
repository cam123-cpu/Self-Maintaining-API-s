"""The five gate checks that run before anything else may trust, test or publish a patch.

The gate does not trust the fixers: it works out the result again from the edits. It fails closed, so a check
that cannot run is `inconclusive`, which rejects the patch.
"""

from collections.abc import Callable, Mapping, Sequence

from sma.contracts import CallSite, ChangeSpec, Check, CheckName, Edit, Release, ScanReport, Snapshot
from sma.errors import SmaError
from sma.interfaces import artifacts
from sma.safety.apply import apply_edits, changed_files, make_patch
from sma.safety.content import new_findings
from sma.safety.narrow import place_of, widening
from sma.safety.paths import edit_refusal
from sma.safety.redact import find_secrets

MAX_CHANGED_FILES = 100
MAX_REPLACEMENT_BYTES = 10_000

# A problem to report, or None and the evidence that the check passed.
Verdict = tuple[str | None, str]


def check_patch(
    before: Snapshot, after: Snapshot, scan: ScanReport, edits: Sequence[Edit], release: Release
) -> list[Check]:
    return [
        _run("edits_apply", lambda: _edits_apply(before, after, scan, edits)),
        _run("allowed_paths", lambda: _allowed_paths(before, after, scan, edits)),
        _run("edit_windows", lambda: _edit_windows(scan, edits)),
        _run("forbidden_content", lambda: _forbidden_content(before, after, scan, edits, release)),
        _run("secrets", lambda: _secrets(before, after)),
    ]


def _run(name: CheckName, check: Callable[[], Verdict]) -> Check:
    try:
        problem, evidence = check()
    except SmaError as error:
        return Check(name=name, status="inconclusive", detail=f"The check could not run ({error.code})")
    except Exception as error:  # the gate must never let a patch through because it crashed
        return Check(
            name=name, status="inconclusive", detail=f"The check could not run ({type(error).__name__})"
        )
    if problem is not None:
        return Check(name=name, status="failed", detail=problem[:2000])
    return Check(name=name, status="passed", detail=evidence)


def _edits_apply(before: Snapshot, after: Snapshot, scan: ScanReport, edits: Sequence[Edit]) -> Verdict:
    if scan.snapshot_id != before.id:
        return "The scan is for another snapshot", ""
    if not edits:
        return "There are no edits", ""
    try:
        expected = apply_edits(before, edits)
    except SmaError as error:
        return f"The edits do not apply: {error}", ""
    if expected.files != after.files or expected.id != after.id:
        return "The patched files are not what the edits produce", ""
    if after.id == before.id:
        return "The edits change nothing", ""
    return None, f"All file hashes match and none of the {len(edits)} edits overlap"


def _allowed_paths(before: Snapshot, after: Snapshot, scan: ScanReport, edits: Sequence[Edit]) -> Verdict:
    known = {file.path for file in before.files}
    scanned = {site.path for site in scan.sites}
    paths = sorted({old.path for old, _ in changed_files(before, after)} | {edit.path for edit in edits})
    if len(paths) > MAX_CHANGED_FILES:
        return f"{len(paths)} files change; the limit is {MAX_CHANGED_FILES}", ""
    for path in paths:
        if path not in known or path not in scanned:
            return f"{path}: the scan reported no site in this file", ""
        refusal = edit_refusal(path)
        if refusal is not None:
            return f"{path}: {refusal}", ""
    files = "file" if len(paths) == 1 else "files"
    return None, f"{len(paths)} {files} changed; the scan reported a site in each"


def _edit_windows(scan: ScanReport, edits: Sequence[Edit]) -> Verdict:
    sites = {site.id: site for site in scan.sites}
    for edit in edits:
        site = sites.get(edit.site_id)
        where = f"{edit.path}, bytes {edit.start_byte} to {edit.end_byte}"
        if site is None or site.path != edit.path:
            return f"{where}: the edit belongs to no reported site in this file", ""
        spans = (site.window, *site.import_spans)
        if not any(span.start_byte <= edit.start_byte and edit.end_byte <= span.end_byte for span in spans):
            return f"{where}: the edit is outside its site's function and imports", ""
        if len(edit.replacement) > MAX_REPLACEMENT_BYTES:
            return f"{where}: the new text is longer than {MAX_REPLACEMENT_BYTES} bytes", ""
    return None, "Every edit is inside its site's function, statement or imports"


def _forbidden_content(
    before: Snapshot, after: Snapshot, scan: ScanReport, edits: Sequence[Edit], release: Release
) -> Verdict:
    changes = {change.id: change for change in release.changes}
    sites = {site.id: site for site in scan.sites}
    findings = [
        f"{edit.path}: an edit says that a rule wrote it, but no rule exists for that place"
        for edit in edits
        if edit.author == "codemod" and not _has_rule(sites.get(edit.site_id), changes)
    ]
    for old, new in changed_files(before, after):
        used: dict[str, ChangeSpec] = {}
        for edit in edits:
            site = sites.get(edit.site_id)
            if edit.path == old.path and site is not None and site.change_id in changes:
                used[site.change_id] = changes[site.change_id]
        old_text, new_text = (artifacts().get(file.sha256).decode("utf-8") for file in (old, new))
        found = new_findings(old_text, new_text, old.path, release, list(used.values()), by_rule=True)
        findings += [f"{old.path} adds {item}" for item in found]
        wider = _wider(before, [edit for edit in edits if edit.path == old.path], new_text, sites, changes)
        findings += [f"{old.path}: the AI-written edit {wider}"] if wider is not None else []
    if findings:
        return "; ".join(findings), ""
    return None, "No new process, network, file or eval call, import, URL, encoded or hidden text"


def _has_rule(site: CallSite | None, changes: Mapping[str, ChangeSpec]) -> bool:
    change = changes.get(site.change_id) if site is not None else None
    return site is not None and site.confidence == "exact" and change is not None and bool(change.transform)


def _wider(
    before: Snapshot,
    edits: Sequence[Edit],
    after: str,
    sites: Mapping[str, CallSite],
    changes: Mapping[str, ChangeSpec],
) -> str | None:
    """What the model's edits of one file do beyond their changes. The edits of our own rules are made
    first, so that only the model's part is left to judge."""
    by_rule = [edit for edit in edits if edit.author == "codemod"]
    by_model = {edit.site_id for edit in edits if edit.author != "codemod"}
    if not by_model:
        return None
    path = edits[0].path
    base = next(file for file in apply_edits(before, by_rule).files if file.path == path)
    text = artifacts().get(base.sha256)
    moved = [(edit.end_byte, len(edit.replacement) - (edit.end_byte - edit.start_byte)) for edit in by_rule]
    known = [sites[site_id] for site_id in sorted(by_model) if site_id in sites]
    places = [place_of(site, changes[site.change_id], text, moved) for site in known]
    return widening(text.decode("utf-8"), after, path, places)


def _secrets(before: Snapshot, after: Snapshot) -> Verdict:
    rules = find_secrets(make_patch(before, after))
    if rules:
        return f"The patch holds text that looks like a credential ({', '.join(rules)})", ""
    return None, "No credential pattern in the patch"
