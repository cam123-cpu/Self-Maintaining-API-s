"""Scan and check TypeScript and JavaScript files through the Node worker."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from sma.contracts import CallSite, ChangeSpec, Release, SkippedFile, Snapshot, compute_site_id
from sma.errors import WorkerError
from sma.interfaces import artifacts

from . import urls
from .files import Selection
from .nodeworker import call_worker, file_entries, find_tsconfig, sdk_entry
from .openapi import HttpFacts, Spec, Verdict
from .operations import OperationMatcher
from .pyfound import Pin


@dataclass
class TypeScriptResult:
    sites: list[CallSite] = field(default_factory=list)
    skipped: list[SkippedFile] = field(default_factory=list)
    pins: list[Pin] = field(default_factory=list)


def scan_typescript(
    snapshot: Snapshot, release: Release, selection: Selection, matcher: OperationMatcher
) -> TypeScriptResult:
    """A crash is retried once with fewer files. Then no site is `exact` and the crash is listed."""
    if not selection.files:
        return TypeScriptResult()
    crashed = False
    try:
        reply = call_worker("scan", _request(snapshot, release, selection.files, release.from_sha))
    except WorkerError:
        crashed = True
        fewer = {path: selection.files[path] for path in selection.files if path in selection.direct}
        reply = call_worker("scan", _request(snapshot, release, fewer, release.from_sha))
    try:
        result = TypeScriptResult(
            sites=[_site(item) for item in reply["sites"]],
            skipped=[SkippedFile.model_validate(item) for item in reply["skipped"]],
            pins=[Pin(**item) for item in reply["pins"]],
        )
    except (KeyError, TypeError, ValidationError):
        raise WorkerError("The worker reply has an unexpected shape") from None
    changes = {change.id: change for change in release.changes}
    result.sites = [site for item in result.sites if (site := _judge(item, changes, matcher)) is not None]
    if crashed:
        result.sites = [
            site.model_copy(update={"confidence": "probable"}) if site.confidence == "exact" else site
            for site in result.sites
        ]
        detail = "The TypeScript worker crashed once; the second run read fewer files"
        result.skipped.append(SkippedFile(path="(TypeScript worker)", code="worker_crash", detail=detail))
    return result


def check_typescript(
    snapshot: Snapshot,
    release: Release,
    selection: Selection,
    sites: Sequence[CallSite],
    spec: Spec | None,
) -> dict[str, Verdict]:
    wanted = {site.change_id for site in sites}
    changes = {change.id: change for change in release.changes if change.id in wanted}
    body = _request(snapshot, release, selection.files, release.to_sha)
    body["changes"] = [change.model_dump(mode="json") for change in changes.values()]
    reply = call_worker("contract", {**body, "sites": [site.model_dump(mode="json") for site in sites]})
    verdicts: dict[str, Verdict] = {}
    try:
        for site, item in zip(sites, reply["results"], strict=True):
            if item["site_id"] != site.id:
                raise ValueError(item)
            if item["sdk"] is not None:
                verdicts[site.id] = (item["sdk"]["status"], item["sdk"]["detail"])
            else:
                verdicts[site.id] = _compare(item["http"], changes[site.change_id], release, spec)
    except (KeyError, TypeError, ValueError):
        raise WorkerError("The worker reply has an unexpected shape") from None
    return verdicts


def _request(
    snapshot: Snapshot, release: Release, files: Mapping[str, bytes], package_sha: str
) -> dict[str, Any]:
    chosen = dict(files)
    config = find_tsconfig(snapshot)
    if config is not None:
        chosen[config] = artifacts().get(next(file.sha256 for file in snapshot.files if file.path == config))
    version = release.from_version if package_sha == release.from_sha else release.to_version
    sdk = None
    if release.surface == "ts_sdk":
        sdk = sdk_entry(artifacts().get(package_sha), release.package, version)
    return {
        "files": file_entries(chosen),
        "tsconfig_path": config,
        "sdk": sdk,
        "base_urls": list(release.base_urls),
        "changes": [change.model_dump(mode="json") for change in release.changes],
    }


def _site(item: dict[str, Any]) -> CallSite:
    site_id = compute_site_id(item["change_id"], item["path"], item["start_byte"], item["end_byte"])
    return CallSite.model_validate({**item, "id": site_id})


def _judge(site: CallSite, changes: Mapping[str, ChangeSpec], matcher: OperationMatcher) -> CallSite | None:
    """The worker sees only the changed operations. Compare its match with the whole old API."""
    change = changes[site.change_id]
    method, _, url = site.target.partition(" ")
    if change.location.path is None or url == change.location.path:
        return site
    sure = matcher.match(change, method, url.replace("{}", urls.UNKNOWN), True)
    if sure is None:
        return None
    order = ("exact", "probable", "possible")
    weaker = max(sure, site.confidence, key=order.index)
    return site.model_copy(update={"confidence": weaker})


def _compare(facts: dict[str, Any], change: ChangeSpec, release: Release, spec: Spec | None) -> Verdict:
    transform = change.transform
    if transform is not None and transform.type == "set_version_pin":
        value = facts["headers"][0]["value"] if facts["headers"] else None
        if value is None:
            return "inconclusive", "The version is not a literal"
        moved = value == transform.to_value
        return ("passed", f"The version is {value}") if moved else ("failed", "The version was not moved")
    if spec is None:
        return "inconclusive", "The new API file could not be read"
    url = facts["url"]
    split = urls.split_base(url.replace("{}", urls.UNKNOWN), release.base_urls) if url else None
    body = facts["body"]
    return spec.check(
        HttpFacts(
            method=facts["method"],
            path=split.path if split is not None and split.host_known else None,
            query=tuple(facts["query"]["keys"]),
            query_complete=facts["query"]["complete"],
            body=tuple(tuple(key) for key in body["keys"]) if body else (),
            body_complete=body["complete"] if body else False,
            has_body=body is None or bool(body["keys"]) or not body["complete"],
            response_reads=tuple(tuple(key) for key in facts["response_reads"]),
        ),
        change.location.direction,
    )
