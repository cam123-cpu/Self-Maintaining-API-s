"""Write the pull request from the evidence. A fixed template: no text here comes from a model.

Everything from outside goes through `safety.escape`. The ledger is printed whole, so a check that did not
run is always named.
"""

import re
from urllib.parse import urlsplit

from sma.contracts import (
    CHECK_NAMES,
    CallSite,
    ChangeSpec,
    Check,
    CheckName,
    FileChange,
    MoveResponseField,
    PullRequestDraft,
    RenameRequestField,
    RenameSymbol,
    RewriteArgs,
    RunBundle,
    SetVersionPin,
    VerificationReport,
    branch_for,
    compute_change_key,
    decide_outcome,
    marker_for,
)
from sma.errors import ComposeError, SecretFound
from sma.safety.escape import code, link, parent_domain, prose
from sma.safety.redact import find_secrets

MAX_BODY = 50_000
MAX_ROWS = 100

_CHECK_TITLES: dict[CheckName, str] = {
    "edits_apply": "Edits apply cleanly",
    "allowed_paths": "Only allowed files change",
    "edit_windows": "Edits stay at the affected places",
    "forbidden_content": "No dangerous new code",
    "secrets": "No credentials in the patch",
    "parses": "Edited files parse",
    "idempotent": "A second run changes nothing",
    "old_usage_gone": "Old usage is gone",
    "new_contract": "New calls fit the new API",
    "types_delta": "No new type errors",
    "tests_baseline": "Tests before the change",
    "tests_after": "Tests after the change",
    "changed_lines_executed": "Tests run the changed lines",
    "sites_resolved": "Every affected place is fixed",
}


def compose(bundle: RunBundle) -> PullRequestDraft:
    outcome = decide_outcome(bundle)
    if outcome not in ("pull_request", "draft_pull_request"):
        raise ComposeError(f"the outcome is {outcome}, which is not a pull request")
    report, after = bundle.verification, bundle.after
    if report is None or after is None:
        raise ComposeError("the bundle has no verified patch")
    key = compute_change_key(bundle.repo, bundle.release)
    title = f"Update {_title_word(bundle.release.package)} usage for {_title_word(bundle.release.to_version)}"
    body = "\n\n".join(
        [
            _summary(bundle),
            _changes(bundle),
            _ledger(bundle, report),
            _left_alone(bundle),
            _merge_and_undo(bundle),
            "---\nOpened by an automated tool. It will never merge this pull request. "
            "Close it and it will not come back.",
            marker_for(key),
        ]
    )
    if len(body) > MAX_BODY:
        raise ComposeError("the pull request text is too long")
    rules = find_secrets("\n".join((title, body, bundle.patch)))
    if rules:
        raise SecretFound(f"the pull request holds text that looks like a credential ({', '.join(rules)})")
    old = {file.path: file for file in bundle.snapshot.files}
    return PullRequestDraft(
        change_key=key,
        repo_id=bundle.repo.id,
        branch=branch_for(key),
        base_branch=bundle.repo.base_branch,
        base_sha=bundle.snapshot.base_sha,
        title=title,
        body=body + "\n",
        is_draft=outcome == "draft_pull_request",
        patch=bundle.patch,
        files=tuple(
            FileChange(
                path=file.path,
                mode=file.mode,
                before_sha256=old[file.path].sha256,
                after_sha256=file.sha256,
            )
            for file in after.files
            if file.sha256 != old[file.path].sha256
        ),
    )


def _title_word(text: str) -> str:
    """A title often becomes a commit message, where mentions and issue numbers act. Keep plain letters."""
    return re.sub(r"[^A-Za-z0-9._/+-]+", "-", text).strip("-/")[:80] or "API"


def _summary(bundle: RunBundle) -> str:
    release = bundle.release
    files = len({edit.path for edit in bundle.edits})
    places = len({edit.site_id for edit in bundle.edits})
    lines = [
        f"{code(release.package)} changes between {code(release.from_version)} "
        f"and {code(release.to_version)}. This pull request updates {places} "
        f"affected {_plural(places, 'place')} in {files} {_plural(files, 'file')}."
    ]
    sources = _sources(bundle)
    if sources:
        lines.append("Source: " + ", ".join(sources))
    return "\n\n".join(lines)


def _plural(count: int, word: str) -> str:
    return word if count == 1 else word + "s"


def _used_changes(bundle: RunBundle) -> list[ChangeSpec]:
    edited = {edit.site_id for edit in bundle.edits}
    used = {site.change_id for site in bundle.scan.sites if site.id in edited}
    return [change for change in bundle.release.changes if change.id in used]


def _sources(bundle: RunBundle) -> list[str]:
    """Links to the provider's own pages. An address on any other host is shown as text."""
    hosts = frozenset(parent_domain(urlsplit(url).hostname or "") for url in bundle.release.base_urls)
    found: dict[str, str] = {}
    for change in _used_changes(bundle):
        replacement = change.replacement
        if replacement is None or replacement.source_url is None:
            continue
        trusted = hosts
        if replacement.basis == "reviewed_pack":  # our own list names this address
            trusted = hosts | {urlsplit(replacement.source_url).hostname or ""}
        found.setdefault(replacement.source_url, link(replacement.source_url, trusted - {""}))
    return list(found.values())[:10]


