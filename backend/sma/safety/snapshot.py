"""Turn a folder or a GitHub tarball into a Snapshot. No links are followed and git is never run."""

import os
import re
import stat
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from sma.contracts import (
    Repo,
    RepoArchive,
    SkipCode,
    SkippedFile,
    Snapshot,
    SnapshotFile,
    compute_snapshot_id,
)
from sma.errors import SnapshotError
from sma.interfaces import artifacts
from sma.safety.archive import read_archive
from sma.safety.paths import fold, omission, path_problem

PROJECT_ROOT = Path(__file__).resolve().parents[3]
MAX_FILE_BYTES = 1_000_000
MAX_FILES = 50_000
MAX_KEPT_BYTES = 256_000_000

_REPARSE_POINT = 0x400  # FILE_ATTRIBUTE_REPARSE_POINT: junctions, symlinks, cloud placeholders
_MAX_SKIPPED_TEXT = 64_000_000
_GIT_SECTION = re.compile(r"\[\s*([\w.-]+)[^\]\"]*+(?:\"(?:[^\"\\]|\\.)*+\")?\s*+\]")

Mode = Literal["100644", "100755"]
_Identity = tuple[int, int]  # device and file number: the same for every name of one file
_Chain = tuple[tuple[Path, _Identity | None], ...]


@dataclass
class _Collector:
    """Files kept so far and the reasons for everything left out."""

    kept: dict[str, tuple[Mode, str]] = field(default_factory=dict)
    sizes: dict[str, int] = field(default_factory=dict)
    skipped: list[SkippedFile] = field(default_factory=list)
    total: int = 0
    skipped_text: int = 0

    def skip(self, path: str, code: SkipCode, detail: str) -> None:
        shown = path.encode("utf-8", "backslashreplace").decode()[:4096]
        self.skipped_text += len(shown)
        if self.skipped_text > _MAX_SKIPPED_TEXT:
            raise SnapshotError("the repository has too many files that are left out")
        self.skipped.append(SkippedFile(path=shown, code=code, detail=detail))

    def skip_link(self, path: str) -> None:
        """A linked `node_modules` is left out on purpose. Any other link can hide source code."""
        left_out = omission(path) or omission(f"{path}/x")
        self.skip(path, *(left_out or ("symlink", "Links and junctions are not followed")))

    def refuses(self, path: str, size: int) -> bool:
        """Record why a file is left out, before any of its bytes are read."""
        left_out = omission(path)
        if left_out is not None:
            self.skip(path, *left_out)
            return True
        problem = path_problem(path)
        if problem is not None:
            self.skip(path, "unsafe_path", problem)
            return True
        if size > MAX_FILE_BYTES:
            self.skip(path, "too_large", f"{size} bytes is over the limit of {MAX_FILE_BYTES}")
            return True
        return False

    def keep(self, path: str, mode: Mode, data: bytes) -> None:
        self.total += len(data)
        if len(self.kept) >= MAX_FILES or self.total > MAX_KEPT_BYTES:
            raise SnapshotError("the repository has too many files or is too large")
        self.sizes[path] = len(data)
        self.kept[path] = (mode, artifacts().put(data))


def take_snapshot(repo: Repo, archive: RepoArchive | None = None) -> Snapshot:
    if (repo.source == "github") != (archive is not None):
        raise SnapshotError("an archive is needed for, and only for, a GitHub repository")
    found = _Collector()
    if archive is None:
        _read_folder(_repo_root(repo), found)
    else:
        _read_tarball(archive, found)
    _drop_submodules(found)
    _drop_collisions(found)
    files = tuple(
        SnapshotFile(path=path, size=found.sizes[path], mode=mode, sha256=sha)
        for path, (mode, sha) in sorted(found.kept.items())
    )
    base_sha = archive.base_sha if archive is not None else None
    return Snapshot(
        id=compute_snapshot_id(repo.id, repo.base_branch, base_sha, files),
        repo_id=repo.id,
        base_ref=repo.base_branch,
        base_sha=base_sha,
        files=files,
        skipped=tuple(sorted(found.skipped, key=lambda item: (item.path, item.code))),
    )


def _repo_root(repo: Repo) -> Path:
    root = Path(repo.root or "")
    if not root.is_absolute():
        if repo.source != "fixture":
            raise SnapshotError("the repository folder must be an absolute path")
        root = PROJECT_ROOT / root
    try:
        root = root.resolve(strict=True)
    except (OSError, RuntimeError, ValueError) as error:
        raise SnapshotError("the repository folder does not exist") from error
    if not root.is_dir():
        raise SnapshotError("the repository path is not a folder")
    return root


def _read_folder(root: Path, found: _Collector) -> None:
    # Each folder comes with the state in which it and the folders around it were checked.
    pending: list[tuple[Path, str, _Chain]] = [(root, "", ((root, _state(root)),))]
    # A hard link gives one file several names, and any of them can be the one that says it is secret. So such
    # files are read last, when all names are known.
    linked: list[tuple[Path, str, os.stat_result, _Chain]] = []
    secret: set[_Identity] = set()
    while pending:
        folder, prefix, chain = pending.pop()
        for name, info in _list_folder(folder):
            path = prefix + name
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & _REPARSE_POINT:
                found.skip_link(path)
            elif stat.S_ISDIR(info.st_mode):
                if _is_secret(f"{path}/x"):
                    secret |= _identities(folder / name)
                if _enter(folder / name, path, found):
                    checked = (folder / name, (info.st_dev, info.st_ino))
                    pending.append((folder / name, path + "/", (*chain, checked)))
            elif not stat.S_ISREG(info.st_mode):
                found.skip(path, "unsafe_path", "Not a regular file")
            elif found.refuses(path, info.st_size):
                if _is_secret(path):
                    secret.add((info.st_dev, info.st_ino))
            elif info.st_nlink > 1:
                linked.append((folder / name, path, info, chain))
            else:
                _keep_file(folder / name, path, info, found)
        _check_unchanged(chain)
    for place, path, info, chain in linked:
        if (info.st_dev, info.st_ino) in secret:
            found.skip(path, "secret_file", "Another name of this file suggests that it holds credentials")
        else:
            _keep_file(place, path, info, found)
            _check_unchanged(chain)


