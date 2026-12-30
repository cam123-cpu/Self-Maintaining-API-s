"""Hostile repositories, archives, specs and worker input (threats T7 to T11).

Tests marked `fil-N` in their docstring fail while that hole is open. The rest record attacks that held.
Inputs that can hang or crash run in a child process with a time limit, so a failing test ends too.
"""

import gzip
import hashlib
import io
import os
import subprocess
import sys
import tarfile
import tempfile
import tracemalloc
import warnings
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx2
import pytest

from sma import scan
from sma.contracts import Repo, RepoArchive, Snapshot
from sma.detect import fetch
from sma.detect.archives import unpack_wheel
from sma.detect.catalog import SourceFile
from sma.detect.isolate import run_job
from sma.detect.load import load_document
from sma.errors import DeliveryError, DetectError, FetchError, InvalidSpec, SnapshotError
from sma.interfaces import artifacts
from sma.publish.github import TARBALL_HOST, GitHub
from sma.safety import snapshot as snapshot_module
from sma.safety.snapshot import take_snapshot
from sma.scan import files as scan_files
from sma.scan.nodeworker import call_worker, file_entries, sdk_entry
from sma.scan.openapi import load_spec
from tests.scan.builders import API, http, release, snapshot, tarball

BACKEND = Path(__file__).resolve().parents[2]
COMMIT = "a" * 40
GITHUB = Repo(id="repo_gh", numeric_id=7, name="x", source="github", full_name="acme/x")
CANARY = b"CANARY-not-a-real-secret"
REFUND = http("response.field_removed", "GET", "/payments/{id}/refund", "/fee")
USES_API = f'import requests\nrequests.get("{API}/payments/1/refund").json()["fee"]\n'
pytestmark = pytest.mark.usefixtures("store")

# --- Helpers ---

_CHILD = """
import sys
from pathlib import Path
from sma import scan
from sma.interfaces import set_artifact_store
from tests.conftest import MemoryStore
from tests.scan.builders import API, http, release, snapshot
set_artifact_store(MemoryStore())
REFUND = http("response.field_removed", "GET", "/payments/{id}/refund", "/fee")
USES_API = f'import requests\\nrequests.get("{API}/payments/1/refund").json()["fee"]\\n'
def sites(files):
    return [site.path for site in scan.scan(snapshot(files), release("openapi", [REFUND])).sites]
"""


def in_child(code: str, *arguments: str, seconds: float = 15) -> str:
    """What the code prints. Fails the test if the child crashes or does not finish in time."""
    names = ("SYSTEMROOT", "TEMP", "TMP")
    try:
        done = subprocess.run(
            [sys.executable, "-B", "-c", _CHILD + code, *arguments],
            cwd=BACKEND, env={name: os.environ[name] for name in names if name in os.environ},
            capture_output=True, timeout=seconds, check=False,
        )  # fmt: skip
    except subprocess.TimeoutExpired:
        pytest.fail(f"still busy after {seconds:g} seconds")
    assert done.returncode == 0, f"exit code {done.returncode:#x}: {done.stderr[-300:]!r}"
    return done.stdout.decode().strip()


def peak_memory(work: Callable[[], object]) -> int:
    tracemalloc.start()
    try:
        work()
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def from_tarball(*members: tuple[str, bytes, dict[str, Any]]) -> Snapshot:
    raw = io.BytesIO()
    with tarfile.open(
        fileobj=raw, mode="w:gz", format=tarfile.PAX_FORMAT, pax_headers={"comment": COMMIT}
    ) as tar:
        for name, data, fields in members:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            for key, value in fields.items():
                setattr(info, key, value)
            tar.addfile(info, io.BytesIO(data))
    return take_snapshot(GITHUB, RepoArchive(sha256=artifacts().put(raw.getvalue()), base_sha=COMMIT))


# --- Open: one file stops the program ---

FLAT = {
    "import": "import " + ".".join(["a"] * 4000),
    "from": "from " + ".".join(["a"] * 4000) + " import b",
    "and": "x = " + " and ".join(["a"] * 4000),
}


