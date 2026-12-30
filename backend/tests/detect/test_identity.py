"""Every artifact has to prove which package and version it is before anything is compared."""

import hashlib
import io
import json
import tarfile
import warnings
import zipfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from detect_helpers import fields, operation, spec

from sma import contracts as c
from sma.detect import archives, build_release, catalog
from sma.detect.catalog import PRODUCTS, find_product
from sma.detect.identity import verify_openapi, verify_tarball, verify_wheel
from sma.detect.load import load_document
from sma.errors import ArtifactIdentityError, DetectError, InputLimitExceeded, InvalidSpec

SPECS = Path(__file__).resolve().parents[3] / "fixtures" / "specs"
API = "https://api.acmepay.example/v1"
GITHUB = ("2022-11-28", "2026-03-10")
Files = Sequence[tuple[str, bytes]]

pytestmark = pytest.mark.usefixtures("no_oasdiff")


# --- Artifacts built here, so each test shows what is wrong with them ---


def metadata(name: str = "acmepay", version: str = "1.0") -> bytes:
    return (
        f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n\nVersion: 9 is only text here\n".encode()
    )


def manifest(name: Any = "acmepay", version: Any = "1.0") -> bytes:
    return json.dumps({"name": name, "version": version}).encode()


def wheel(files: Files) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive, warnings.catch_warnings():
        warnings.simplefilter("ignore")  # some tests want the same name twice
        for name, data in (("acmepay/__init__.py", b"def pay(): ...\n"), *files):
            archive.writestr(name, data)
    return buffer.getvalue()


def tarball(files: Files) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, data in (("package/index.d.ts", b"export function pay(): void;\n"), *files):
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            archive.addfile(entry, io.BytesIO(data))
    return buffer.getvalue()


def good_wheel(name: str = "acmepay", version: str = "1.0") -> bytes:
    return wheel([(f"{name}-{version}.dist-info/METADATA", metadata(name, version))])


def good_tarball(name: str = "acmepay", version: str = "1.0") -> bytes:
    return tarball([("package/package.json", manifest(name, version))])


def api(title: str = "AcmePay API", version: Any = "1.0", **rest: Any) -> bytes:
    document = spec({"/a": {"get": operation(response=fields(x={"type": "string"}))}})
    document["info"] = {"title": title, "version": version}
    return json.dumps({**document, "servers": [{"url": API}], **rest}).encode()


@dataclass(frozen=True)
class Kind:
    suffix: str
    method: str
    make: Callable[[str, str], bytes]
    name: str
    corrupted: bytes


KINDS = {
    "wheel": Kind(
        ".whl",
        "wheel_metadata",
        good_wheel,
        "acmepay",
        wheel([("acmepay-2.0.dist-info/METADATA", b"\xff\xfe\x00 not a header")]),
    ),
    "npm": Kind(
        ".tgz",
        "npm_package_json",
        good_tarball,
        "acmepay",
        tarball([("package/package.json", b'{"name": "acmepay", "version": ')]),
    ),
    "openapi": Kind(
        ".json",
        "openapi_info",
        api,
        "AcmePay API",
        json.dumps({**json.loads(api()), "info": "AcmePay API 2.0"}).encode(),
    ),
}


def write(folder: Path, suffix: str, *contents: bytes) -> list[Path]:
    paths = [folder / f"{age}{suffix}" for age in ("old", "new")]
    for path, data in zip(paths, contents, strict=True):
        path.write_bytes(data)
    return paths


def assert_nothing_saved(store: Any, *contents: bytes) -> None:
    assert not store._data, "a refused artifact must not be saved"
    assert contents


# --- The whole provider flow ---


