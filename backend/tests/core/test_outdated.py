"""Releases saved before artifacts had to prove their identity: kept, explained and never used."""

import json

import pytest

from sma import __main__ as cli
from sma.contracts import (
    STAGE_NAMES,
    ArtifactIdentity,
    Release,
    canonical_json,
    compute_release_id,
    sha256_hex,
)
from sma.db import NotFound, now
from sma.errors import ReleaseOutdated
from sma.interfaces import artifacts
from tests.core import test_api
from tests.core.conftest import approve
from tests.core.fakes import make_release

OLD_ID = "rel_" + "0" * 16
api, worker = test_api.api, test_api.worker  # its fixtures


@pytest.fixture
def old_id(db) -> str:
    """A row exactly as an earlier version wrote it."""
    saved = json.loads(canonical_json(make_release()))
    del saved["from_identity"], saved["to_identity"]
    saved["id"] = OLD_ID
    for change in saved["changes"]:
        change["release_id"] = OLD_ID
    artifact = artifacts().put(canonical_json(saved))
    with db.transaction() as rows:
        rows.execute(
            "INSERT INTO release VALUES (?, 'acmepay', 'acmepay', '1.0', '2.0', ?, ?)",
            (OLD_ID, artifact, now().isoformat()),
        )
    return OLD_ID


def add_old_run(db, repo, old_id: str, status: str) -> str:
    done = "'no_action', '2026-01-01T00:00:00+00:00'" if status == "finished" else "NULL, NULL"
    with db.transaction() as rows:
        rows.execute(
            "INSERT INTO run (id, repo_id, release_id, repo_body, release_artifact, status, created_at, "
            f"outcome, finished_at) SELECT 'run_00000001', ?, id, ?, artifact, ?, created_at, {done} "  # noqa: S608
            "FROM release WHERE id = ?",
            (repo.id, repo.model_dump_json(), status, old_id),
        )
        for name in STAGE_NAMES:
            rows.execute(
                "INSERT INTO stage (run_id, name, status) VALUES ('run_00000001', ?, 'pending')", (name,)
            )
    return "run_00000001"


def test_it_is_listed_apart_and_kept(db, old_id, release) -> None:
    usable, outdated = db.saved_releases()
    assert [item.id for item, _ in usable] == [release.id]
    assert [item.id for item in outdated] == [old_id]
    assert db.releases() == usable
    with pytest.raises(ReleaseOutdated, match="Compare the two versions again"):
        db.release(old_id)


def test_it_cannot_start_a_run(db, old_id, repo) -> None:
    with pytest.raises(ReleaseOutdated):
        db.create_run(repo.id, old_id, "test")
    assert db.runs() == []


def test_its_changes_cannot_be_approved(db, old_id) -> None:
    with pytest.raises(ReleaseOutdated):
        approve(db, make_release())
    with pytest.raises(NotFound):
        db.change_release("chg_" + "0" * 16)


def test_a_waiting_run_ends_with_a_reason(db, pipeline, old_id, repo, world) -> None:
    run_id = add_old_run(db, repo, old_id, "queued")
    pipeline.execute(run_id)
    record = db.run(run_id)
    assert record.summary.status == "tool_error"
    assert record.error is not None and record.error.code == "release_outdated"
    assert world.calls == []


def test_a_damaged_new_release_is_not_called_outdated(db, release) -> None:
    saved = json.loads(canonical_json(release))
    saved["to_identity"]["version"] = "9"
    artifact = artifacts().put(canonical_json(saved))
    with db.transaction() as rows:
        rows.execute("UPDATE release SET artifact = ?", (artifact,))
    with pytest.raises(ValueError, match="identity must match"):
        db.releases()


def test_detecting_again_makes_a_new_release(db, old_id) -> None:
    release = make_release()
    db.save_release(release)
    assert release.id != old_id
    assert db.approvals(release) == {}
    assert [item.id for item in db.saved_releases()[1]] == [old_id]


def test_it_says_whether_the_versions_were_compared_again(db, old_id) -> None:
    """Only for the same surface: the Python and npm packages may share their name and versions."""

    def compared_again() -> bool:
        return db.saved_releases()[1][0].compared_again

    assert not compared_again()
    sides = [
        ArtifactIdentity(method="npm_package_json", name="acmepay", version=version, sha256=sha256_hex(b"x"))
        for version in ("1.0", "2.0")
    ]
    fields = make_release().model_dump() | {"surface": "ts_sdk", "changes": ()}
    for side, identity in zip(("from", "to"), sides, strict=True):
        fields |= {f"{side}_identity": identity, f"{side}_sha": identity.sha256}
    fields["id"] = compute_release_id("acmepay", "acmepay", "ts_sdk", *sides)
    db.save_release(Release.model_validate(fields))
    assert not compared_again()
    db.save_release(make_release())
    assert compared_again()