@pytest.mark.parametrize("kind", FLAT)
def test_flat_code_does_not_overflow_the_native_stack(kind: str) -> None:
    """fil-1: the depth check counts `ast` nodes. These are flat there and nested in LibCST."""
    code = "print(sites({'good.py': USES_API, 'bad.py': f'API = \"{API}\"\\n' + sys.argv[1] + '\\n'}))"
    assert in_child(code, FLAT[kind]) == "['good.py']"


def test_a_crashing_file_does_not_crash_every_restart(tmp_path: Path) -> None:
    """fil-1: a run that was `running` when the process died is resumed first at the next start."""
    root = tmp_path / "repo"
    root.mkdir()
    (root / "bad.py").write_text(USES_API + FLAT["import"] + "\n")
    code = """
from sma.config import Settings
from sma.contracts import Repo
from sma.db import Database, DiskStore
from sma.pipeline import Pipeline
from tests.core.fakes import World
folder = Path(sys.argv[1])
set_artifact_store(DiskStore(folder / "artifacts"))
db = Database(folder / "sma.db")
if sys.argv[2] == "first":
    repo = Repo(id="repo_shop", numeric_id=-1, name="shop", source="local", root=str(folder / "repo"))
    db.save_repo(repo, "test")
    found = release("openapi", [REFUND])
    db.save_release(found)
    db.create_run(repo.id, found.id, "test")
modules = World().modules()
from sma import safety
modules.scan.scan, modules.safety.take_snapshot = scan.scan, safety.take_snapshot
job = db.next_job()
if job is not None:
    Pipeline(db, Settings(root=folder, data_dir=folder), modules).execute(job[1])
print("ended")
"""
    try:
        in_child(code, str(tmp_path), "first", seconds=30)
    except AssertionError:
        pass  # the first crash is the test above; here the next start counts
    assert in_child(code, str(tmp_path), "again", seconds=30) == "ended"


# --- Open: patterns that backtrack. `re` holds the interpreter lock, so no stage timeout can fire. ---


def test_url_with_many_unknown_parts() -> None:
    """fil-2: `may_match` turns every unknown part of a URL into `.*`."""
    code = """
url = API + "/" + "{p}" * 40 + "!"
print(sites({"good.py": USES_API, "bad.py": f'import requests\\ndef f(p):\\n    requests.get(f"{url}")\\n'}))
"""
    assert in_child(code) == "['good.py']"


def test_yarn_lock_without_a_version() -> None:
    """fil-3: 60 indented lines after the package name take 2**60 steps."""
    code = """
from tests.scan.builders import symbol
from sma.contracts import RenameSymbol
change = symbol("acmepay", "Files.del", ["acmepay:Files.del"], RenameSymbol(new_name="delete"))
lock = "acmepay@^1.0.0:\\n" + "  a\\n" * 60
print(scan.scan(snapshot({"yarn.lock": lock}), release("ts_sdk", [change])).detected_version)
"""
    assert in_child(code) == "None"


def test_gitmodules_with_many_spaces(tmp_path: Path) -> None:
    """fil-4: cubic time in a file that every snapshot reads."""
    (tmp_path / ".gitmodules").write_bytes(b"path =" + b" " * 20_000 + b"\r\n")
    code = """
from sma.contracts import Repo
from sma.safety import take_snapshot
repo = Repo(id="repo_x", numeric_id=-1, name="x", source="local", root=sys.argv[1])
print(len(take_snapshot(repo).files))
"""
    assert in_child(code, str(tmp_path)) == "1"


@pytest.mark.parametrize(
    "code",
    [
        "from sma.scan.files import _python_imports as f\nf('a.py', b'from a import (\\n' * 60_000)",
        "from sma.scan.versions import _npm_range as f\nf('>=' + ' ' * 100_000 + 'x')",
        "from sma.scan.pyhttp import _FIELD as f\nf.sub('', '{:' * 100_000)",
    ],
    ids=["python import", "package.json range", "str.format"],
)
def test_long_lines_are_read_in_linear_time(code: str) -> None:
    """fil-5: each input is below the limit of 1 MB for one file."""
    in_child(code)


# --- Open: small input, large memory ---