@pytest.mark.parametrize("kind", KINDS.values(), ids=KINDS)
def test_correct_artifacts_proceed(store, tmp_path: Path, kind: Kind) -> None:  # noqa: ANN001
    old, new = kind.make(kind.name, "1.0"), kind.make(kind.name, "2.0")
    found = build_release("acmepay", "1.0", "2.0", *write(tmp_path, kind.suffix, old, new))
    for identity, data, version in ((found.from_identity, old, "1.0"), (found.to_identity, new, "2.0")):
        assert identity == c.ArtifactIdentity(
            method=kind.method,  # type: ignore[arg-type]
            name=kind.name,
            version=version,
            sha256=hashlib.sha256(data).hexdigest(),
        )
        assert store.get(identity.sha256) == data


@pytest.mark.parametrize("kind", KINDS.values(), ids=KINDS)
@pytest.mark.parametrize("problem", ["wrong version", "wrong package", "corrupted", "swapped"])
def test_any_other_artifact_is_refused_and_not_saved(
    store,  # noqa: ANN001
    tmp_path: Path,
    kind: Kind,
    problem: str,
) -> None:
    good = kind.make(kind.name, "1.0"), kind.make(kind.name, "2.0")
    contents = {
        "wrong version": (good[0], kind.make(kind.name, "2.0.1")),
        "wrong package": (good[0], kind.make("other", "2.0")),
        "corrupted": (good[0], kind.corrupted),
        "swapped": (good[1], good[0]),
    }[problem]
    with pytest.raises(ArtifactIdentityError) as caught:
        build_release("acmepay", "1.0", "2.0", *write(tmp_path, kind.suffix, *contents))
    assert caught.value.code == "artifact_identity"
    assert_nothing_saved(store, *contents)


@pytest.mark.parametrize("side", [0, 1], ids=["old", "new"])
def test_both_sides_are_checked_and_named(store, tmp_path: Path, side: int) -> None:  # noqa: ANN001
    contents = [good_wheel(version="1.0"), good_wheel(version="2.0")]
    contents[side] = good_wheel(name="other", version=("1.0", "2.0")[side])
    with pytest.raises(ArtifactIdentityError, match=f"^the {('old', 'new')[side]} file"):
        build_release("acmepay", "1.0", "2.0", *write(tmp_path, ".whl", *contents))
    assert_nothing_saved(store, *contents)


@pytest.mark.parametrize("side", [0, 1], ids=["old", "new"])
@pytest.mark.parametrize(
    ("suffix", "damaged"), [(".whl", b"not a zip"), (".tgz", b"not a tarball"), (".json", b"{")]
)
def test_a_file_that_cannot_be_opened_is_named(
    store,  # noqa: ANN001
    tmp_path: Path,
    suffix: str,
    damaged: bytes,
    side: int,
) -> None:
    kind = next(kind for kind in KINDS.values() if kind.suffix == suffix)
    contents = [kind.make(kind.name, "1.0"), kind.make(kind.name, "2.0")]
    contents[side] = damaged
    with pytest.raises(InvalidSpec, match=f"^the {('old', 'new')[side]} file cannot be used"):
        build_release("acmepay", "1.0", "2.0", *write(tmp_path, suffix, *contents))
    assert_nothing_saved(store, *contents)