def _is_secret(path: str) -> bool:
    left_out = omission(path)
    return left_out is not None and left_out[0] == "secret_file"


def _identities(folder: Path) -> set[_Identity]:
    """Every file under a folder that is left out. Only their names are read, and no links are followed."""
    found: set[_Identity] = set()
    for place, _, names in os.walk(folder):
        for name in names:
            with suppress(OSError):
                info = os.lstat(os.path.join(place, name))
                found.add((info.st_dev, info.st_ino))
    return found


def _keep_file(place: Path, path: str, info: os.stat_result, found: _Collector) -> None:
    executable = os.name != "nt" and info.st_mode & stat.S_IXUSR
    found.keep(path, "100755" if executable else "100644", _read_unchanged(place, info))


def _check_unchanged(chain: _Chain) -> None:
    """A folder can be swapped for a link after it was checked. What was read would then be another folder."""
    if any(_state(path) != state for path, state in chain):
        raise SnapshotError("a folder changed while the snapshot was taken")


def _state(folder: Path) -> _Identity | None:
    """Which folder this is, or None if it is a link or cannot be read."""
    try:
        info = os.lstat(folder)
    except OSError:
        return None
    is_link = stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & _REPARSE_POINT
    return None if is_link else (info.st_dev, info.st_ino)


def _list_folder(folder: Path) -> Iterator[tuple[str, os.stat_result]]:
    try:
        for name in sorted(os.listdir(folder)):
            yield name, os.lstat(folder / name)
    except (OSError, ValueError) as error:
        raise SnapshotError("a folder or file could not be read") from error


def _enter(folder: Path, path: str, found: _Collector) -> bool:
    left_out = omission(path + "/x")
    problem = path_problem(path)
    if left_out is not None:
        found.skip(path, *left_out)
    elif problem is not None:
        found.skip(path, "unsafe_path", problem)
    elif os.path.lexists(folder / ".git"):
        found.skip(path, "submodule", "Another repository inside this one is not read")
    elif os.path.lexists(folder / "pyvenv.cfg"):
        found.skip(path, "vendored", "A Python virtual environment")
    else:
        return True
    return False


def _read_unchanged(path: Path, listed: os.stat_result) -> bytes:
    """Read a file only if it is still the one we listed, so it cannot be swapped for a link in between."""
    flags = (
        os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    )
    try:
        with os.fdopen(os.open(path, flags), "rb") as handle:
            opened = os.fstat(handle.fileno())
            data = handle.read(MAX_FILE_BYTES + 1)
    except OSError as error:
        raise SnapshotError("a file could not be read") from error
    same = (opened.st_dev, opened.st_ino) == (listed.st_dev, listed.st_ino)
    if not same or len(data) != listed.st_size:
        raise SnapshotError("a file changed while the snapshot was taken")
    return data


def _read_tarball(archive: RepoArchive, found: _Collector) -> None:
    for entry in read_archive(artifacts().get(archive.sha256), archive.base_sha):
        if entry.is_link:
            found.skip_link(entry.path)
        elif not found.refuses(entry.path, entry.size):
            found.keep(entry.path, "100755" if entry.executable else "100644", entry.read())


def _drop_submodules(found: _Collector) -> None:
    """A tarball holds only an empty folder for a submodule, so the list comes from `.gitmodules`."""
    entry = found.kept.get(".gitmodules")
    known = {item.path for item in found.skipped}
    if entry is None:
        if ".gitmodules" in known:
            found.skip(".gitmodules", "submodule", "The list of submodules could not be read")
        return
    sections, paths = _submodules(artifacts().get(entry[1]).decode("utf-8", "backslashreplace"))
    for path in dict.fromkeys(paths):
        if path not in known:
            found.skip(path, "submodule", "Submodules are not read")
    if sections > len(paths):
        found.skip(".gitmodules", "submodule", "It names a submodule without a folder")


def _submodules(text: str) -> tuple[int, list[str]]:
    """The number of submodules and their folders. Git ignores case and white space around names, and lets a
    value follow the section on the same line."""
    sections = 0
    paths: list[str] = []
    for line in text.removeprefix("\ufeff").splitlines():
        line = line.strip()
        section = _GIT_SECTION.match(line)
        if section is not None:
            sections += section[1].lower().startswith("submodule")
            line = line[section.end() :]
        key, _, value = line.partition("=")
        path = value.strip().strip('"')
        if key.strip().lower() == "path" and path:
            paths.append(path)
    return sections, paths


def _drop_collisions(found: _Collector) -> None:
    """Remove files that would overwrite each other on a system that ignores case.

    In this order a folder's content comes right after a file with the folder's name, so comparing neighbours
    is enough and no folder names have to be kept.
    """
    ordered = sorted((fold(path).replace("/", "\0"), path) for path in found.kept)
    clashing: set[str] = set()
    for (key, path), (next_key, next_path) in zip(ordered, ordered[1:], strict=False):
        if next_key == key:
            clashing |= {path, next_path}
        elif next_key.startswith(key + "\0"):
            clashing.add(path)
    for path in sorted(clashing):
        del found.kept[path]
        found.skip(path, "case_collision", "Another path differs only in case")
