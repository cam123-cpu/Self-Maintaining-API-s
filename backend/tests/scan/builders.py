"""Small releases, repositories and SDK packages for the scan and fix tests."""

import io
import json
import tarfile
import zipfile
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from sma import fix, scan
from sma.contracts import (
    Abstention,
    Approval,
    ArtifactIdentity,
    CallSite,
    ChangeBody,
    ChangeLocation,
    ChangeSpec,
    Edit,
    Evidence,
    Release,
    Replacement,
    Repo,
    SetVersionPin,
    Snapshot,
    SnapshotFile,
    SymbolRef,
    compute_release_id,
    compute_snapshot_id,
    make_change,
    sha256_hex,
)
from sma.interfaces import artifacts

API = "https://api.acmepay.example/v1"
GUIDE = "https://docs.acmepay.example/changelog"
NOW = datetime(2026, 12, 28, tzinfo=UTC)
Files = Mapping[str, str | bytes]


def snapshot(files: Files, skipped: Sequence[Any] = ()) -> Snapshot:
    items = []
    for path, content in sorted(files.items()):
        data = content.encode() if isinstance(content, str) else content
        items.append(SnapshotFile(path=path, size=len(data), mode="100644", sha256=artifacts().put(data)))
    return Snapshot(
        id=compute_snapshot_id("repo_test", "main", None, items),
        repo_id="repo_test",
        base_ref="main",
        files=tuple(items),
        skipped=tuple(skipped),
    )


def release(
    surface: str,
    changes: Sequence[dict[str, Any]],
    package: str = "acmepay",
    old: bytes = b"old",
    new: bytes = b"new",
    versions: tuple[str, str] = ("1.0.0", "2.0.0"),
    base_urls: tuple[str, ...] | None = None,
) -> Release:
    """`changes` are ChangeBody fields; the ones every change needs have defaults."""
    old_sha, new_sha = artifacts().put(old), artifacts().put(new)
    methods = {"openapi": "openapi_info", "python_sdk": "wheel_metadata", "ts_sdk": "npm_package_json"}
    before, after = (
        ArtifactIdentity.model_validate(
            {"method": methods[surface], "name": package, "version": version, "sha256": sha}
        )
        for version, sha in zip(versions, (old_sha, new_sha), strict=True)
    )
    release_id = compute_release_id("acmepay", package, surface, before, after)
    if base_urls is None:
        base_urls = (API,) if surface == "openapi" else ()
    return Release(
        id=release_id,
        provider="acmepay",
        package=package,
        surface=surface,  # type: ignore[arg-type]
        from_version=versions[0],
        to_version=versions[1],
        from_sha=old_sha,
        to_sha=new_sha,
        from_identity=before,
        to_identity=after,
        base_urls=base_urls,
        changes=tuple(_change(release_id, surface, old_sha, fields) for fields in changes),
    )


def _change(release_id: str, surface: str, old_sha: str, fields: dict[str, Any]) -> ChangeSpec:
    source = "old_spec" if surface == "openapi" else "old_sdk"
    defaults: dict[str, Any] = {
        "contract_effect": "breaking",
        "basis": "reviewed_pack",
        "replacement": Replacement(target="the new form", basis="reviewed_pack", source_url=GUIDE),
        "works_on": "new_only",
        "evidence": (Evidence(source=source, sha256=old_sha),),  # type: ignore[arg-type]
    }
    return make_change(ChangeBody(release_id=release_id, surface=surface, **(defaults | fields)))  # type: ignore[arg-type]


def symbol(
    module: str, name: str, access: Sequence[str], transform: Any, kind: str = "method", **fields: Any
) -> dict[str, Any]:
    by_type = {"rewrite_args": "sdk.signature_changed", "set_version_pin": "server.changed"}
    change_kind = by_type.get(getattr(transform, "type", ""), "sdk.symbol_removed_or_renamed")
    where = ChangeLocation(symbol=SymbolRef(module=module, name=name, kind=kind, access=tuple(access)))  # type: ignore[arg-type]
    return {"kind": change_kind, "location": where, "transform": transform} | fields