def _changes(bundle: RunBundle) -> str:
    authors = {edit.site_id: edit.author for edit in bundle.edits}
    changes = {change.id: change for change in bundle.release.changes}
    sites = [site for site in bundle.scan.sites if site.id in authors]
    rows = [
        f"| {_place(site)} | {_what(changes[site.change_id])} "
        f"| {'AI-written' if authors[site.id] == 'model' else 'codemod'} |"
        for site in sites[:MAX_ROWS]
    ]
    if len(sites) > MAX_ROWS:
        rows.append(f"| {len(sites) - MAX_ROWS} more places | See the diff | |")
    return "\n".join(["## Changes", "", "| Place | Change | Written by |", "|---|---|---|", *rows])


def _place(site: CallSite) -> str:
    return code(f"{site.path}:{site.line}", 300)


def _what(change: ChangeSpec) -> str:
    """One line about a change, from its typed fields."""
    transform, where = change.transform, change.location
    call = f" in {code(f'{where.method} {where.path}')}" if where.path is not None else ""
    if isinstance(transform, RenameSymbol) and where.symbol is not None:
        return f"{code(where.symbol.name)} is now named {code(transform.new_name)}"
    if isinstance(transform, RewriteArgs) and where.symbol is not None:
        return f"New arguments for {code(where.symbol.name)}"
    if isinstance(transform, RenameRequestField):
        listed = ", as a list" if transform.wrap == "list" else ""
        return f"Request field {code(transform.old_name)} becomes {code(transform.new_name)}{listed}{call}"
    if isinstance(transform, MoveResponseField):
        old, new = ".".join(transform.from_path), ".".join(transform.to_path)
        return f"Response field {code(old)} is read from {code(new)}{call}"
    if isinstance(transform, SetVersionPin):
        return f"API version {code(transform.name)} becomes {code(transform.to_value)}"
    subject = code(where.symbol.name) if where.symbol is not None else code(where.pointer or change.kind)
    target = f": use {code(change.replacement.target)}" if change.replacement is not None else ""
    return f"{subject}{call}{target}"


def _ledger(bundle: RunBundle, report: VerificationReport) -> str:
    checks = {check.name: check for check in report.checks}
    missing = [name for name in CHECK_NAMES if name not in checks]
    if missing or len(report.checks) != len(CHECK_NAMES):
        raise ComposeError(f"the ledger does not hold every check exactly once: {', '.join(missing)}")
    ordered = [checks[name] for name in CHECK_NAMES]
    done = [_checked(check) for check in ordered if check.status in ("passed", "failed")]
    not_done = [_not_checked(check) for check in ordered if check.status not in ("passed", "failed")]
    if report.has_model_edits:
        review = bundle.review
        if review is None or review.status == "not_run":
            reason = (
                review.not_run_reason if review is not None and review.not_run_reason else "no reason given"
            )
            not_done.append(f"- **Second AI review of the AI-written edits** (not run): {prose(reason)}")
        else:
            done.append("| Second AI review | no objection | It does not replace yours |")
    not_done.append(
        "- **Real requests**: nothing was sent to the provider, and tests that mock it can hide a mistake"
    )
    return "\n".join(
        [
            "## Checked",
            "",
            "| Check | Result | Evidence |",
            "|---|---|---|",
            *done,
            "",
            "## Not checked",
            "",
            *not_done,
        ]
    )


def _checked(check: Check) -> str:
    result = "passed" if check.status == "passed" else "**FAILED**"
    command = f" ({code(check.command)})" if check.command is not None else ""
    return f"| {_CHECK_TITLES[check.name]} | {result} | {prose(check.detail)}{command} |"


def _not_checked(check: Check) -> str:
    status = "not run" if check.status == "not_run" else "inconclusive"
    return f"- **{_CHECK_TITLES[check.name]}** ({status}): {prose(check.detail)}"


def _left_alone(bundle: RunBundle) -> str:
    sites = {site.id: site for site in bundle.scan.sites}
    lines = [
        f"- {_place(sites[item.site_id])}: {prose(item.detail)}" for item in bundle.abstentions[:MAX_ROWS]
    ]
    if len(bundle.abstentions) > MAX_ROWS:
        lines.append(f"- {len(bundle.abstentions) - MAX_ROWS} more places")
    if not bundle.scan.complete:
        lines.append(
            "- **The scan is not complete**, so there may be affected places that are not listed here"
        )
    lines += [
        f"- {code(item.path)} was not scanned ({item.code.replace('_', ' ')})"
        for item in bundle.scan.skipped[:20]
    ]
    if len(bundle.scan.skipped) > 20:
        lines.append(f"- {len(bundle.scan.skipped) - 20} more files were not scanned")
    return "\n".join(["## Left unchanged", "", *(lines or ["Nothing that we know of."])])


def _merge_and_undo(bundle: RunBundle) -> str:
    version = code(bundle.release.to_version)
    if bundle.plan.pin_moves:
        order = f"This also moves the API version to {version}. No other upgrade is needed first."
    elif all(change.works_on == "both" for change in _used_changes(bundle)):
        order = "The new code works before and after the provider's change, so it can be merged at any time."
    else:
        order = f"The new code needs version {version}, which this repository already uses."
    undo = "Revert this pull request. It changes no data and no configuration outside these files."
    return f"## Merge order\n\n{order}\n\n## Undo\n\n{undo}"