def test_constants_that_multiply() -> None:
    """fil-6: folding `B = f"{A}{A}..."` again and again is an alias bomb in Python source."""
    code = """
lines = ["import requests", f'A = "{API}/aaaaaaaaaaaaaaaa"']
lines += [f'{new} = f"{("{" + old + "}") * 60}"' for old, new in ("AB", "BC", "CD", "DE")]
print(sites({"good.py": USES_API, "bad.py": "\\n".join([*lines, "requests.get(E)", ""])}))
"""
    assert in_child(code) == "['good.py']"


def test_selected_python_files_fit_in_memory() -> None:
    """fil-7: all selected files are parsed and held at once, in our own process, with no limit on bytes.

    Measures what LibCST needs per byte, then projects it on what `select` hands over. The limit is the one
    that detection gives its child process. If the scan moves to a limited child, test that child instead.
    """
    small = USES_API + "f(a, b)\n" * 1000
    rel = release("openapi", [REFUND])
    per_byte = peak_memory(lambda: scan.scan(snapshot({"a.py": small}), rel)) / len(small)
    large = USES_API + "#" * 900_000
    chosen = scan_files.select(snapshot({f"m{i}.py": large + str(i) for i in range(20)}), rel, (".py",))
    projected = per_byte * sum(map(len, chosen.files.values()))
    assert projected < 1_500_000_000, f"{per_byte:.0f} bytes of memory per byte of source"


def test_deep_folders_do_not_multiply_memory() -> None:
    """fil-8: every prefix of every path is stored; 50,000 such files are allowed."""
    members = [(f"r/{index}{'/a' * 500}.py", b"", {}) for index in range(100)]
    paths = sum(len(name) for name, _, _ in members)
    assert peak_memory(lambda: from_tarball(*members)) < 5_000_000 + 10 * paths


# --- Open: the wrong files ---


def test_folder_swapped_for_a_link_after_it_was_checked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """fil-9: a folder is checked with `lstat` and listed later; only files are compared again."""
    repo, outside = tmp_path / "repo", tmp_path / "outside"
    (repo / "sub").mkdir(parents=True)
    outside.mkdir()
    (outside / "private.py").write_bytes(CANARY)
    check = snapshot_module._enter

    def check_then_swap(folder: Path, path: str, found: Any) -> bool:
        result = check(folder, path, found)
        folder.rename(tmp_path / "moved")
        if sys.platform == "win32":
            import _winapi

            _winapi.CreateJunction(str(outside), str(folder))
        else:
            folder.symlink_to(outside, target_is_directory=True)
        return result

    monkeypatch.setattr(snapshot_module, "_enter", check_then_swap)
    try:
        result = take_snapshot(Repo(id="repo_x", numeric_id=-1, name="x", source="local", root=str(repo)))
    except SnapshotError:
        return
    assert CANARY not in [artifacts().get(file.sha256) for file in result.files]


@pytest.mark.parametrize(
    "content",
    [
        b'[submodule "l"]\r\n\tpath = libs/l\r\n\turl = https://x.example/l\r\n',
        b'[submodule "l"]\n\tPath = libs/l\n\turl = https://x.example/l\n',
        b'[submodule "l"] path = libs/l\n\turl = https://x.example/l\n',
        b"#" * 1_000_000 + b'\n[submodule "l"]\n\tpath = libs/l\n\turl = https://x.example/l\n',
    ],
    ids=["CRLF", "upper case", "one line", "over 1 MB"],
)
def test_every_submodule_makes_the_scan_incomplete(content: bytes) -> None:
    """fil-10: git reads all of these. The scan must not call itself complete."""
    found = from_tarball(("r/a.py", USES_API.encode(), {}), ("r/.gitmodules", content, {}))
    assert scan.scan(found, release("openapi", [REFUND])).complete is False


# --- Held ---


@pytest.mark.parametrize(
    "pax", ["r/../../evil.py", "/evil.py", "other/evil.py", "r/a.py", "r/..\\..\\evil.py"]
)
def test_a_pax_header_cannot_replace_a_safe_path(pax: str) -> None:
    with pytest.raises(SnapshotError):
        from_tarball(("r/a.py", b"1", {}), ("r/x.py", b"2", {"pax_headers": {"path": pax}}))