def http(
    kind: str, method: str, path: str, pointer: str | None, transform: Any = None, **fields: Any
) -> dict[str, Any]:
    group = kind.split(".")[0]
    direction = group if group in ("request", "response") else None
    where = ChangeLocation(method=method, path=path, pointer=pointer, direction=direction)  # type: ignore[arg-type]
    return {"kind": kind, "location": where, "transform": transform, "works_on": "both"} | fields


def header_pin(name: str, old: str, new: str) -> dict[str, Any]:
    transform = SetVersionPin(pin="http_header", name=name, from_values=(old,), to_value=new)
    return {"kind": "server.changed", "location": ChangeLocation(), "transform": transform}


def wheel(files: Files) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for path, content in files.items():
            archive.writestr(path, content)
    return buffer.getvalue()


def tarball(files: Files) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for path, content in files.items():
            data = content.encode() if isinstance(content, str) else content
            info = tarfile.TarInfo(f"package/{path}")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def spec(paths: dict[str, Any], schemas: dict[str, Any] | None = None) -> bytes:
    return json.dumps({"openapi": "3.0.3", "paths": paths, "components": {"schemas": schemas or {}}}).encode()


def text_at(files: Files, site: CallSite) -> str:
    content = files[site.path]
    data = content.encode() if isinstance(content, str) else content
    return data[site.start_byte : site.end_byte].decode()


def approve(change: ChangeSpec, **fields: Any) -> Approval:
    values = {"decision": "approve", "decided_at": NOW} | fields
    return Approval(change_id=change.id, fingerprint=change.fingerprint, **values)


def repo(**fields: Any) -> Repo:
    return Repo(
        **({"id": "repo_test", "numeric_id": -1, "name": "test", "source": "local", "root": "C:/x"} | fields)
    )


def fix_exact(snap: Snapshot, rel: Release) -> tuple[list[Edit], list[Abstention]]:
    """Run the codemod on every exact site that has a transform."""
    changes = {change.id: change for change in rel.changes}
    edits: list[Edit] = []
    abstentions: list[Abstention] = []
    for site in scan.scan(snap, rel).sites:
        change = changes[site.change_id]
        if site.confidence == "exact" and change.transform is not None:
            result = fix.codemod(snap, site, change)
            if isinstance(result, Abstention):
                abstentions.append(result)
            else:
                edits += result
    return edits, abstentions


def apply(files: Files, edits: Sequence[Edit]) -> dict[str, str]:
    """A stand-in for `safety.apply_edits`, so these tests need no other module."""
    result = {path: text.encode() if isinstance(text, str) else text for path, text in files.items()}
    hashes = {path: sha256_hex(data) for path, data in result.items()}
    ends: dict[str, int] = {}
    for edit in sorted(edits, key=lambda item: (item.path, -item.start_byte, -item.end_byte)):
        assert edit.file_sha256 == hashes[edit.path]
        assert edit.end_byte <= ends.get(edit.path, len(result[edit.path])), "edits overlap"
        ends[edit.path] = edit.start_byte
        data = result[edit.path]
        result[edit.path] = data[: edit.start_byte] + edit.replacement + data[edit.end_byte :]
    return {path: data.decode() for path, data in result.items()}


def shifted(site: CallSite, edits: Sequence[Edit]) -> CallSite:
    """The site's span in the edited file."""
    start, end = site.start_byte, site.end_byte
    for edit in edits:
        if edit.path != site.path:
            continue
        grown = len(edit.replacement) - (edit.end_byte - edit.start_byte)
        if edit.end_byte <= site.start_byte and edit.start_byte < site.start_byte:
            start, end = start + grown, end + grown
        elif edit.start_byte >= site.start_byte and edit.end_byte <= site.end_byte:
            end += grown
    window = site.window.model_copy(update={"start_byte": 0, "end_byte": max(end, site.window.end_byte)})
    return site.model_copy(update={"start_byte": start, "end_byte": end, "window": window})
