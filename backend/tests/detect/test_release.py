"""`build_release` on the committed fixtures: the whole provider flow, offline."""

import json
from pathlib import Path

import pytest
from detect_helpers import fields, operation, spec

from sma.contracts import ChangeSpec, Release, RenameRequestField, SetVersionPin, sha256_hex
from sma.detect import build_release, release
from sma.detect.findings import Finding
from sma.detect.oasdiff import CrossCheck
from sma.errors import ArtifactMissing, DetectError, InvalidSpec, UnknownProvider
from sma.packs import Pack

SPECS = Path(__file__).resolve().parents[3] / "fixtures" / "specs"
OLD, NEW = "2026-01-15", "2026-10-01"

pytestmark = pytest.mark.usefixtures("no_oasdiff")


def acmepay() -> Release:
    paths = [SPECS / "acmepay" / f"openapi-{version}.yaml" for version in (OLD, NEW)]
    return build_release("acmepay", OLD, NEW, *paths)


def at(found: Release, pointer: str, path: str) -> ChangeSpec:
    return next(c for c in found.changes if (c.location.pointer, c.location.path) == (pointer, path))


def write(path: Path, version: str = "1", **props: dict[str, str]) -> Path:
    document = spec({"/a": {"post": operation(fields(**props), fields(**props))}})
    document["info"] = {"title": "AcmePay API", "version": version}
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


@pytest.mark.usefixtures("store")
def test_acmepay_release() -> None:
    found = acmepay()
    assert found.base_urls == ("https://api.acmepay.example/v1",)
    assert "oasdiff not available" in found.crosscheck_notes
    assert sorted(change.kind for change in found.changes) == [
        "behavior.changed",
        "request.field_removed",
        "request.field_renamed",
        "request.field_required",
        *["response.field_removed"] * 3,
        *["response.field_renamed_or_moved"] * 4,
        "server.changed",
    ]
    source = at(found, "/source", "/payments")
    assert (source.basis, source.works_on) == ("diff", "both")
    assert source.transform == RenameRequestField(old_name="source", new_name="payment_method")
    assert [item.source for item in source.evidence] == ["old_spec", "new_spec"]
    pin = next(change for change in found.changes if change.kind == "server.changed")
    assert isinstance(pin.transform, SetVersionPin) and pin.basis == "reviewed_pack"
    guess = at(found, "/state", "/refunds/{id}")
    assert guess.replacement is not None and guess.replacement.basis == "inferred"
    assert guess.works_on == "new_only"
    risk = at(found, "/risk_score", "/payments/{id}")
    assert risk.replacement is None and risk.transform is None


@pytest.mark.usefixtures("store")
def test_same_files_give_the_same_release() -> None:
    assert acmepay() == acmepay()


def test_both_files_are_stored(store) -> None:  # noqa: ANN001 - the shared in-memory store
    found = acmepay()
    assert store.get(found.from_sha).startswith(b"openapi: 3.0.3")
    assert store.get(found.to_sha).startswith(b"openapi: 3.1.0")


def test_nothing_is_stored_after_a_failure(store, tmp_path: Path) -> None:  # noqa: ANN001
    good, bad = write(tmp_path / "a.json"), tmp_path / "b.json"
    bad.write_bytes(b"{")
    with pytest.raises(InvalidSpec):
        build_release("acmepay", "1", "2", good, bad)
    with pytest.raises(ArtifactMissing):
        store.get(sha256_hex(b"{"))


@pytest.mark.usefixtures("store")
@pytest.mark.parametrize(
    ("provider", "package", "old", "new", "transforms"),
    [
        ("acmepay", "acmepay-{}-py3-none-any.whl", "4.2.0", "5.0.0", 3),
        ("acmepay", "acmepay-{}.tgz", "4.2.0", "5.0.0", 2),
        ("stripe", "stripe-{}-py3-none-any.whl", "15.6.2", "16.0.0", 6),
        ("stripe", "stripe-{}-py3-none-any.whl", "11.6.1", "12.0.0", 0),
        ("twilio", "twilio-{}-py3-none-any.whl", "7.17.0", "8.0.0", 10),
        ("openai", "openai-{}-py3-none-any.whl", "1.109.1", "2.0.0", 0),
        ("openai", "openai-{}.tgz", "4.104.0", "5.0.0", 5),
        ("stripe", "stripe-{}.tgz", "21.0.1", "22.0.0", 2),
        ("stripe", "stripe-{}.tgz", "22.0.0", "23.0.0", 1),
        ("twilio", "twilio-{}.tgz", "3.84.1", "4.0.0", 11),
        ("express", "express-{}.tgz", "4.22.3", "5.0.0", 0),
    ],
)
def test_sdk_packs_are_confirmed_by_the_archives(
    provider: str, package: str, old: str, new: str, transforms: int
) -> None:
    found = build_release(provider, old, new, *(SPECS / "sdk" / package.format(v) for v in (old, new)))
    assert sum(change.transform is not None for change in found.changes) == transforms
    assert not [note for note in found.crosscheck_notes if "not used" in note or "no reviewed" in note]


