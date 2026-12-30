"""Read SDK archives as data. Nothing is installed, built or imported."""

import io
import lzma
import re
import zipfile
import zlib
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from typing import IO, cast

from sma.detect.tarball import Member, read_members
from sma.errors import ArtifactIdentityError, InputLimitExceeded, InvalidSpec

MAX_ENTRIES = 40_000
MAX_FILE_BYTES = 10_000_000
MAX_TOTAL_BYTES = 200_000_000
MAX_METADATA_BYTES = 1_000_000
_DAMAGED_ZIP = (
    zipfile.BadZipFile,
    NotImplementedError,
    RuntimeError,
    OSError,
    EOFError,
    ValueError,
    zlib.error,
    lzma.LZMAError,
)
_DAMAGED_GZIP = (OSError, EOFError, zlib.error)
# `PACKAG~1.JSO` opens `package.json` on Windows, so a file of that name can take its place.
_WINDOWS_SHORT_NAME = re.compile(r"[^.]{1,7}~[0-9]+(\.[^.]{0,3})?")


def read_wheel_metadata(data: bytes) -> tuple[str, bytes]:
    """The only top-level `*.dist-info` folder, without that ending, and its `METADATA`.

    A vendored package deeper in the wheel does not count. pip refuses a wheel with two of these folders.
    """
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            _check_count(len(entries))
            found, folders, places = [], set(), set()
            for entry in entries:
                parts = _wheel_parts(entry)
                place = tuple(_on_disk(part) for part in parts)
                if not entry.is_dir():
                    if place in places:
                        raise ArtifactIdentityError("it has more than one file for the same place")
                    if any(part.endswith((".", " ")) for part in parts):  # Windows leaves these out
                        raise ArtifactIdentityError("it holds a file that gets another name on Windows")
                    places.add(place)
                    _check_data_folder(place)
                if place[0].endswith(".dist-info"):
                    folders.add(parts[0])
                    if place[1:] == ("metadata",):
                        found.append(entry)
            _check_single(len(found), "top-level .dist-info/METADATA")
            _check_single(len(folders), "top-level .dist-info folder")
            folder = folders.pop()
            if found[0].filename != f"{folder.removesuffix('.dist-info')}.dist-info/METADATA":
                raise ArtifactIdentityError("its .dist-info/METADATA has another name")  # not found on Linux
            return folder.removesuffix(".dist-info"), _read_metadata(archive, found[0])
    except _DAMAGED_ZIP as error:
        raise InvalidSpec("the wheel cannot be read") from error


def _wheel_parts(entry: zipfile.ZipInfo) -> list[str]:
    name = entry.orig_filename
    parts = name.removesuffix("/").split("/")
    # Windows takes what is before a colon for a drive, and what is behind it for a part of a file.
    if any(character in name for character in "\\:\0") or any(part in ("", ".", "..") for part in parts):
        raise InvalidSpec("the wheel holds an unsafe path")
    if entry.filename != name:  # from the extra field 0x7075, which pip follows and other tools do not
        raise ArtifactIdentityError("it gives two names for one file")
    for part in parts:
        _refuse_short_name(part)
    return parts


def _check_data_folder(place: tuple[str, ...]) -> None:
    """pip puts `*.data` over the files it has already installed, so we would compare other code."""
    if not place[0].endswith(".data"):
        return
    if any(part.endswith(".dist-info") for part in place):
        raise ArtifactIdentityError("it would install a second .dist-info folder over the first")
    kind = place[1] if len(place) > 1 else ""
    if kind not in ("scripts", "headers", "data") or (kind == "data" and place[-1].endswith((".py", ".pyi"))):
        raise ArtifactIdentityError("it would install code from its .data folder over the package")


def _on_disk(name: str) -> str:
    """The name as Windows and macOS compare it: `Metadata`, `METADATA.` and `metadata` are one file there."""
    return name.rstrip(". ").casefold()


def _refuse_short_name(name: str) -> None:
    if _WINDOWS_SHORT_NAME.fullmatch(name.rstrip(". ")):
        raise ArtifactIdentityError("it holds a Windows short name, which can stand for another file")