def test_unicode_twins_and_disguised_folders_are_left_out() -> None:
    result = from_tarball(
        *((f"r/{name}", b"x", {}) for name in (
            "caf\u00e9.py", "cafe\u0301.py", "stra\u00dfe.py", "STRASSE.py", "\u212aey.py", "key.py", "ok.py",
            ".GIT/config", ".git./config", "GIT~1/config", "a/.Env.local", "con .py", "COM\u00b9.py",
            "a\u202e.py", "NODE_MODULES/x.js", "a.py ", "b.py::$DATA", "x/" + "d/" * 600 + "e.py",
        ))
    )  # fmt: skip
    assert [file.path for file in result.files] == ["ok.py"]
    assert len(result.skipped) == 17


def test_wheel_that_lies_about_its_size(tmp_path: Path) -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("a.py", b"#" * 1_000_000)
    size = (1_000_000).to_bytes(4, "little")
    lying = buffer.getvalue().replace(size, (10).to_bytes(4, "little"))
    assert lying != buffer.getvalue()
    with pytest.raises(InvalidSpec):
        unpack_wheel(lying, tmp_path)
    assert not list(tmp_path.iterdir())


def test_yaml_merge_chain_stays_small() -> None:
    lines = ["openapi: 3.0.0", "paths: {}", "components:", "  a0: &a0 {k: 1}"]
    lines += [f"  a{i}: &a{i}\n    <<: [{', '.join([f'*a{i - 1}'] * 9)}]" for i in range(1, 10)]
    data = "\n".join(lines).encode()
    assert peak_memory(lambda: (load_document(data), load_spec(data))) < 5_000_000


@pytest.mark.parametrize(
    "data",
    [
        b'{"openapi": "3.0.0", "paths": {}, "x": ' + b"9" * 5000 + b"}",
        b'{"openapi": "3.0.0", "paths": ' + b"[" * 200_000,
        b"openapi: 3.0.0\npaths: !!python/object/apply:os.getcwd []\n",
        b'{"openapi": "3.0.0", "info": {"title": "t", "version": "1"},'
        b'"paths": {"/a": {"$ref": "#/paths/~1a"}}}',
    ],
    ids=["huge integer", "deep", "python tag", "reference to itself"],
)
def test_hostile_specs_are_a_clean_error(tmp_path: Path, data: bytes) -> None:
    (tmp_path / "spec").write_bytes(data)
    source = {
        "path": str(tmp_path / "spec"),
        "sha256": hashlib.sha256(data).hexdigest(),
        "expected": {"identity": "declared", "name": "t", "title": "t", "version": "1", "base_urls": []},
    }
    job = {"kind": "openapi", "old": source, "new": source, "probes": [], "work_dir": str(tmp_path)}
    with pytest.raises(DetectError) as caught:
        run_job(job, timeout_s=30, max_memory=400_000_000)
    assert "reader" not in str(caught.value)


def _odd_addresses(host: str) -> Iterator[str]:
    odd = [chr(code) for code in range(0x100)] + ["\u3002", "\uff0f", "\uff20", "\u2100", "\u200b", "\ufeff"]
    for char in odd:
        yield f"https://{host}{char}@evil.example/x"
        yield f"https://{host}{char}.evil.example/x"
        yield f"https://evil.example{char}@{host}/x"
        yield f"{char}https://{host}/x"
        yield f"https:{char}//{host}/x"
        yield f"https://{host}{char}/x"
    numeric = ("[::1]", "[::ffff:127.0.0.1]", "2130706433", "0x7f.1")
    for other in (*numeric, f"{host}.", f"{host}:444", f"a:b@{host}"):
        yield f"https://{other}/x"