@pytest.mark.usefixtures("store")
def test_github_excerpt() -> None:
    versions = ("2022-11-28", "2026-03-10")
    found = build_release("github", *versions, *(SPECS / "github" / f"{v}.excerpt.json" for v in versions))
    assert at(found, "/rate", "/rate_limit").works_on == "both"
    merge = at(found, "/merge_commit_sha", "/repos/{owner}/{repo}/pulls/{pull_number}")
    assert merge.replacement is None


@pytest.mark.usefixtures("store")
def test_versions_without_a_pack(tmp_path: Path) -> None:
    old = write(tmp_path / "old.json", state={"type": "string"})
    new = write(tmp_path / "new.json", "2", status={"type": "string"})
    found = build_release("acmepay", "1", "2", old, new)
    assert any("no reviewed change pack" in note for note in found.crosscheck_notes)
    assert {c.kind for c in found.changes} == {"request.field_renamed", "response.field_renamed_or_moved"}
    assert all(c.replacement and c.replacement.basis == "inferred" and c.transform for c in found.changes)


def rename_pack(new_name: str, works_on: str) -> Pack:
    entry = {
        "kind": "request.field_renamed",
        "location": {"method": "POST", "path": "/a", "pointer": "/x", "direction": "request"},
        "contract_effect": "breaking",
        "works_on": works_on,
        "replacement": {"target": new_name, "basis": "reviewed_pack", "source_url": "https://a.example/log"},
        "transform": {"type": "rename_request_field", "old_name": "x", "new_name": new_name},
    }
    return Pack.model_validate(
        {
            "provider": "acmepay",
            "package": "acmepay-api",
            "surface": "openapi",
            "from_version": "1",
            "to_version": "2",
            "source_url": "https://a.example/log",
            "changes": [entry],
        }
    )


@pytest.mark.usefixtures("store")
@pytest.mark.parametrize(
    ("old", "new", "has_transform", "works_on", "note"),
    [
        (["x", "long_name"], ["long_name"], True, "both", None),
        (["x"], ["long_name"], True, "new_only", "not in the old version"),
        (["x"], [], False, "both", "its replacement is not in the new version"),
        (["x", "long_name"], ["x", "long_name"], None, None, "do not show this change"),
    ],
)
def test_the_files_overrule_the_pack(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    old: list[str],
    new: list[str],
    has_transform: bool | None,
    works_on: str | None,
    note: str | None,
) -> None:
    monkeypatch.setattr(release, "find_pack", lambda *_: rename_pack("long_name", "both"))
    paths = [
        write(tmp_path / f"{version}.json", version, **{name: {"type": "string"} for name in names})
        for version, names in (("1", old), ("2", new))
    ]
    found = build_release("acmepay", "1", "2", *paths)
    changes = [c for c in found.changes if c.location.direction == "request"]
    assert [(c.transform is not None, c.works_on) for c in changes] == (
        [] if has_transform is None else [(has_transform, works_on)]
    )
    assert note is None or any(note in text for text in found.crosscheck_notes)


@pytest.mark.usefixtures("store")
def test_what_oasdiff_adds_is_unknown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    missed = Finding("unknown", "unknown", "GET", "/b", pointer="#/oasdiff", before="oasdiff: gone")
    monkeypatch.setattr(release.oasdiff, "cross_check", lambda *_: CrossCheck("listed 1", (missed,)))
    paths = [write(tmp_path / f"{version}.json", version) for version in ("1", "2")]
    found = build_release("acmepay", "1", "2", *paths)
    assert [(c.kind, c.evidence[0].source) for c in found.changes] == [("unknown", "oasdiff")]


@pytest.mark.usefixtures("store")
def test_refusals(tmp_path: Path) -> None:
    good = write(tmp_path / "a.json")
    with pytest.raises(UnknownProvider):
        build_release("nobody", "1", "2", good, good)
    with pytest.raises(UnknownProvider):
        build_release("twilio", "1", "2", good, good)
    with pytest.raises(InvalidSpec, match="expected"):
        build_release("acmepay", "1", "2", tmp_path / "a.exe", good)
    with pytest.raises(InvalidSpec, match="different kinds"):
        build_release("acmepay", "1", "2", good, tmp_path / "a.whl")
    with pytest.raises(DetectError, match="cannot be read"):
        build_release("acmepay", "1", "2", good, tmp_path / "missing.json")
