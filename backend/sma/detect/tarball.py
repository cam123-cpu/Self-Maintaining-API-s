"""Read a tar archive block by block, and refuse one that other tools could read differently.

`tarfile` forgives what npm does not, and the other way round. A second `package.json` that only npm sees
would make the proof of identity worthless. So whatever readers disagree about is refused here: headers with
a wrong checksum, data after the end, names in more than one form, and the rare entry types.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import IO

from sma.errors import InputLimitExceeded, InvalidSpec

MAX_EXTRA_BYTES = 1_000_000  # one extended header or long name; npm ignores larger ones
_BLOCK = 512
_CHUNK = 65536
_EXTENDED, _GLOBAL, _LONG_NAME, _LONG_LINK = b"x", b"g", b"L", b"K"
_EXTRAS = (_EXTENDED, _GLOBAL, _LONG_NAME, _LONG_LINK)
_FILES, _LINKS, _FOLDER = (b"0", b"\0"), (b"1", b"2"), b"5"
# Records that change no name, no size and no type. `GNU.sparse.name`, for one, renames a file in Python only.
_HARMLESS = re.compile(
    r"[acm]time|charset|comment|[ug]id|[ug]name|SCHILY\.(dev|ino|nlink|fflags|xattr\..+|acl\..+)"
    r"|LIBARCHIVE\..+|NODETAR\..+"
)


@dataclass(frozen=True)
class Member:
    """One file, link or folder. `read` works until the next one is asked for."""

    parts: tuple[str, ...]  # the path without its first folder, as npm counts it
    short_parts: tuple[str, ...]  # the same for the short name, which a reader may fall back to
    is_file: bool
    size: int
    _body: "_Body"

    def read(self) -> bytes:
        return self._body.read(self.size)


def read_members(source: IO[bytes]) -> Iterator[Member]:
    """Everything in the archive, to its very end. `source` has to limit how much it gives."""
    extras: dict[bytes, bytes] = {}
    block = _take(source, _BLOCK)
    if not block:
        raise _unusual("it is empty")
    while block and any(block):
        header = _Header(block)
        body = _Body(source, header.size)
        if header.kind in _EXTRAS:
            if header.kind in extras:
                raise _unusual("two extended headers of one kind follow each other")
            if header.size > MAX_EXTRA_BYTES:
                raise InputLimitExceeded(f"an extended header is larger than {MAX_EXTRA_BYTES} bytes")
            extras[header.kind] = body.read(header.size)
        else:
            yield _member(header, extras, body)
            extras = {}
        body.skip()
        block = _take(source, _BLOCK)
    if extras:
        raise _unusual("an extended header belongs to nothing")
    while block:
        if any(block):
            raise _unusual("it goes on after its end")
        block = source.read(_CHUNK)


def _member(header: "_Header", extras: dict[bytes, bytes], body: "_Body") -> Member:
    records = _records(extras.get(_EXTENDED, b""))
    if _records(extras.get(_GLOBAL, b"")).keys() & {"path", "linkpath", "size"}:
        raise _unusual("a name or size is set for all files")
    has_two_names = _LONG_NAME in extras and "path" in records
    if has_two_names or records.get("size", str(header.size)) != str(header.size):
        raise _unusual("it gives two names or sizes for one file")
    name = _long_text(extras[_LONG_NAME]) if _LONG_NAME in extras else records.get("path", header.name)
    has_long_link = "linkpath" in records or _LONG_LINK in extras
    is_link = header.kind in _LINKS
    is_folder = header.kind == _FOLDER or (not is_link and name.endswith("/"))
    if is_link != bool(header.link) or (has_long_link and not is_link):
        raise _unusual("a link has no target, or a file has one")
    if header.size and (is_link or is_folder):
        raise _unusual("a link or folder has content")
    return Member(_parts(name), _parts(header.name), not (is_link or is_folder), header.size, body)


def _parts(name: str) -> tuple[str, ...]:
    """npm drops the first part, even if it is a dot or empty, and only then tidies up the rest.

    From the rest it also takes a drive (`c:`) or a Windows root (`//?/x/`), on every system.
    """
    first, *parts = name.split("/")
    is_rooted = "//?/" in name or any(":" in part for part in parts)
    if not name or is_rooted or "\\" in name or ".." in (first, *parts):
        raise _unusual("it holds an unsafe path")
    return tuple(part for part in parts if part not in ("", "."))


class _Header:
    def __init__(self, block: bytes) -> None:
        # Some readers also take a sum of signed bytes, and some read past a field without an end.
        stated = re.fullmatch(rb" *([0-7]+)[\0 ]+", block[148:156])
        if stated is None or int(stated[1], 8) != sum(block[:148]) + 8 * 32 + sum(block[156:]):
            raise _unusual("a header is damaged")
        size = re.fullmatch(rb" *([0-7]*)[\0 ]*", block[124:136])
        if size is None:
            raise _unusual("a size cannot be read")
        self.size = int(size[1] or b"0", 8)
        self.kind = block[156:157]
        if self.kind not in (*_EXTRAS, *_FILES, *_LINKS, _FOLDER):
            raise _unusual("it holds an entry that npm does not write")
        numbers = [block[100:108], block[108:116], block[116:124], block[136:148]]
        is_posix = block[257:265] == b"ustar\x0000"
        if is_posix:
            numbers += [block[329:337], block[337:345]]
        prefix = block[345:500]
        if is_posix and not block[475]:  # npm keeps two times behind a short prefix
            prefix = block[345:475]
            numbers += [block[476:488], block[488:500]]
        if not all(_is_number(field) for field in numbers):
            raise _unusual("a number cannot be read")
        name, folder = _text(block[:100]), _text(prefix)
        if not name or (folder and not is_posix):
            raise _unusual("a name is missing or cannot be read")
        self.name = f"{folder}/{name}" if folder else name
        self.link = _text(block[157:257])


def _is_number(field: bytes) -> bool:
    """npm passes over a file with a binary number that it cannot read, and takes other text for no number."""
    return field[0] < 128 or (field[0] == 128 and int.from_bytes(field[1:]) < 2**53)


def _text(field: bytes) -> str:
    text, _, rest = field.partition(b"\0")
    if any(rest):
        raise _unusual("a name goes on after its end")
    # A long name is cut here, maybe inside a character. The full name comes from an extended header.
    return _plain(text.decode("utf-8", "replace"))


def _long_text(data: bytes) -> str:
    try:
        return _plain(data.removesuffix(b"\0").decode())
    except UnicodeDecodeError:
        raise _unusual("a name is not UTF-8") from None


def _plain(text: str) -> str:
    if any(character < " " or character == "\x7f" for character in text):
        raise _unusual("a name holds a control character")
    return text


def _records(data: bytes) -> dict[str, str]:
    """`length key=value` lines. npm splits at line ends and Python by length, so a value has no line end."""
    result: dict[str, str] = {}
    for line in data.removesuffix(b"\n").split(b"\n") if data else ():
        found = re.fullmatch(rb"([1-9][0-9]{0,6}) ([^=]+)=(.*)", line, re.DOTALL)
        if found is None or int(found[1]) != len(line) + 1:
            raise _unusual("an extended header cannot be read")
        key = _long_text(found[2])
        if key in result or not (key in ("path", "linkpath", "size") or _HARMLESS.fullmatch(key)):
            raise _unusual("an extended header is repeated or not known")
        result[key] = _long_text(found[3]) if key in ("path", "linkpath", "size") else ""
    return result


class _Body:
    def __init__(self, source: IO[bytes], size: int) -> None:
        self._source = source
        self._left = size + -size % _BLOCK

    def read(self, size: int) -> bytes:
        self._left -= size
        return self._exactly(size)

    def skip(self) -> None:
        while self._left:
            size = min(self._left, _CHUNK)
            self._left -= size
            self._exactly(size)

    def _exactly(self, size: int) -> bytes:
        data = _take(self._source, size)
        if len(data) != size:
            raise _unusual("it is cut off")
        return data


def _take(source: IO[bytes], size: int) -> bytes:
    """`size` bytes, or nothing at the end of the archive."""
    chunks = []
    missing = size
    while missing and (chunk := source.read(missing)):
        chunks.append(chunk)
        missing -= len(chunk)
    if missing not in (0, size):
        raise _unusual("it is cut off")
    return b"".join(chunks)


def _unusual(why: str) -> InvalidSpec:
    return InvalidSpec(f"the npm tarball cannot be read safely: {why}")
