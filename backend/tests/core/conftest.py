from collections.abc import Iterator
from pathlib import Path

import pytest

from sma.config import Settings, set_settings
from sma.contracts import Approval, Release, Repo
from sma.db import Database, DiskStore, now
from sma.interfaces import set_artifact_store
from sma.pipeline import Pipeline
from tests.core.fakes import World, make_release

FAKE_KEY = "-".join(["sk", "ant", "test", "x" * 12])


@pytest.fixture
def settings(tmp_path: Path) -> Iterator[Settings]:
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    set_settings(settings)
    yield settings
    set_settings(None)


@pytest.fixture
def db(settings: Settings) -> Iterator[Database]:
    set_artifact_store(DiskStore(settings.data_dir / "artifacts"))
    database = Database(settings.data_dir / "sma.db")
    yield database
    database.close()
    set_artifact_store(None)


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
def pipeline(db: Database, settings: Settings, world: World) -> Pipeline:
    return Pipeline(db, settings, world.modules())


@pytest.fixture
def release(db: Database) -> Release:
    release = make_release()
    db.save_release(release)
    return release


@pytest.fixture
def repo(db: Database, tmp_path: Path) -> Repo:
    repo = Repo(id="repo_shop", numeric_id=-1, name="shop", source="local", root=str(tmp_path))
    db.save_repo(repo, "test")
    return repo


def approve(db: Database, release: Release, decision: str = "approve", confirm: bool = False) -> None:
    for change in release.changes:
        approval = Approval(
            change_id=change.id,
            fingerprint=change.fingerprint,
            decision=decision,
            replacement_confirmed=confirm,
            decided_at=now(),
        )
        db.decide(change.id, approval, "test")
