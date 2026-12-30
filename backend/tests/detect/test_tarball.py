"""The strict tar reader: what npm and other tools write is read, and what they read differently is refused.

What npm 11 makes of the refused archives was measured by hand: most of them give another package.json there.
"""

import gzip
import io
import json
import tarfile
from collections.abc import Callable

import pytest

from sma.detect import tarball
from sma.detect.archives import read_declarations
from sma.detect.identity import verify_tarball
from sma.errors import DetectError, InputLimitExceeded, InvalidSpec

MANIFEST = "package/package.json"
END = bytes(1024)
LONG = f"package/{'a' * 90}/{'b' * 80}/index.d.ts"
Edit = Callable[[bytearray], None]


def manifest(version: str = "1.0") -> bytes:
    return json.dumps({"name": "acmepay", "version": version}).encode()


def member(name: str, data: bytes = b"", kind: bytes = b"0", edit: Edit | None = None) -> bytes:
    """One header and its content. `edit` changes the header before its checksum is made."""
    entry = tarfile.TarInfo(name)
    entry.size, entry.type = len(data), kind
    header = bytearray(entry.tobuf(tarfile.USTAR_FORMAT))
    if edit is not None:
        edit(header)
        header[148:156] = b" " * 8
        header[148:156] = b"%06o\0 " % sum(header)
    return bytes(header) + data + bytes(-len(data) % 512)


def record(key: str, value: str) -> bytes:
    rest = f" {key}={value}\n".encode()
    length = len(rest)
    while len(str(length)) + len(rest) != length:
        length = len(str(length)) + len(rest)
    return str(length).encode() + rest


def put(at: int, value: bytes) -> Edit:
    def edit(header: bytearray) -> None:
        header[at : at + len(value)] = value

    return edit


def check(blocks: bytes) -> None:
    verify_tarball(gzip.compress(blocks), "acmepay", "1.0")


GOOD = member(MANIFEST, manifest())


@pytest.mark.parametrize("form", [tarfile.USTAR_FORMAT, tarfile.GNU_FORMAT, tarfile.PAX_FORMAT])
def test_every_usual_format_is_read(form: int) -> None:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz", format=form) as archive:
        for name, data in ((MANIFEST, manifest()), (LONG, b"export {};"), ("package/\u00e9.d.ts", b"x")):
            entry = tarfile.TarInfo(name)
            entry.size, entry.mtime = len(data), 1_700_000_000
            archive.addfile(entry, io.BytesIO(data))
        folder = tarfile.TarInfo("package/types")
        folder.type = tarfile.DIRTYPE
        archive.addfile(folder)
    verify_tarball(buffer.getvalue(), "acmepay", "1.0")
    found = read_declarations(buffer.getvalue())
    assert found == {LONG.partition("/")[2]: "export {};", "\u00e9.d.ts": "x"}


@pytest.mark.parametrize(
    "blocks",
    [
        GOOD,  # some tools write no end
        GOOD + END,
        GOOD + bytes(10240),
        GOOD + bytes(700),
        member("x", record("comment", "a"), b"g") + GOOD + END,
        member("x", record("mtime", "1.5") + record("SCHILY.dev", "7"), b"x") + GOOD + END,
        member("x", record("size", str(len(manifest()))), b"x") + GOOD + END,
        GOOD + member("package/link", b"", b"2", put(157, b"target")) + END,
        GOOD + member("package/what?/a.js") + member("package//x/y/package.json", manifest("9.9.9")) + END,
        member(MANIFEST, manifest(), b"\0") + END,
        # npm keeps two times behind a short prefix
        member(MANIFEST, manifest(), edit=put(476, b"14371573614\x0014371573614\0")) + END,
        member(MANIFEST, manifest(), edit=put(108, b"\x80\0\0\0\0\0\x01\0")) + END,
    ],
)
def test_harmless_differences_are_accepted(blocks: bytes) -> None:
    check(blocks)


HIDDEN = member(MANIFEST, manifest("9.9.9"))


