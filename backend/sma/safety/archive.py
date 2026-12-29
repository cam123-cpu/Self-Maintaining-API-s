"""Read a gzip-compressed tar file in memory. Nothing is ever extracted to disk.

GitHub's tarballs come from `git archive`: one top folder, and only files, folders and links. Anything else
means the archive is not what we asked for, so the whole archive is refused.
"""

import gzip
import hashlib
import io
import tarfile
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from typing import IO, Any, cast

from sma.errors import SnapshotError

MAX_UNPACKED_BYTES = 1_000_000_000
MAX_MEMBERS = 200_000
MAX_READ = 4_000_000  # no file we keep needs a larger single read
MAX_HEADER = 1_000_000
_BLOCK = 512


@dataclass(frozen=True)
class Entry:
    path: str  # without the top folder; not yet checked for Windows tricks
    size: int
    executable: bool
    is_link: bool
    _tar: tarfile.TarFile
    _member: tarfile.TarInfo

    def read(self) -> bytes:
        """Call before moving to the next entry."""
        handle = self._tar.extractfile(self._member)
        if handle is None:
            raise SnapshotError("the archive holds an unreadable file")
        data = handle.read()
        if len(data) != self.size:
            raise SnapshotError("the archive is cut off")
        return data


class _Unpacked(io.RawIOBase):
    """Forward-only view of the decompressed bytes that stops a decompression bomb.

    `tarfile` steps back one byte at the end of some members. Seeking back in a gzip stream restarts it, so
    that one byte is remembered instead.
    """

    def __init__(self, data: bytes) -> None:
        self._gzip = gzip.GzipFile(fileobj=io.BytesIO(data))
        self._position = 0
        self._last = b""
        self._stepped_back = False

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._position - self._stepped_back

    def read(self, size: int = -1) -> bytes:
        if not 0 <= size <= MAX_READ:
            raise SnapshotError("the archive holds an oversized header")
        head = b""
        if self._stepped_back and size:
            head, self._stepped_back = self._last[-1:], False
        chunks = [head]
        missing = size - len(head)
        while missing:
            chunk = self._gzip.read(missing)
            if not chunk:
                break
            chunks.append(chunk)
            missing -= len(chunk)
            self._position += len(chunk)
            if self._position > MAX_UNPACKED_BYTES:
                raise SnapshotError("the archive is too large when unpacked")
        data = b"".join(chunks)
        if data:
            self._last = data[-_BLOCK:]
        _refuse_huge_header(data)
        return data

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        if whence != io.SEEK_SET or offset < self.tell() - 1:
            raise SnapshotError("the archive is not in order")
        if offset == self.tell() - 1:
            if self._stepped_back or not self._last:
                raise SnapshotError("the archive is not in order")
            self._stepped_back = True
        while self.tell() < offset:
            if not self.read(min(offset - self.tell(), 65536)):
                break
        return self.tell()

    def ended_cleanly(self) -> bool:
        """True after an end-of-archive block. Also checks the gzip checksum by reading to the end."""
        clean = self._last == bytes(_BLOCK)
        while self.read(65536):
            pass
        return clean


def _refuse_huge_header(block: bytes) -> None:
    """`tarfile` loads long names and extended headers into memory whole, whatever size they claim."""
    is_extension = len(block) == _BLOCK and block[257:262] == b"ustar" and block[156:157] in b"xgXLK"
    if is_extension and tarfile.nti(block[124:136]) > MAX_HEADER:  # type: ignore[attr-defined]
        raise SnapshotError("the archive holds an oversized header")


def read_archive(data: bytes, expected_commit: str) -> Iterator[Entry]:
    """Yield files and links in archive order. Raises SnapshotError for any unsafe or damaged archive."""
    stream = _Unpacked(data)
    try:
        with tarfile.open(fileobj=cast(IO[bytes], stream), mode="r:", errors="surrogateescape") as tar:
            yield from _entries(tar)
            if not stream.ended_cleanly():
                raise SnapshotError("the archive is damaged or cut off")
            commit = tar.pax_headers.get("comment")
            if commit is not None and commit != expected_commit:
                raise SnapshotError("the archive is for another commit")
    except (tarfile.TarError, EOFError, OSError, zlib.error, ValueError) as error:
        raise SnapshotError("the archive is damaged") from error


def _entries(tar: tarfile.TarFile) -> Iterator[Entry]:
    top: str | None = None
    seen: set[bytes] = set()  # short hashes, because names can be long and there can be many
    for count, member in enumerate(tar):
        if count >= MAX_MEMBERS:
            raise SnapshotError("the archive has too many entries")
        name = member.name
        parts = name.split("/")
        if name.startswith(("/", "\\")) or ".." in parts or ".." in name.split("\\") or "\0" in name:
            raise SnapshotError("the archive holds a path that leaves its folder")
        top = top or parts[0]
        if parts[0] != top:
            raise SnapshotError("the archive has more than one top folder")
        if member.isdir():
            continue
        if not (member.issym() or member.isreg()) or member.issparse() or len(parts) < 2:
            raise SnapshotError("the archive holds an entry that git would not write")
        path = "/".join(parts[1:])
        key = hashlib.blake2b(path.encode("utf-8", "surrogateescape"), digest_size=16).digest()
        if key in seen:
            raise SnapshotError("the archive holds the same path twice")
        seen.add(key)
        yield Entry(path, member.size, bool(member.mode & 0o100), member.issym(), tar, member)
        # TarFile remembers every member; a large repository would keep them all in memory.
        cast(Any, tar).members.clear()