def test_identity_comes_before_the_diff(store, tmp_path: Path) -> None:  # noqa: ANN001
    """The Python package in the wheel is missing, which the diff would report as InvalidSpec."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("other-2.0.dist-info/METADATA", metadata("other", "2.0"))
    contents = good_wheel(version="1.0"), buffer.getvalue()
    with pytest.raises(ArtifactIdentityError):
        build_release("acmepay", "1.0", "2.0", *write(tmp_path, ".whl", *contents))
    assert_nothing_saved(store, *contents)


@pytest.mark.usefixtures("store")
def test_identity_changes_the_release_and_every_fingerprint(tmp_path: Path) -> None:
    """The same API in files that differ in one comment: an old approval must not carry over."""

    def build(comment: str) -> c.Release:
        documents = [json.loads(api(version=version)) | {"x-note": comment} for version in ("1.0", "2.0")]
        documents[1]["paths"] = {}
        texts = [json.dumps(document).encode() for document in documents]
        return build_release("acmepay", "1.0", "2.0", *write(tmp_path, ".json", *texts))

    first, second = build("a"), build("b")
    assert first == build("a")
    assert first.id != second.id
    assert len(first.changes) == len(second.changes) > 0
    assert not {x.fingerprint for x in first.changes} & {x.fingerprint for x in second.changes}


# --- Pinned products ---


@pytest.mark.usefixtures("store")
def test_github_is_identified_by_its_hash() -> None:
    paths = [SPECS / "github" / f"{version}.excerpt.json" for version in GITHUB]
    found = build_release("github", *GITHUB, *paths)
    for identity, version, path in zip((found.from_identity, found.to_identity), GITHUB, paths, strict=True):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        assert identity.model_dump() == {
            "method": "catalog_hash",
            "name": "github-rest-api",
            "version": version,
            "sha256": digest,
        }


@pytest.mark.parametrize("problem", ["one byte more", "swapped", "unknown version"])
def test_an_unpinned_github_file_is_refused(store, tmp_path: Path, problem: str) -> None:  # noqa: ANN001
    contents = [(SPECS / "github" / f"{version}.excerpt.json").read_bytes() for version in GITHUB]
    versions = GITHUB
    if problem == "one byte more":
        contents[1] += b"\n"
    elif problem == "swapped":
        contents.reverse()
    else:
        versions = (GITHUB[0], "2026-03-11")
    with pytest.raises(ArtifactIdentityError, match="SHA-256"):
        build_release("github", *versions, *write(tmp_path, ".json", *contents))
    assert_nothing_saved(store, *contents)


def test_the_catalog_says_how_every_product_is_identified() -> None:
    assert {product.provider for product in PRODUCTS if product.identity == "pinned"} == {"github"}
    for product in PRODUCTS:
        if product.identity == "pinned":
            assert product.files, "a pinned product without pins can never be used"
            assert all(len(product.pins(item.version)) == 2 for item in product.files)
        elif product.surface == "openapi":
            assert product.title and product.base_urls
    assert find_product("github", "openapi").pins("1.1.4") == ()
    assert catalog.Product("x", "ts_sdk", "x").identity == "declared"


# --- Wheels ---


def test_wheel_name_is_normalised() -> None:
    found = verify_wheel(good_wheel("Acme.Pay_Client"), "acme-pay-client", "1.0")
    assert (found.name, found.version) == ("acme-pay-client", "1.0")


def test_a_vendored_wheel_does_not_count() -> None:
    inner = ("acmepay/_vendor/other-9.dist-info/METADATA", metadata("other", "9"))
    outer = ("acmepay-1.0.dist-info/METADATA", metadata())
    assert verify_wheel(wheel([inner, outer]), "acmepay", "1.0").name == "acmepay"
    with pytest.raises(ArtifactIdentityError, match="no top-level"):
        verify_wheel(wheel([inner]), "other", "9")


INFO = "acmepay-1.0.dist-info/METADATA"


@pytest.mark.parametrize(
    ("files", "message"),
    [
        ([], "no top-level"),
        ([("METADATA", metadata())], "no top-level"),
        ([(INFO, metadata()), ("other-1.0.dist-info/METADATA", metadata())], "more than one"),
        ([(INFO, metadata()), (INFO, metadata())], "more than one"),
        ([(INFO, metadata()), (INFO.lower(), metadata())], "more than one"),
        ([(INFO, metadata()), (f"{INFO}.", metadata())], "more than one"),
        ([(INFO.lower(), metadata())], "another name"),
        ([(INFO.replace("dist", "Dist"), metadata())], "another name"),
        ([(INFO, metadata()), ("ACMEPA~1.DIS/METADATA", metadata())], "short name"),
        ([(INFO, metadata()), (f"acmepay-1.0.data/data/lib/{INFO}", metadata())], "second .dist-info"),
        ([(INFO.replace("1.0", "2.0"), metadata())], "folder"),
        ([(INFO, b"")], "Name"),
        ([(INFO, b"Name: acmepay\n")], "Version"),
        ([(INFO, b"Version: 1.0\n")], "Name"),
        ([(INFO, b"Name: acmepay\nVersion:\n")], "Version"),
        ([(INFO, b"Name: acmepay\nName: acmepay\nVersion: 1.0\n")], "Name"),
        ([(INFO, b"Name: acmepay\nVersion: 1.0\nversion: 2.0\n")], "Version"),
        ([(INFO, b"\nName: acmepay\nVersion: 1.0\n")], "Name"),
        ([(INFO, b"Name: acmepay\n evil\nVersion: 1.0\n")], "name"),
        ([(INFO, b"Name: acmepay\nVersion: 1.0\nno header\nVersion: 2.0\n")], "cannot be read"),
        ([(INFO, b"Name: acme\xffpay\nVersion: 1.0\n")], "cannot be read"),
        ([(INFO, metadata(version="1.0.0"))], "version"),
        ([(INFO, metadata(version="v1.0"))], "version"),
    ],
)
def test_wheel_metadata_that_proves_nothing(files: Files, message: str) -> None:
    with pytest.raises(ArtifactIdentityError, match=message):
        verify_wheel(wheel(files), "acmepay", "1.0")


DATA = "acmepay-1.0.data"


@pytest.mark.parametrize(
    ("name", "message"),
    [
        (f"{DATA}/purelib/acmepay/pay.py", "over the package"),
        (f"{DATA}/platlib/acmepay/_fast.pyd", "over the package"),
        (f"{DATA}/data/Lib/site-packages/acmepay/pay.py", "over the package"),
        (f"{DATA.upper()}/purelib/acmepay/pay.pyi", "over the package"),
        (f"{DATA}/other/a.txt", "over the package"),
        (f"{DATA}/data/{INFO}", "second .dist-info"),
        ("acmepay/__INIT__.py", "same place"),
        ("acmepay/pay.py.", "another name on Windows"),
        ("acmepay/pay.py /x", "another name on Windows"),
        ("acmepay/__INIT~1.PY", "short name"),
    ],
)
def test_a_wheel_that_installs_other_code_than_we_compare(name: str, message: str) -> None:
    with pytest.raises(ArtifactIdentityError, match=message):
        verify_wheel(wheel([(INFO, metadata()), (name, b"")]), "acmepay", "1.0")


def test_a_wheel_may_bring_scripts_headers_and_data() -> None:
    names = [
        f"{DATA}/scripts/pay.py",
        f"{DATA}/headers/pay.h",
        f"{DATA}/data/share/man/pay.1",
        f"{DATA}/data/",
    ]
    files = [(INFO, metadata()), *((name, b"") for name in names)]
    assert verify_wheel(wheel(files), "acmepay", "1.0").version == "1.0"


@pytest.mark.parametrize("name", ["C:acmepay/pay.py", "acmepay/a:b.py"])
def test_a_colon_in_a_wheel_is_unsafe(name: str) -> None:
    with pytest.raises(InvalidSpec, match="unsafe path"):
        verify_wheel(wheel([(INFO, metadata()), (name, b"")]), "acmepay", "1.0")


def test_a_damaged_wheel_member() -> None:
    data = wheel([(INFO, metadata())]).replace(b"Name: acmepay", b"Name: acmepaX", 1)
    with pytest.raises(ArtifactIdentityError, match="cannot be read"):
        verify_wheel(data, "acmepay", "1.0")
    with pytest.raises(InvalidSpec):
        verify_wheel(b"not a zip", "acmepay", "1.0")


# --- npm tarballs ---


def test_the_root_folder_may_have_any_name() -> None:
    data = tarball(
        [
            ("package/package.json", manifest("@acme/pay", "1.0-rc.1")),
            ("package/node_modules/x/package.json", manifest("x", "9")),
        ]
    )
    assert verify_tarball(data, "@acme/pay", "1.0-rc.1").name == "@acme/pay"


MANIFEST = "package/package.json"


@pytest.mark.parametrize(
    ("files", "message"),
    [
        ([], "no package.json"),
        ([("package.json", manifest())], "no package.json"),
        ([("package/src/package.json", manifest())], "no package.json"),
        ([(MANIFEST, manifest()), (MANIFEST, manifest())], "more than one"),
        ([(MANIFEST, manifest()), ("other/package.json", manifest())], "more than one"),
        ([(MANIFEST, manifest()), ("package/Package.json", manifest())], "more than one"),
        ([(MANIFEST, manifest()), ("package/package.json.", manifest())], "more than one"),
        ([("package/Package.json", manifest())], "another name"),
        ([("package/package.json.", manifest())], "another name"),
        ([(MANIFEST, manifest()), ("package/PACKAG~1.JSO", manifest())], "short name"),
        ([(MANIFEST, manifest()), ("package/package.json/x", b"")], "more than one|another name"),
        ([(MANIFEST, b"[]")], "object"),
        ([(MANIFEST, b"{}")], "name"),
        ([(MANIFEST, b'{"name": "acmepay"}')], "version"),
        ([(MANIFEST, manifest(name=["acmepay"]))], "name"),
        ([(MANIFEST, manifest(version=1.0))], "version"),
        ([(MANIFEST, b'{"name": "acmepay", "version": "1.0", "version": "2.0"}')], "version"),
        ([(MANIFEST, b'{"name": "other", "name": "acmepay", "version": "1.0"}')], "name"),
        ([(MANIFEST, b"\xff\xfe")], "cannot be read"),
        ([(MANIFEST, b'{"a": ' + b"[" * 100_000)], "cannot be read"),
        ([(MANIFEST, manifest(name="AcmePay"))], "name"),
        ([(MANIFEST, manifest(version="v1.0"))], "version"),
    ],
)
def test_package_json_that_proves_nothing(files: Files, message: str) -> None:
    with pytest.raises(ArtifactIdentityError, match=message):
        verify_tarball(tarball(files), "acmepay", "1.0")


def test_package_json_that_is_a_link() -> None:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        entry = tarfile.TarInfo(MANIFEST)
        entry.type, entry.linkname = tarfile.SYMTYPE, "real.json"
        archive.addfile(entry)
    with pytest.raises(ArtifactIdentityError, match="not a plain file"):
        verify_tarball(buffer.getvalue(), "acmepay", "1.0")


def test_a_damaged_tarball() -> None:
    whole = good_tarball()
    broken = bytearray(whole)
    broken[20] ^= 0xFF
    for data in (whole[: len(whole) // 2], b"not a tarball", bytes(broken)):
        with pytest.raises(InvalidSpec):
            verify_tarball(data, "acmepay", "1.0")


# --- Limits ---


@pytest.mark.parametrize("verify", [verify_wheel, verify_tarball])
def test_metadata_is_limited_while_reading(
    monkeypatch: pytest.MonkeyPatch, verify: Callable[..., object]
) -> None:
    make = good_wheel if verify is verify_wheel else good_tarball
    monkeypatch.setattr(archives, "MAX_METADATA_BYTES", 20)
    with pytest.raises(InputLimitExceeded):
        verify(make(), "acmepay", "1.0")


def test_archives_with_too_many_files(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(archives, "MAX_ENTRIES", 1)
    for verify, data in ((verify_wheel, good_wheel()), (verify_tarball, good_tarball())):
        with pytest.raises(InputLimitExceeded):
            verify(data, "acmepay", "1.0")


def test_a_compression_bomb_in_a_tarball(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(archives, "MAX_TOTAL_BYTES", 1_000_000)
    with pytest.raises(InputLimitExceeded):
        verify_tarball(tarball([("package/zeros", bytes(5_000_000))]), "acmepay", "1.0")


# --- OpenAPI ---


def check(data: bytes, version: str = "1.0") -> object:
    return verify_openapi(load_document(data), data, "AcmePay API", version, (API,))


@pytest.mark.parametrize(
    "servers",
    [
        [{"url": API}],
        [{"url": f"{API}/"}],
        [{"url": "HTTPS://API.AcmePay.example:443/v1"}],
        [{"url": API}, {"url": f"{API}/"}],
        [],
    ],
)
def test_servers_that_fit(servers: list[dict[str, str]]) -> None:
    check(api(servers=servers))


def test_a_file_without_servers_is_accepted() -> None:
    document = json.loads(api())
    del document["servers"]
    check(json.dumps(document).encode())


@pytest.mark.parametrize(
    "servers",
    [
        [{"url": "https://api.other.example/v1"}],
        [{"url": API}, {"url": "https://api.other.example/v1"}],
        [{"url": "http://api.acmepay.example/v1"}],
        [{"url": "https://api.acmepay.example"}],
        [{"url": f"{API}/v2"}],
        [{"url": "https://api.acmepay.example@evil.example/v1"}],
        [{"url": "https://api.acmepay.example:8443/v1"}],
        [{"url": f"{API}?x=1"}],
        [{"url": f"{API}?"}],
        [{"url": f"{API}#"}],
        [{"url": f"{API}//"}],
        [{"url": f" {API}"}],
        [{"url": f"{API}\n"}],
        [{"url": API.replace("acmepay", "acme\tpay")}],
        [{"url": "https://{host}/v1"}],
        [{"url": "https://[/v1"}],
        [{"url": "/v1"}],
        [{"url": 1}],
        [{}],
        ["x"],
        {"url": API},
        None,
    ],
)
def test_servers_that_do_not_fit(servers: Any) -> None:
    with pytest.raises(ArtifactIdentityError, match="server"):
        check(api(servers=servers))


@pytest.mark.parametrize(
    "info",
    [
        None,
        [],
        {},
        {"title": "AcmePay API"},
        {"version": "1.0"},
        {"title": "AcmePay API", "version": 1.0},
        {"title": ["AcmePay API"], "version": "1.0"},
        {"title": "acmepay api", "version": "1.0"},
        {"title": "AcmePay API", "version": "1.0 "},
    ],
)
def test_info_that_proves_nothing(info: Any) -> None:
    with pytest.raises(ArtifactIdentityError):
        check(api(info=info))


@pytest.mark.parametrize(
    "text",
    [
        '{"openapi": "3.1.0", "info": {"title": "x"}, "info": {"title": "AcmePay API", "version": "1.0"}}',
        '{"openapi": "3.1.0", "info": {"title": "AcmePay API", "version": "2.0", "version": "1.0"}}',
        '{"openapi": "3.1.0", "info": {"title": "x", "title": "AcmePay API", "version": "1.0"}}',
        f'{{"openapi": "3.1.0", "info": {{"title": "AcmePay API", "version": "1.0"}}, "servers": [], '
        f'"servers": [{{"url": "{API}"}}]}}',
        f'{{"openapi": "3.1.0", "info": {{"title": "AcmePay API", "version": "1.0"}}, '
        f'"servers": [{{"url": "https://other.example", "url": "{API}"}}]}}',
        "openapi: 3.1.0\ninfo: {title: x}\ninfo: {title: AcmePay API, version: '1.0'}\n",
        "openapi: 3.1.0\ninfo:\n  title: AcmePay API\n  version: '2.0'\n  version: '1.0'\n",
    ],
)
def test_an_identity_stated_twice_is_refused(text: str) -> None:
    with pytest.raises(ArtifactIdentityError, match="more than once"):
        check(text.encode())


@pytest.mark.parametrize(
    "text",
    [
        "x-shared: &shared {description: a}\ninfo:\n  <<: *shared\n  title: AcmePay API\n  version: '1.0'\n",
        "info: {title: AcmePay API, version: '1.0'}\n<<: {x-note: a}\n",
        f"info: {{title: AcmePay API, version: '1.0'}}\nservers: [{{<<: {{url: '{API}'}}}}]\n",
    ],
)
def test_a_merge_is_refused_where_the_identity_is(text: str) -> None:
    with pytest.raises(ArtifactIdentityError, match="merges"):
        check(f"openapi: 3.1.0\n{text}".encode())


def test_a_merge_elsewhere_is_read() -> None:
    info = "openapi: 3.1.0\ninfo: {title: AcmePay API, version: '1.0'}\n"
    check(f"{info}components: {{schemas: {{A: &a {{type: object}}, B: {{<<: *a}}}}}}\n".encode())


@pytest.mark.parametrize("line_break", ["\u2028", "\u2029", "\x85"])
def test_a_line_break_that_only_some_readers_know(line_break: str) -> None:
    with pytest.raises(InvalidSpec, match="line break"):
        check(f"openapi: 3.1.0\ninfo: {{title: 'AcmePay{line_break}API', version: '1.0'}}\n".encode())
    check(api(**{"x-note": line_break}))  # JSON has no such rule
    check(json.dumps(json.loads(api()) | {"x-note": line_break}, ensure_ascii=False).encode())


@pytest.mark.parametrize("mark", ["\ufeff", "\r"], ids=["BOM", "CR"])
def test_a_mark_that_only_some_readers_skip(mark: str) -> None:
    text = "openapi: 3.1.0\ninfo: {title: AcmePay API, version: '1.0'}\n"
    with pytest.raises(InvalidSpec, match="line break or mark"):
        check(f"{text}{mark}x-note: a\n".encode())
    check(f"\ufeff{text}".encode())
    check(text.replace("\n", "\r\n").encode())


@pytest.mark.parametrize(
    "text",
    [
        "x-note: a\n? !!str {=: x-note}\n: b\n",
        "x-note: !!str {=: a, b: c}\n",
        "? !!str [a]\n: b\n",
        "? [a]\n: b\n",
    ],
)
def test_an_object_is_never_read_as_text(text: str) -> None:
    with pytest.raises(InvalidSpec):
        check(f"openapi: 3.1.0\ninfo: {{title: AcmePay API, version: '1.0'}}\n{text}".encode())


def test_two_keys_that_become_one_stop_the_diff(store, tmp_path: Path) -> None:  # noqa: ANN001
    """The first of them would be dropped without a word, and with it a change."""
    contents = [
        f"openapi: 3.1.0\ninfo: {{title: AcmePay API, version: '{version}'}}\npaths:\n  /a:\n    get:\n"
        "      responses: {200: {description: a}, '200': {description: b}}\n".encode()
        for version in ("1.0", "2.0")
    ]
    with pytest.raises(InvalidSpec, match="'200'"):
        build_release("acmepay", "1.0", "2.0", *write(tmp_path, ".yaml", *contents))
    assert_nothing_saved(store, *contents)


def test_a_name_repeated_elsewhere_is_not_an_identity_problem() -> None:
    check(api().replace(b'"type": "string"', b'"type": "string", "type": "string"'))


def test_yaml_dates_are_read_as_text() -> None:
    check(b"openapi: 3.1.0\ninfo: {title: AcmePay API, version: 2026-01-15}\n", "2026-01-15")


# --- Messages and types ---


def test_text_from_a_file_is_shown_safely() -> None:
    with pytest.raises(ArtifactIdentityError) as caught:
        verify_tarball(good_tarball("\x1b[2J" + "x" * 5000), "acmepay", "1.0")
    assert "\x1b" not in str(caught.value) and len(str(caught.value)) < 400


def test_it_is_a_detect_error() -> None:
    assert issubclass(ArtifactIdentityError, DetectError)