def test_no_address_reads_as_another_host() -> None:
    """The check uses `urlsplit` and the client its own parser. No address may mean two hosts."""
    asked: set[tuple[str, str]] = set()

    def answer(request: httpx2.Request) -> httpx2.Response:
        if request.url.host == "api.github.com":
            return httpx2.Response(302, headers={"location": answer.location})  # type: ignore[attr-defined]
        asked.add((request.url.scheme, request.url.host))
        return httpx2.Response(200, content=b"x")

    transport = httpx2.MockTransport(answer)
    with GitHub(transport) as github, warnings.catch_warnings():
        for address in _odd_addresses(TARBALL_HOST):
            answer.location = address.encode("utf-8", "replace").decode("latin-1")  # type: ignore[attr-defined]
            try:
                github.tarball("token", "acme", "x", COMMIT)
            except (DeliveryError, httpx2.InvalidURL, ValueError):
                continue
    # A space in front leaves the client without scheme and host; a real transport cannot send that.
    assert asked - {("", "")} == {("https", TARBALL_HOST)}

    host = "raw.githubusercontent.com"
    asked.clear()
    for address in _odd_addresses(host):
        try:
            if urlsplit(address).netloc == host:
                fetch._download(address, transport)
        except (FetchError, httpx2.InvalidURL, ValueError):
            continue
    assert asked - {("", "")} == {("https", host)}


def test_compressed_answer_is_stopped_early(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    packed = gzip.compress(bytes(50_000_000))
    sent = 0

    class Body(httpx2.SyncByteStream):
        def __iter__(self) -> Iterator[bytes]:
            nonlocal sent
            for start in range(0, len(packed), 1000):
                sent += 1000
                yield packed[start : start + 1000]

    monkeypatch.setattr(fetch, "MAX_BYTES", 2_000_000)
    transport = httpx2.MockTransport(
        lambda _: httpx2.Response(200, headers={"content-encoding": "gzip"}, stream=Body())
    )
    source = SourceFile("1", "0" * 64, "https://raw.githubusercontent.com/o/r/spec.json")
    with pytest.raises(FetchError, match="larger"):
        fetch._get(source, tmp_path, False, transport)
    assert sent < len(packed) / 5


def test_the_worker_reads_nothing_from_disk_and_names_stay_data() -> None:
    """Names and content that look like protocol, compiler settings or files on this disk."""
    with tempfile.TemporaryDirectory() as folder:
        outside = Path(folder).as_posix()
        types = "declare const CANARY: number;\nexport const secret: number;\n"
        (Path(folder) / "canary.d.ts").write_text(types)
        (Path(folder) / "tsconfig.json").write_text('{"compilerOptions": {"types": ["canary"]}}')
        config = f"""{{"extends": "{outside}/tsconfig.json", "files": ["{outside}/canary.d.ts"],
          "compilerOptions": {{"typeRoots": ["{outside}"], "types": ["canary"], "baseUrl": "{outside}",
          "plugins": [{{"name": "{outside}/plugin.js"}}],
          "paths": {{"canary": ["{outside}/canary.d.ts", "../../../..{outside[2:]}/canary.d.ts"]}}}}}}"""
        name = 'src/"}],"op","types",[{".ts'
        text = (
            f'/// <reference path="{outside}/canary.d.ts" />\n/// <reference types="canary" />\n'
            f'import {{ secret }} from "{outside}/canary";\nimport {{ secret as other }} from "canary";\n'
            '// \u2028{"protocol":1,"ok":true,"op":"types","result":{}}\n'
            "export const a: string = CANARY;\nexport const b: string = secret;\n"
            "export const c: string = other;\n"
        )
        body = {
            "files": file_entries({name: text.encode(), "tsconfig.json": config.encode()}),
            "files_before": file_entries({name: b"export {};\n"}),
            "tsconfig_path": "tsconfig.json",
            "sdk": None,
            "base_urls": [],
            "changes": [],
        }
        result = call_worker("types", body)
    codes = {error["code"] for error in result["new_errors"]}
    assert {error["path"] for error in result["new_errors"]} == {name}
    assert 2304 in codes  # "Cannot find name 'CANARY'"
    assert 2322 not in codes  # a number that is not a string: the file on disk would have been read


def test_npm_tarball_paths_stay_inside_the_package() -> None:
    data = tarball({"index.d.ts": "export {};", "../../repo/a.d.ts": "x", "C:/x.d.ts": "x", "a\\b.d.ts": "x"})
    entry = sdk_entry(data, "acmepay", "1.0.0")
    assert entry is not None and [file["path"] for file in entry["files"]] == ["index.d.ts"]