@pytest.mark.parametrize(
    "blocks",
    [
        GOOD + bytes(512) + HIDDEN,
        GOOD[:-1],
        GOOD[:512],
        GOOD + HIDDEN[:300],
        GOOD + member("x", record("size", "1"), b"x") + HIDDEN,
        GOOD + member("x", record("size", "0"), b"g") + HIDDEN,
        GOOD + member("x", record("path", "package/a"), b"x"),
        GOOD + member("x", record("path", "package/a"), b"x") * 2 + HIDDEN,
        GOOD + member("x", record("path", "a/a"), b"x") + member("x", b"a/b\0", b"L") + HIDDEN,
        GOOD + member("x", record("path", "a/a") + record("path", "a/b"), b"x") + HIDDEN,
        GOOD + member("x", record("type", "SymbolicLink"), b"x") + HIDDEN,
        GOOD + member("x", record("hdrcharset", "BINARY"), b"x") + HIDDEN,
        GOOD + member("x", record("linkpath", "a"), b"x") + HIDDEN,
        # npm takes the second line for a record of its own
        GOOD + member("x", record("comment", f"a\n{record('path', 'package/a').decode()}"), b"x") + HIDDEN,
        GOOD + member("x", b"5 path=package/a\n", b"x") + HIDDEN,
        # npm cannot read a character that is split over two chunks, and falls back to the short name
        GOOD + member("x", record("path", "package/a" + "\u00e9" * 60_000), b"x") + HIDDEN,
        GOOD + member("x", record("path", "package/\\package.json"), b"x") + member("package/a"),
        GOOD + member("package/a\nb"),
        # npm takes away a drive and a Windows root, on every system
        GOOD + member("package/c:package.json", manifest("9.9.9")),
        GOOD + member("package///?/x/package.json", manifest("9.9.9")),
        GOOD + member("package/////?/x/package.json", manifest("9.9.9")),
        GOOD + member("x", record("path", "package/c:package.json"), b"x") + member("package/a"),
        GOOD + member("package/../package.json", manifest("9.9.9")),
        GOOD + member("package/a", b"", b"7"),
        GOOD + member("package/a", b"", b"S"),
        GOOD + member("package/a", b"", b"3"),
        GOOD + member("package/a", b"x" * 9, b"5"),
        GOOD + member("package/a/", b"x" * 9),
        GOOD + member("package/a", b"", b"2"),
        # npm passes over these four headers
        member(MANIFEST, manifest(), edit=put(157, b"target")) + HIDDEN,
        member(MANIFEST, manifest(), edit=put(100, b"\x90")) + HIDDEN,
        member(MANIFEST, manifest(), edit=put(136, b"\x80" + b"\xff" * 11)) + HIDDEN,
        member("", manifest()) + GOOD,
        member(MANIFEST, manifest(), edit=put(90, b"x")) + END,
        GOOD + member("a", edit=lambda header: header.__setitem__(slice(257, 351), bytes(88) + b"prefix")),
        member(MANIFEST, manifest(), edit=put(124, b"0x000000045")) + END,
        member(MANIFEST, manifest(), edit=put(124, b"\x80" + bytes(10) + b"\x25")) + END,
    ],
)
def test_what_readers_disagree_about_is_refused(blocks: bytes) -> None:
    if len(blocks) % 512 == 0:
        blocks += END
    with pytest.raises(DetectError):
        check(blocks)


def test_a_checksum_of_signed_bytes_is_refused() -> None:
    """`tarfile` accepts it and npm passes over the file."""
    header = bytearray(member("package/\u00e9", b""))
    header[148:156] = b" " * 8
    header[148:156] = b"%06o\0 " % sum(byte - 256 * (byte > 127) for byte in header)
    assert tarfile.TarInfo.frombuf(bytes(header), "utf-8", "strict").name == "package/\u00e9"
    with pytest.raises(InvalidSpec, match="damaged"):
        check(GOOD + bytes(header) + END)


def test_an_extended_header_is_limited(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tarball, "MAX_EXTRA_BYTES", 100)
    with pytest.raises(InputLimitExceeded):
        check(member("x", record("comment", "a" * 200), b"x") + GOOD + END)


def test_a_tarball_cut_inside_its_gzip_data() -> None:
    """The content of a file is read by the caller, so the error has to come from there too."""
    whole = gzip.compress(member(MANIFEST, manifest()) + END, 0)
    for size in range(10, len(whole)):
        with pytest.raises(DetectError):
            verify_tarball(whole[:size], "acmepay", "1.0")
