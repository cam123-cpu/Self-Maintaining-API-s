"""Attacks on the proof of identity (P0-1): a file that we take for one release and other tools for another.

Tests marked `idn-N` in their docstring fail while that hole is open. The rest record attacks that held.
What npm, pip and a YAML 1.2 parser make of the same bytes was measured by hand and is noted at each test.
"""

import dataclasses
import gzip
import hashlib
import io
import json
import struct
import sys
import tarfile
import tracemalloc
import warnings
import zipfile
import zlib
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from sma.contracts import Release
from sma.detect import build_release, catalog
from sma.detect import release as release_module
from sma.detect.identity import verify_openapi, verify_tarball, verify_wheel
from sma.detect.load import load_document
from sma.errors import ArtifactIdentityError, DetectError, InputLimitExceeded
from tests.conftest import MemoryStore

API = "https://api.acmepay.example/v1"
GITHUB = ("2022-11-28", "2026-03-10")
SPECS = Path(__file__).resolve().parents[3] / "fixtures" / "specs"


@pytest.fixture(autouse=True)
def _no_oasdiff(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(release_module, "_oasdiff_command", lambda: ["sma-no-such-program"])


# --- npm tarballs, block by block, because `tarfile` would not write most of these ---

ROOT_MANIFEST = "package/package.json"
ZEROS = bytes(512)
END = ZEROS * 2


def padded(data: bytes) -> bytes:
    return data + bytes(-len(data) % 512)


def header(name: str, size: int = 0, kind: bytes = tarfile.REGTYPE) -> bytes:
    entry = tarfile.TarInfo(name)
    entry.size, entry.type = size, kind
    return entry.tobuf(tarfile.USTAR_FORMAT)


def member(name: str, data: bytes = b"", kind: bytes = tarfile.REGTYPE) -> bytes:
    return header(name, len(data), kind) + padded(data)


def pax(kind: bytes, key: str, value: str) -> bytes:
    rest = f" {key}={value}\n".encode()
    length = len(rest) + 2  # every record here is 10 to 99 bytes long
    assert 10 <= length <= 99
    return member("PaxHeader", str(length).encode() + rest, kind)


def patched(block: bytes, at: int, value: bytes) -> bytes:
    """A header with other bytes in one field and a checksum that fits again."""
    changed = bytearray(block)
    changed[at : at + len(value)] = value
    changed[148:156] = b" " * 8
    changed[148:156] = b"%06o\0 " % sum(changed)
    return bytes(changed)


def manifest(version: str) -> bytes:
    return json.dumps({"name": "acmepay", "version": version}).encode()


ASKED = member(ROOT_MANIFEST, manifest("1.0"))
OTHER = member(ROOT_MANIFEST, manifest("9.9.9"))
RENAMED = member("package/z", manifest("9.9.9"))
# Python reads what follows a link as the next header. npm skips as many bytes as the link says it has.
_IN_LINK = ASKED + header("package/filler", len(OTHER))
_TARGET = patched(header("package/link", kind=tarfile.SYMTYPE), 157, b"x")
LINK = patched(_TARGET, 124, b"%011o\0" % len(_IN_LINK))
# A GNU header has no name prefix, but Python reads one from it.
_GNU = patched(patched(OTHER[:512], 257, b"ustar  \0"), 345, b"hidden")

SPLIT_TARBALLS: Mapping[str, bytes] = {
    "after one zero block": ASKED + ZEROS + OTHER,
    "after a damaged header": ASKED + b"garbage!" * 64 + OTHER,
    "root folder is a dot": ASKED + member("./package.json", manifest("9.9.9")),
    "only dots": member("./package.json", manifest("9.9.9")) + member(f"./{ROOT_MANIFEST}", manifest("1.0")),
    "global path": ASKED + pax(b"g", "path", "package/x.txt") + OTHER,
    "sparse name": ASKED + pax(b"x", "GNU.sparse.name", "package/x.txt") + OTHER,
    "nul in a pax path": ASKED + pax(b"x", "path", f"{ROOT_MANIFEST}\0x") + RENAMED,
    "old gnu long name": ASKED + member("x", ROOT_MANIFEST.encode() + b"\0", b"N") + RENAMED,
    "prefix in a gnu header": ASKED + _GNU + OTHER[512:],
    "link with a body": LINK + _IN_LINK + OTHER,
}


@pytest.mark.parametrize("blocks", SPLIT_TARBALLS.values(), ids=SPLIT_TARBALLS)
def test_idn_1_npm_reads_another_package_json(blocks: bytes) -> None:
    """idn-1. For each of these npm 11.20.0 (pacote 21.5.1) says acmepay 9.9.9, and we say 1.0."""
    with pytest.raises(DetectError):
        verify_tarball(gzip.compress(blocks + END), "acmepay", "1.0")


def test_idn_1_a_backslash_is_a_folder_for_npm_on_windows() -> None:
    """idn-1. npm on Windows says 9.9.9. Refuse it everywhere, because the customer may use Windows."""
    blocks = ASKED + member("package\\package.json", manifest("9.9.9")) + END
    with pytest.raises(DetectError):
        verify_tarball(gzip.compress(blocks), "acmepay", "1.0")


def test_idn_1_the_whole_flow_saves_the_wrong_tarball(store: MemoryStore, tmp_path: Path) -> None:
    """idn-1, through `build_release`: the new file is 9.9.9 for npm, and becomes a proved 2.0 here."""
    old = tmp_path / "old.tgz"
    old.write_bytes(gzip.compress(ASKED + END))
    new = tmp_path / "new.tgz"
    new.write_bytes(gzip.compress(member(ROOT_MANIFEST, manifest("2.0")) + ZEROS + OTHER + END))
    with pytest.raises(DetectError):
        build_release("acmepay", "1.0", "2.0", old, new)
    assert not store._data


@pytest.mark.parametrize("name", ["package//package.json", "/package.json", "package/./package.json"])
def test_held_other_spellings_of_the_same_place_are_counted(name: str) -> None:
    with pytest.raises(ArtifactIdentityError, match="more than one"):
        verify_tarball(gzip.compress(ASKED + member(name, manifest("9.9.9")) + END), "acmepay", "1.0")


def test_held_a_second_gzip_member_is_read_too() -> None:
    with pytest.raises(ArtifactIdentityError, match="more than one"):
        verify_tarball(gzip.compress(ASKED) + gzip.compress(OTHER + END), "acmepay", "1.0")


# --- OpenAPI ---

INFO = "{title: AcmePay API, version: '1.0'}"
PATHS = "paths:\n  /a:\n    get: {responses: {'200': {description: ok}}}\n"


def check(text: str) -> None:
    data = text.encode()
    verify_openapi(load_document(data), data, "AcmePay API", "1.0", (API,))


@pytest.mark.parametrize("line_break", ["\u2028", "\u2029", "\x85"], ids=["LS", "PS", "NEL"])
def test_idn_2_a_line_break_only_in_yaml_1_1(line_break: str) -> None:
    """idn-2. A YAML 1.2 parser (npm `yaml`) sees a comment there, and says: Other 9.9.9."""
    hidden = f"#{line_break}  {INFO}{line_break}x-note: |"
    with pytest.raises(DetectError):
        check(f"openapi: 3.0.3\ninfo: {hidden}\n  title: Other\n  version: '9.9.9'\n{PATHS}")


@pytest.mark.parametrize(
    "text",
    [
        "info:\n  title: AcmePay API\n  <<: {version: '9.9.9', version: '1.0'}\n",
        "info:\n  title: AcmePay API\n  <<: {version: '9.9.9'}\n  <<: {version: '1.0'}\n",
        f"<<: {{info: {{title: Other, version: '9.9.9'}}, info: {INFO}}}\n",
        f"info: {INFO}\n<<: {{servers: [{{url: 'https://other.example'}}], servers: [{{url: '{API}'}}]}}\n",
    ],
    ids=["version", "two merges", "info", "servers"],
)
def test_idn_3_an_identity_stated_twice_behind_a_merge_key(text: str) -> None:
    """idn-3. The same repetition without `<<` is refused. oasdiff and npm `yaml` refuse these files."""
    with pytest.raises(ArtifactIdentityError):
        check(f"openapi: 3.0.3\n{text}{PATHS}")


@pytest.mark.parametrize(
    "info", ["{version: '1.0'}", "{title: '', version: '1.0'}", "{title: 7, version: '1.0'}"]
)
def test_idn_4_a_title_from_another_place_in_the_file(info: str) -> None:
    """idn-4. Titles are kept by `id()`. `200` and `'200'` become one key, the first object is freed, and
    `info` gets its address and with it its title."""
    paths = "paths:\n  200: {title: AcmePay API}\n  '200': {}\n"
    with pytest.raises(ArtifactIdentityError, match="title"):
        check(f"openapi: 3.0.3\n{paths}info: {info}\n")


# --- Which bytes the identity belongs to ---

FAKE_OASDIFF = """
import json, sys
found = [{"id": "x", "text": "from the swapped file", "level": 3, "operation": "get", "path": "/swapped"}]
print(json.dumps(found if "swapped" in open(sys.argv[3], encoding="utf-8").read() else []))
"""


def api(version: str, **rest: Any) -> bytes:
    paths = {"/a": {"get": {"responses": {"200": {"description": "ok"}}}}}
    info = {"title": "AcmePay API", "version": version}
    return json.dumps({"openapi": "3.0.3", "info": info, "paths": paths, **rest}).encode()


def write(folder: Path, suffix: str, old: bytes, new: bytes) -> tuple[Path, Path]:
    paths = folder / f"old{suffix}", folder / f"new{suffix}"
    for path, data in zip(paths, (old, new), strict=True):
        path.write_bytes(data)
    return paths


@pytest.mark.usefixtures("store")
def test_idn_5_oasdiff_reads_a_file_nobody_checked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """idn-5. oasdiff opens the caller's paths again after the check, and its findings enter the release."""
    program = tmp_path / "oasdiff.py"
    program.write_text(FAKE_OASDIFF, encoding="utf-8")
    monkeypatch.setattr(release_module, "_oasdiff_command", lambda: [sys.executable, "-I", str(program)])
    old, new = write(tmp_path, ".json", api("1.0"), api("2.0"))
    run_job = release_module.run_job

    def swap_after_the_check(job: dict[str, Any]) -> dict[str, Any]:
        reply = run_job(job)
        new.write_bytes(api("9.9.9", **{"x-note": "swapped"}))
        return reply

    monkeypatch.setattr(release_module, "run_job", swap_after_the_check)
    try:
        found = build_release("acmepay", "1.0", "2.0", old, new)
    except DetectError:
        return  # noticing the swap is as good
    assert "/swapped" not in [change.location.path for change in found.changes]


def test_held_a_swap_before_the_child_reads(
    store: MemoryStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old, new = write(tmp_path, ".json", api("1.0"), api("2.0"))
    run_job = release_module.run_job

    def swap_first(job: dict[str, Any]) -> dict[str, Any]:
        new.write_bytes(api("2.0", **{"x-note": "swapped"}))
        return run_job(job)

    monkeypatch.setattr(release_module, "run_job", swap_first)
    with pytest.raises(DetectError, match="changed while"):
        build_release("acmepay", "1.0", "2.0", old, new)
    assert not store._data


@pytest.mark.usefixtures("store")
def test_idn_6_a_full_file_against_an_excerpt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """idn-6. Both files are pinned, but the excerpt leaves most of the API out. With GitHub's real full file
    of 2022-11-28 the release says that 1302 operations were removed. Small stand-ins are pinned here."""
    contents = []
    for version in GITHUB:
        document = json.loads((SPECS / "github" / f"{version}.excerpt.json").read_bytes())
        document["paths"]["/only-in-the-full-file"] = {"get": {"responses": {"200": {"description": "ok"}}}}
        contents.append(json.dumps(document).encode())
    files = tuple(
        catalog.SourceFile(version, hashlib.sha256(data).hexdigest())
        for version, data in zip(GITHUB, contents, strict=True)
    )
    product = dataclasses.replace(catalog.find_product("github", "openapi"), files=files)
    monkeypatch.setattr(release_module, "find_product", lambda *_: product)
    full, _ = write(tmp_path, ".json", *contents)
    with pytest.raises(DetectError):
        build_release("github", *GITHUB, full, SPECS / "github" / f"{GITHUB[1]}.excerpt.json")


# --- Wheels ---

METADATA = "acmepay-1.0.dist-info/METADATA"


def metadata(version: str) -> bytes:
    return f"Metadata-Version: 2.1\nName: acmepay\nVersion: {version}\n\n".encode()


def wheel(
    files: Sequence[tuple[str | zipfile.ZipInfo, bytes]], compression: int = zipfile.ZIP_STORED
) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression) as archive, warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for name, data in (("acmepay/__init__.py", b"def pay(): ...\n"), *files):
            archive.writestr(name, data)
    return buffer.getvalue()


@pytest.mark.parametrize(
    "files",
    [
        [(METADATA, metadata("1.0")), ("acmepay-9.9.9.dist-info/WHEEL", b"Wheel-Version: 1.0\n")],
        [("other-9.9.9.dist-info/METADATA", metadata("1.0"))],
        [(f"./{METADATA}", metadata("1.0"))],
    ],
    ids=["two dist-info folders", "folder of another package", "dot folder"],
)
def test_idn_7_a_wheel_that_pip_refuses(files: Sequence[tuple[str, bytes]]) -> None:
    """idn-7. pip 26.2.2 refuses all three: more than one folder, wrong folder name, no metadata found."""
    with pytest.raises(DetectError):
        verify_wheel(wheel(files), "acmepay", "1.0")


@pytest.mark.parametrize("folder", ["acmepay-1.0.data/purelib", "acmepay-1.0.data/platlib", "x/.."])
def test_idn_7_a_second_metadata_that_pip_installs_over_the_first(folder: str) -> None:
    """idn-7. pip writes these after the first one, to the same place. Read in pip's source, not run."""
    files = [(METADATA, metadata("1.0")), (f"{folder}/{METADATA}", metadata("9.9.9"))]
    with pytest.raises(DetectError):
        verify_wheel(wheel(files), "acmepay", "1.0")


@pytest.mark.parametrize("compression", [zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA])
def test_held_a_metadata_bomb_is_not_unpacked(compression: int) -> None:
    data = wheel([(METADATA, bytes(60_000_000))], compression)
    tracemalloc.start()
    try:
        with pytest.raises(InputLimitExceeded):
            verify_wheel(data, "acmepay", "1.0")
        assert tracemalloc.get_traced_memory()[1] < 20_000_000
    finally:
        tracemalloc.stop()


def test_held_text_that_only_looks_like_a_new_header() -> None:
    """Python's header parser, which pip uses too, does not break a line at these characters."""
    for character in ("\x85", "\x0b", "\x0c", "\x1c", "\u2028"):
        text = f"Name: acmepay\nVersion: 1.0\nSummary: a{character}Version: 9.9.9\n".encode()
        verify_wheel(wheel([(METADATA, text)]), "acmepay", "1.0")


# --- Identity and fingerprint ---


@pytest.mark.usefixtures("store")
def test_held_no_field_of_an_identity_can_change_alone(tmp_path: Path) -> None:
    old, new = write(tmp_path, ".json", api("1.0"), api("2.0", paths={}))
    good = build_release("acmepay", "1.0", "2.0", old, new).model_dump()
    assert good["changes"]
    for side in ("from_identity", "to_identity"):
        for field, value in (
            ("name", "Other"),
            ("version", "3"),
            ("sha256", "0" * 64),
            ("method", "catalog_hash"),
        ):
            with pytest.raises(ValueError, match="identity|same package"):
                Release.model_validate(good | {side: good[side] | {field: value}})
    both = {side: good[side] | {"method": "catalog_hash"} for side in ("from_identity", "to_identity")}
    with pytest.raises(ValueError, match="id does not match"):
        Release.model_validate(good | both)


# --- Second round: names that the installer changes after we have looked at them ---


@pytest.mark.parametrize(
    "name",
    [
        "package/c:package.json",
        "package/C:/package.json",
        "package/c:d:package.json",
        "package///?/c:/package.json",
    ],
)
def test_idn_8_npm_drops_a_drive_letter(name: str) -> None:
    """idn-8. npm removes a drive from a path on every system, and only after it has dropped the first folder.
    npm 11 (pacote) says acmepay 9.9.9 for each of these, and we say 1.0."""
    with pytest.raises(DetectError):
        verify_tarball(gzip.compress(ASKED + member(name, manifest("9.9.9")) + END), "acmepay", "1.0")


def with_unicode_path(name: str, shown: str) -> zipfile.ZipInfo:
    """An entry called `name`, with the extra field 0x7075 that gives it another name in Python 3.13."""
    entry = zipfile.ZipInfo(name)
    body = b"\x01" + struct.pack("<L", zlib.crc32(name.encode())) + shown.encode()
    entry.extra = struct.pack("<HH", 0x7075, len(body)) + body
    return entry


def test_idn_9_a_wheel_entry_with_a_second_name() -> None:
    """idn-9. We count by `orig_filename`. pip 26.2.2 looks up `filename`, where the last one wins: 9.9.9."""
    hidden = with_unicode_path("acmepay/note.txt", METADATA)
    data = wheel([(METADATA, metadata("1.0")), (hidden, metadata("9.9.9"))])
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert b"9.9.9" in archive.read(METADATA)  # what pip does
    with pytest.raises(DetectError):
        verify_wheel(data, "acmepay", "1.0")


@pytest.mark.parametrize(
    "name",
    [
        f"a:b.data/purelib/{METADATA}",
        f"acmepay-1.0.data/purelib/C:{METADATA}",
        "acmepay-1.0.data/purelib/ACMEPA~1.DIS/METADATA",
        "ACMEPA~1.DIS./METADATA",
    ],
    ids=["colon before .data", "drive below .data", "short name below .data", "short name with a dot"],
)
def test_idn_10_other_ways_to_install_over_the_metadata(name: str) -> None:
    """idn-10. By pip's rules for paths each of these lands on the first METADATA: the first one on every
    system, the others on Windows. Tried with the same file operations, not by running pip install."""
    with pytest.raises(DetectError):
        verify_wheel(wheel([(METADATA, metadata("1.0")), (name, metadata("9.9.9"))]), "acmepay", "1.0")


@pytest.mark.parametrize(
    "text",
    [
        f"info: {{title: Other, version: '9.9.9'}}\n? !!str {{=: info}}\n: {INFO}\n",
        "info:\n  title: AcmePay API\n  version: '9.9.9'\n  ? !!str {=: version}\n  : '1.0'\n",
    ],
    ids=["info", "version"],
)
def test_idn_11_a_key_that_is_an_object(text: str) -> None:
    """idn-11. PyYAML turns `!!str {=: info}` into the key `info`, and the count of repeated keys passes over
    it. npm `yaml` says 9.9.9. oasdiff refuses the file, which is only a note in our release."""
    with pytest.raises(DetectError):
        check(f"openapi: 3.0.3\n{text}{PATHS}")


@pytest.mark.parametrize(
    "info",
    [
        f"info: #\r  {INFO}\rx-note: |\n  title: Other\n  version: '9.9.9'\n",
        "info:\n\ufeff#x: |\n  title: AcmePay API\n  version: '1.0'\n",
    ],
    ids=["CR", "BOM"],
)
def test_idn_12_more_characters_that_only_some_yaml_readers_know(info: str) -> None:
    """idn-12. Like idn-2. npm `yaml` ends no line at a lone CR and says: Other 9.9.9. PyYAML skips a BOM at
    the start of every line, so it sees a comment where npm `yaml` sees a key, and there `info` is empty."""
    with pytest.raises(DetectError):
        check(f"openapi: 3.0.3\n{info}{PATHS}")


@pytest.mark.parametrize("end", ["?", "#"])
def test_idn_13_a_server_whose_paths_go_nowhere(end: str) -> None:
    """idn-13. A path put behind it becomes a query or a fragment, so this is not the catalog's address."""
    servers = f"servers: [{{url: '{API}{end}'}}]\n"
    with pytest.raises(ArtifactIdentityError, match="server"):
        check(f"openapi: 3.0.3\ninfo: {INFO}\n{servers}{PATHS}")


@pytest.mark.usefixtures("store")
def test_idn_14_pip_installs_other_code_than_we_compare(tmp_path: Path) -> None:
    """idn-14. pip puts `*.data/purelib` over the package. `pay` is gone there, and we report no change."""

    def release(version: str, *more: tuple[str, bytes]) -> bytes:
        return wheel([(METADATA.replace("1.0", version), metadata(version)), *more])

    code = ("acmepay-2.0.data/purelib/acmepay/__init__.py", b"def charge(): ...\n")
    old, new = write(tmp_path, ".whl", release("1.0"), release("2.0", code))
    try:
        found = build_release("acmepay", "1.0", "2.0", old, new)
    except DetectError:
        return  # refusing such a wheel is as good
    assert found.changes


@pytest.mark.parametrize(
    "name", ["package/pac\u212aage.json", "package/package.j\u017fon", "c:/package.json"]
)
def test_held_letters_that_only_look_different(name: str) -> None:
    with pytest.raises(ArtifactIdentityError, match="more than one"):
        verify_tarball(gzip.compress(ASKED + member(name, manifest("9.9.9")) + END), "acmepay", "1.0")
