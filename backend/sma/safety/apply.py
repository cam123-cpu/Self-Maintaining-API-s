"""The one function that changes customer code, and the diff that shows it."""

import difflib
from collections import defaultdict
from collections.abc import Iterator, Sequence

from sma.contracts import Edit, Snapshot, SnapshotFile, compute_snapshot_id
from sma.errors import EditError
from sma.interfaces import artifacts


def apply_edits(snapshot: Snapshot, edits: Sequence[Edit]) -> Snapshot:
    by_path: defaultdict[str, list[Edit]] = defaultdict(list)
    for edit in edits:
        by_path[edit.path].append(edit)
    known = {file.path: file for file in snapshot.files}
    # Work out every file before storing any, so a bad edit leaves nothing behind.
    contents = {path: _edited(known.get(path), path, items) for path, items in by_path.items()}
    files = tuple(
        SnapshotFile(
            path=file.path,
            size=len(contents[file.path]),
            mode=file.mode,
            sha256=artifacts().put(contents[file.path]),
        )
        if file.path in contents
        else file
        for file in snapshot.files
    )
    return Snapshot(
        id=compute_snapshot_id(snapshot.repo_id, snapshot.base_ref, snapshot.base_sha, files),
        repo_id=snapshot.repo_id,
        base_ref=snapshot.base_ref,
        base_sha=snapshot.base_sha,
        files=files,
        skipped=snapshot.skipped,
    )


def _edited(file: SnapshotFile | None, path: str, edits: list[Edit]) -> bytes:
    if file is None:
        raise EditError(f"{path} is not in the snapshot")
    if any(edit.file_sha256 != file.sha256 for edit in edits):
        raise EditError(f"{path} is not the version the edit was made for")
    data = artifacts().get(file.sha256)
    ordered = sorted(edits, key=lambda edit: (edit.start_byte, edit.end_byte))
    if any(edit.end_byte > len(data) for edit in ordered):
        raise EditError(f"an edit is outside {path}")
    for first, second in zip(ordered, ordered[1:], strict=False):
        same_place = first.start_byte == first.end_byte == second.start_byte == second.end_byte
        if second.start_byte < first.end_byte or same_place:
            raise EditError(f"two edits overlap in {path}")
    for edit in reversed(ordered):
        data = data[: edit.start_byte] + edit.replacement + data[edit.end_byte :]
    return data


def changed_files(before: Snapshot, after: Snapshot) -> list[tuple[SnapshotFile, SnapshotFile]]:
    """Pairs that differ in content. Edits never add, remove or re-mode a file, so that is an error."""
    if [(file.path, file.mode) for file in before.files] != [(file.path, file.mode) for file in after.files]:
        raise EditError("a file was added, removed or changed its mode")
    return [(a, b) for a, b in zip(before.files, after.files, strict=True) if a.sha256 != b.sha256]


def make_patch(before: Snapshot, after: Snapshot) -> str:
    parts: list[str] = []
    for old, new in changed_files(before, after):
        parts += _file_diff(old.path, _lines(old), _lines(new))
    return "".join(parts)


def _lines(file: SnapshotFile) -> list[str]:
    try:
        text = artifacts().get(file.sha256).decode("utf-8")
    except UnicodeDecodeError as error:
        raise EditError(f"{file.path} is not UTF-8") from error
    # Not splitlines(): that also splits at form feeds and lone carriage returns, which git does not.
    lines = text.split("\n")
    last = lines.pop()
    return [line + "\n" for line in lines] + ([last] if last else [])


def _file_diff(path: str, old: list[str], new: list[str]) -> Iterator[str]:
    for line in difflib.unified_diff(old, new, f"a/{path}", f"b/{path}"):
        yield line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