def _read_metadata(archive: zipfile.ZipFile, entry: zipfile.ZipInfo) -> bytes:
    try:
        with archive.open(entry) as source:
            content = source.read(MAX_METADATA_BYTES + 1)
    except _DAMAGED_ZIP as error:
        raise ArtifactIdentityError("its METADATA cannot be read") from error
    _check_metadata_size(len(content))
    return content


def read_package_json(data: bytes) -> bytes:
    """The only `package.json` directly in the package's root folder, whatever that folder is called."""
    found: list[tuple[tuple[str, ...], bytes]] = []
    for member in _npm_members(data):  # to the end, because a second one may come last
        if member.parts:
            _refuse_short_name(member.parts[0])
        paths = member.parts, member.short_parts
        at_manifest = [bool(parts) and _on_disk(parts[0]) == "package.json" for parts in paths]
        if not any(at_manifest):
            continue
        if not all(at_manifest) or not member.is_file:
            raise ArtifactIdentityError("its package.json is not a plain file")
        _check_metadata_size(member.size)
        found.append((member.parts, member.read()))
        _check_single(len(found), "package.json in its root folder")
    _check_single(len(found), "package.json in its root folder")
    parts, content = found[0]
    if parts != ("package.json",):  # not found on Linux
        raise ArtifactIdentityError("its package.json has another name")
    return content


def _npm_members(data: bytes) -> Iterator[Member]:
    for count, member in enumerate(read_members(cast(IO[bytes], _CappedGzip(data))), start=1):
        _check_count(count)
        yield member


def _check_single(count: int, what: str) -> None:
    if count != 1:
        raise ArtifactIdentityError(f"it has {'more than one' if count else 'no'} {what}")


def _check_metadata_size(size: int) -> None:
    if size > MAX_METADATA_BYTES:
        raise InputLimitExceeded(f"the package metadata is larger than {MAX_METADATA_BYTES} bytes")


def unpack_wheel(data: bytes, target: Path) -> None:
    """Write the wheel's Python sources, and nothing else, below `target`."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            _check_count(len(entries))
            total = 0
            for entry in entries:
                if entry.is_dir() or not entry.filename.endswith((".py", ".pyi")):
                    continue
                name = _safe_name(entry.filename)
                total += entry.file_size
                _check_size(entry.file_size, total)
                path = target / name
                path.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(entry) as source:
                    # The declared size may lie, so the read has its own limit.
                    content = source.read(MAX_FILE_BYTES + 1)
                _check_size(len(content), total)
                path.write_bytes(content)
    except _DAMAGED_ZIP as error:
        raise InvalidSpec("the wheel cannot be read") from error


def read_declarations(data: bytes) -> dict[str, str]:
    """`.d.ts` files of an npm tarball by path inside the package."""
    result: dict[str, str] = {}
    total = 0
    for member in _npm_members(data):
        name = "/".join(member.parts)
        if not member.is_file or not name.endswith((".d.ts", ".d.mts", ".d.cts")):
            continue
        total += member.size
        _check_size(member.size, total)
        result[_safe_name(name)] = member.read().decode("utf-8", "replace")
    return result


class _CappedGzip(io.RawIOBase):
    """Stops a compression bomb while it is being unpacked."""

    def __init__(self, data: bytes) -> None:
        import gzip

        self._source = gzip.GzipFile(fileobj=io.BytesIO(data))
        self._read = 0

    def readable(self) -> bool:
        return True

    def read(self, size: int = -1) -> bytes:
        try:
            chunk = self._source.read(size)
        except _DAMAGED_GZIP as error:
            raise InvalidSpec("the npm tarball cannot be read") from error
        self._read += len(chunk)
        _check_size(0, self._read)
        return chunk


def _safe_name(name: str) -> str:
    path = PurePosixPath(name)
    if "\\" in name or ":" in name or path.is_absolute() or ".." in path.parts:
        raise InvalidSpec("the archive holds an unsafe path")
    return str(path)


def _check_count(count: int) -> None:
    if count > MAX_ENTRIES:
        raise InputLimitExceeded("the archive holds too many files")


def _check_size(size: int, total: int) -> None:
    if size > MAX_FILE_BYTES or total > MAX_TOTAL_BYTES:
        raise InputLimitExceeded("the archive is too large when unpacked")