def test_the_api_explains_it(api, db, old_id, repo) -> None:
    listed = api.get("/api/releases").json()
    assert listed["releases"] == [] and [item["id"] for item in listed["outdated"]] == [old_id]
    run_id = add_old_run(db, repo, old_id, "finished")
    assert api.get("/api/runs").json()["runs"][0]["id"] == run_id
    change = make_release().changes[0]
    replies = [
        api.get(f"/api/releases/{old_id}"),
        api.post("/api/runs", json={"repo_id": repo.id, "release_id": old_id}),
        api.post(
            f"/api/changes/{change.id}/decision",
            json={"decision": "approve", "fingerprint": change.fingerprint, "confirm_replacement": True},
        ),
        api.get(f"/api/runs/{run_id}"),
        api.get(f"/api/runs/{run_id}/pull-request"),
    ]
    for reply in replies:
        assert reply.status_code == 409, reply.text
        assert reply.json()["error"]["code"] == "release_outdated"
        assert "Compare the two versions again" in reply.json()["error"]["message"]
    for reply in replies[-2:]:  # comparing again does not bring a run back, so say where its patch is
        assert f"runs/{run_id}" in reply.json()["error"]["message"]


def test_the_command_line_explains_it(db, old_id, repo, settings, monkeypatch, capsys) -> None:
    monkeypatch.setenv("SMA_ROOT", str(settings.root))
    monkeypatch.setenv("SMA_DATA_DIR", str(settings.data_dir))
    assert cli.main(["run", repo.id, old_id]) == 1
    assert "release_outdated: This release was saved before" in capsys.readouterr().err


# --- The contract ---


def test_a_release_must_agree_with_its_identities() -> None:
    from sma.interfaces import set_artifact_store
    from tests.conftest import MemoryStore

    set_artifact_store(MemoryStore())
    try:
        good = make_release().model_dump()
    finally:
        set_artifact_store(None)
    assert Release.model_validate(good)
    for side, field, value in (
        ("from_identity", "version", "1.1"),
        ("to_identity", "sha256", sha256_hex(b"other")),
        ("to_identity", "name", "other"),
        ("to_identity", "method", "openapi_info"),
    ):
        with pytest.raises(ValueError, match="identity|same package"):
            Release.model_validate(good | {side: good[side] | {field: value}})
    renamed = {side: good[side] | {"name": "other"} for side in ("from_identity", "to_identity")}
    with pytest.raises(ValueError, match="id does not match"):
        Release.model_validate(good | renamed)


@pytest.mark.parametrize(
    ("surface", "method", "name", "fits"),
    [
        ("python_sdk", "wheel_metadata", "acme-pay", True),
        ("python_sdk", "wheel_metadata", "Acme_Pay", False),
        ("python_sdk", "wheel_metadata", "other", False),
        ("ts_sdk", "npm_package_json", "Acme_Pay", True),
        ("ts_sdk", "npm_package_json", "other", False),
        ("openapi", "openapi_info", "Acme Pay API", True),
        ("openapi", "catalog_hash", "Acme_Pay", True),
        ("openapi", "catalog_hash", "other", False),
    ],
)
def test_the_proved_name_is_the_package(surface: str, method: str, name: str, fits: bool) -> None:
    sides = [
        ArtifactIdentity(method=method, name=name, version=version, sha256=sha256_hex(version.encode()))  # type: ignore[arg-type]
        for version in ("1.0", "2.0")
    ]
    fields = {
        "id": compute_release_id("acmepay", "Acme_Pay", surface, *sides),
        "provider": "acmepay",
        "package": "Acme_Pay",
        "surface": surface,
        "from_version": "1.0",
        "to_version": "2.0",
        "from_sha": sides[0].sha256,
        "to_sha": sides[1].sha256,
        "from_identity": sides[0],
        "to_identity": sides[1],
        "base_urls": ("https://api.acmepay.example/v1",) if surface == "openapi" else (),
        "changes": (),
    }
    if fits:
        assert Release.model_validate(fields)
    else:
        with pytest.raises(ValueError, match="must be the package"):
            Release.model_validate(fields)
