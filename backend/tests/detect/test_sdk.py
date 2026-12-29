"""SDK archives: what the Python differ reports, what the TypeScript check finds, and unsafe archives."""

import gzip
import io
import tarfile
import zipfile
from pathlib import Path

import pytest

from sma.detect import archives
from sma.detect.archives import read_declarations, unpack_wheel
from sma.detect.findings import Finding
from sma.detect.sdk_python import diff_wheels
from sma.detect.sdk_typescript import find_symbols
from sma.errors import InputLimitExceeded, InvalidSpec


def wheel(files: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    return buffer.getvalue()


def tarball(files: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, text in files.items():
            entry = tarfile.TarInfo(name)
            entry.size = len(text)
            archive.addfile(entry, io.BytesIO(text.encode()))
    return buffer.getvalue()


def diff(tmp_path: Path, old: str, new: str) -> dict[tuple[str, str], Finding]:
    """Diff one public module `pkg.api`."""
    pair = [wheel({"pkg/__init__.py": "", "pkg/api.py": text}) for text in (old, new)]
    found, _ = diff_wheels(*pair, "pkg", tmp_path, [])
    return {(item.kind, item.symbol["name"]): item for item in found.items.values() if item.symbol}


@pytest.mark.parametrize(
    ("old", "new", "effect"),
    [
        ("a, b", "a", "breaking"),
        ("a, b", "b, a", "breaking"),
        ("a", "a, b", "breaking"),
        ("a", "a, b=1", None),
        ("a, b=1", "a, *, b=1", "breaking"),
        ("a, b=1", "a, b", "breaking"),
        ("a, b=1", "a, b=2", "behavioral"),
        ("a: int", "a: str", "conditional"),
        ("a, *, b=1", "a, **kwargs", "conditional"),
        ("a", "a, /", "breaking"),
    ],
)
def test_signatures(tmp_path: Path, old: str, new: str, effect: str | None) -> None:
    found = diff(tmp_path, f"def call({old}): ...", f"def call({new}): ...")
    assert {key: item.effect for key, item in found.items()} == (
        {("sdk.signature_changed", "call"): effect} if effect else {}
    )


def test_method_rename_is_a_guess_with_routes(tmp_path: Path) -> None:
    found = diff(
        tmp_path,
        "class Say:\n    def ssml_emphasis(self, words): ...\n",
        "class Say:\n    def emphasis(self, words): ...\n",
    )
    item = found["sdk.symbol_removed_or_renamed", "Say.ssml_emphasis"]
    assert item.renamed_to == "emphasis" and item.symbol is not None
    assert item.symbol["access"] == ["pkg.api:Say().ssml_emphasis", "pkg.api:Say.ssml_emphasis"]


def test_attribute_type(tmp_path: Path) -> None:
    found = diff(tmp_path, "class Item:\n    output: str\n", "class Item:\n    output: str | list\n")
    assert set(found) == {("sdk.type_changed", "Item.output")}


def test_return_annotations_are_counted_in_a_note(tmp_path: Path) -> None:
    pair = [wheel({"pkg/__init__.py": f"def get() -> {name}: ..."}) for name in ("int", "str")]
    found, _ = diff_wheels(*pair, "pkg", tmp_path, [])
    assert not found.items and "1 function(s)" in found.notes[0]


def test_private_names_are_not_reported(tmp_path: Path) -> None:
    assert diff(tmp_path, "def _a(): ...\nclass _B: ...\n", "") == {}


def test_classes_exported_from_private_modules(tmp_path: Path) -> None:
    """Stripe's layout. griffe treats these imports as private and reports nothing."""
    head = "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from pkg._item import {0} as {0}\n"
    old = {
        "pkg/__init__.py": head.format("Item"),
        "pkg/_item.py": "class Item:\n    def get(self, id): ...\n",
    }
    new = {**old, "pkg/_item.py": "class Item:\n    def get(self, id, /): ...\n"}
    found, _ = diff_wheels(wheel(old), wheel(new), "pkg", tmp_path / "a", [])
    item = next(iter(found.items.values()))
    assert (item.kind, item.effect) == ("sdk.signature_changed", "breaking")
    assert item.symbol is not None and item.symbol["access"][0] == "pkg:Item().get"
    assert item.after == "get(id, /)"

    gone = {"pkg/__init__.py": head.format("Other"), "pkg/_item.py": "class Other: ...\n"}
    found, answers = diff_wheels(
        wheel(old), wheel(gone), "pkg", tmp_path / "b", [["Other", "pkg._item", "pkg"], ["Item", "pkg"]]
    )
    assert [item.symbol["name"] for item in found.items.values() if item.symbol] == ["Item"]
    assert answers == [[False, True], [True, False]]


def test_code_in_the_wheel_is_never_run(tmp_path: Path) -> None:
    marker = tmp_path / "ran"
    text = f"open({str(marker)!r}, 'w').close()\ndef a(): ...\n"
    diff(tmp_path, text, text)
    assert not marker.exists()


@pytest.mark.parametrize("data", [b"", b"PK\x03\x04 broken", wheel({"other/__init__.py": ""})])
def test_unreadable_wheel(tmp_path: Path, data: bytes) -> None:
    with pytest.raises(InvalidSpec):
        diff_wheels(data, data, "pkg", tmp_path, [])


@pytest.mark.parametrize("name", ["../evil.py", "/evil.py", "C:/evil.py", "a/../../evil.py"])
def test_unsafe_path_in_wheel(tmp_path: Path, name: str) -> None:
    with pytest.raises(InvalidSpec, match="unsafe"):
        unpack_wheel(wheel({name: ""}), tmp_path / "in")
    assert not list(tmp_path.rglob("evil.py"))


def test_archive_limits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(archives, "MAX_TOTAL_BYTES", 1000)
    with pytest.raises(InputLimitExceeded):
        unpack_wheel(wheel({"a.py": "x" * 600, "b.py": "x" * 600}), tmp_path)
    with pytest.raises(InputLimitExceeded):
        read_declarations(gzip.compress(b"\0" * 1_000_000))
    monkeypatch.setattr(archives, "MAX_ENTRIES", 1)
    with pytest.raises(InputLimitExceeded):
        unpack_wheel(wheel({"a.py": "", "b.py": ""}), tmp_path)


def test_typescript_symbols() -> None:
    old = tarball(
        {
            "package/index.d.ts": "export declare class Client { files: Files; }",
            "package/resources/files.d.ts": "export declare class Files {\n  del(id: string): void;\n}",
            "package/index.js": "class Files { delete() {} }",
        }
    )
    new = tarball(
        {"package/resources/files.d.ts": "export declare class Files {\n  delete<T>(id: T): void;\n}"}
    )
    questions = [
        ["Files.del", "pkg/resources/files"],
        ["Files.delete", "pkg/resources/files"],
        ["del$", "pkg"],
    ]
    assert find_symbols(old, new, questions) == [[True, False], [False, True], [False, False]]


def test_unreadable_tarball() -> None:
    for data in (b"", b"not gzip", gzip.compress(b"not a tar" * 200)):
        with pytest.raises(InvalidSpec):
            find_symbols(data, data, [["a", "b"]])
