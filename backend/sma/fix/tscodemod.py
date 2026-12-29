"""Run one TypeScript or JavaScript codemod through the Node worker."""

import re
from posixpath import dirname, join, normpath

from pydantic import ValidationError

from sma.contracts import Abstention, CallSite, ChangeSpec, Edit, Snapshot
from sma.errors import ArtifactMissing, WorkerError
from sma.interfaces import artifacts

from .nodeworker import TS_SUFFIXES, call_worker, file_entries, find_tsconfig, sdk_entry

# Files are sent only so that the checker can find the types of arguments.
_MAX_NEIGHBOURS = 100
_IMPORT = re.compile(rb"""(?:\bfrom|\bimport|\brequire\s*\(|\bimport\s*\()\s*['"](\.[^'"\r\n]*)['"]""")


def run_codemod(snapshot: Snapshot, site: CallSite, change: ChangeSpec) -> list[Edit] | Abstention:
    hashes = {file.path: file.sha256 for file in snapshot.files}
    files = _with_neighbours(site.path, hashes)
    config = find_tsconfig(snapshot)
    if config is not None:
        files[config] = artifacts().get(hashes[config])
    reply = call_worker(
        "codemod",
        {
            "files": file_entries(files),
            "tsconfig_path": config,
            "sdk": _old_types(change),
            "base_urls": [],
            "changes": [change.model_dump(mode="json")],
            "sites": [site.model_dump(mode="json")],
        },
    )
    try:
        (result,) = reply["results"]
        if result["abstention"] is not None:
            given_up = Abstention.model_validate(result["abstention"])
            if given_up.site_id != site.id or result["edits"]:
                raise ValueError("abstention")
            return given_up
        edits = [Edit.model_validate(item) for item in result["edits"]]
        if not edits or any(
            (edit.site_id, edit.path, edit.file_sha256, edit.author)
            != (site.id, site.path, hashes[site.path], "codemod")
            for edit in edits
        ):
            raise ValueError("edits")
    except (KeyError, TypeError, ValueError, ValidationError):
        raise WorkerError("The worker reply has an unexpected shape") from None
    return edits


def _old_types(change: ChangeSpec) -> dict[str, object] | None:
    """The old SDK, when the change names the package file as evidence. It only helps to prove types."""
    symbol = change.location.symbol
    if symbol is None:
        return None
    parts = symbol.module.split("/")
    package = "/".join(parts[: 2 if symbol.module.startswith("@") else 1])
    for item in change.evidence:
        if item.source == "old_sdk":
            try:
                entry = sdk_entry(artifacts().get(item.sha256), package, "old")
            except ArtifactMissing:
                continue
            if entry is not None:
                return entry
    return None


def _with_neighbours(path: str, hashes: dict[str, str]) -> dict[str, bytes]:
    """The file and what it imports through relative paths, step by step."""
    files: dict[str, bytes] = {}
    waiting = [path]
    while waiting and len(files) <= _MAX_NEIGHBOURS:
        current = waiting.pop(0)
        if current in files:
            continue
        files[current] = artifacts().get(hashes[current])
        for match in _IMPORT.finditer(files[current]):
            name = normpath(join(dirname(current), match[1].decode(errors="replace")))
            stem = re.sub(r"\.[cm]?jsx?$", "", name)
            options = [name, *(f"{base}{end}" for base in (stem, f"{name}/index") for end in TS_SUFFIXES)]
            waiting += [item for item in options if item in hashes and item.endswith(TS_SUFFIXES)][:1]
    return files
