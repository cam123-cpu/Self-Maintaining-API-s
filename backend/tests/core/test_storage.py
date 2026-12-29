import sqlite3
import subprocess
import sys
import threading

import pytest

from sma import contracts as c
from sma.config import ConfigError, Settings, load_settings
from sma.db import (
    MAX_QUEUED_DETECTIONS,
    Database,
    DiskStore,
    NotFound,
    ProcessLock,
    QueueFull,
    RunActive,
    StaleFingerprint,
)
from sma.errors import ArtifactMissing
from tests.core.conftest import FAKE_KEY, approve
from tests.core.fakes import make_change, make_release

# --- artifacts ---


def test_store_round_trip_and_repeat(tmp_path) -> None:
    store = DiskStore(tmp_path / "a")
    key = store.put(b"data\r\n\x00")
    assert store.put(b"data\r\n\x00") == key == c.sha256_hex(b"data\r\n\x00")
    assert store.get(key) == b"data\r\n\x00"
    assert [path.name for path in (tmp_path / "a").iterdir()] == [key]


def test_store_refuses_damage_and_repairs_it_on_put(tmp_path) -> None:
    store = DiskStore(tmp_path)
    key = store.put(b"data")
    (tmp_path / key).write_bytes(b"dat!")
    with pytest.raises(ArtifactMissing):
        store.get(key)
    store.put(b"data")
    assert store.get(key) == b"data"


@pytest.mark.parametrize("name", ["../secret", "A" * 64, "", "0" * 63, "0" * 64, "..\\" + "0" * 61])
def test_store_never_leaves_its_folder(tmp_path, name) -> None:
    (tmp_path / "secret").write_text("x")
    with pytest.raises(ArtifactMissing):
        DiskStore(tmp_path / "a").get(name)


# --- database ---


def test_rows_survive_a_restart(db, settings, repo, release) -> None:
    approve(db, release)
    run_id = db.create_run(repo.id, release.id, "test").summary.id
    db.close()
    again = Database(settings.data_dir / "sma.db")
    assert again.repo(repo.id) == repo
    assert again.release(release.id)[0] == release
    assert len(again.approvals(release)) == 2
    assert again.next_job() == ("run", run_id)
    assert again._one("PRAGMA journal_mode")[0] == "wal"
    again.close()


def test_newer_schema_is_refused(settings, db) -> None:
    with db.transaction() as connection:
        connection.execute("PRAGMA user_version = 99")
    with pytest.raises(RuntimeError, match="schema 99"):
        Database(settings.data_dir / "sma.db")


def test_transaction_rolls_back_everything(db, repo) -> None:
    with pytest.raises(ZeroDivisionError), db.transaction():
        db.save_repo(repo.model_copy(update={"allow_model": True}), "test")
        1 / 0  # noqa: B018
    assert db.repo(repo.id) == repo


def test_one_active_run_per_repo_and_release(db, repo, release) -> None:
    first = db.create_run(repo.id, release.id, "test").summary.id
    with pytest.raises(RunActive):
        db.create_run(repo.id, release.id, "test")
    db.request_cancel(first, "test")
    db.create_run(repo.id, release.id, "test")


def test_missing_rows(db, repo, release) -> None:
    for call in (
        lambda: db.run("run_none0000"),
        lambda: db.stages("run_none0000"),
        lambda: db.release("rel_x"),
        lambda: db.create_run("repo_none", release.id, "test"),
        lambda: db.create_run(repo.id, "rel_none", "test"),
        lambda: db.change_release("chg_none"),
    ):
        with pytest.raises(NotFound):
            call()


def test_finished_run_never_changes_again(db, repo, release) -> None:
    run_id = db.create_run(repo.id, release.id, "test").summary.id
    db.end_run(run_id, "cancelled")
    db.end_run(run_id, "finished", "pull_request")
    assert db.run(run_id).summary.status == "cancelled"


def test_status_and_outcome_must_agree(db, repo, release) -> None:
    run_id = db.create_run(repo.id, release.id, "test").summary.id
    with pytest.raises(sqlite3.IntegrityError):
        db.end_run(run_id, "tool_error")  # without saying why
    with pytest.raises(sqlite3.IntegrityError):
        db.end_run(run_id, "finished")


def test_edited_change_loses_its_approval(db, release) -> None:
    approve(db, release)
    edited = release.changes[0]
    new = make_change(release.id, "old_name", "better_name")
    assert new.id == edited.id and new.fingerprint != edited.fingerprint
    db.save_release(release.model_copy(update={"changes": (new, release.changes[1])}))
    current = db.release(release.id)[0]
    assert set(db.approvals(current)) == {release.changes[1].id}
    old = c.Approval(
        change_id=edited.id,
        fingerprint=edited.fingerprint,
        decision="approve",
        decided_at="2026-12-28T00:00:00Z",
    )
    with pytest.raises(StaleFingerprint):
        db.decide(edited.id, old, "test")


def test_latest_decision_wins(db, release) -> None:
    approve(db, release)
    approve(db, release, "reject")
    assert {item.decision for item in db.approvals(release).values()} == {"reject"}


def test_kill_switch_defaults_off_and_reads_unknown_values_as_on(db) -> None:
    assert not db.kill_switch().engaged
    db.set_kill_switch(False, "test")
    assert not db.kill_switch().engaged
    with db.transaction() as connection:
        connection.execute("UPDATE setting SET value = 'maybe'")
    assert db.kill_switch().engaged


def test_failed_detection_is_hidden_by_a_newer_attempt(db) -> None:
    first = db.create_detection("acmepay", "1.0", "2.0")
    db.fail_detection(first.id, c.ErrorBody(code="fetch_failed", message="Offline"))
    assert [item.status for item in db.detections()] == ["failed"]
    second = db.create_detection("acmepay", "1.0", "2.0")
    assert [item.id for item in db.detections()] == [second.id]
    release = make_release()
    db.save_release(release)
    db.finish_detection(second.id, release.id)
    assert db.detections() == []


def test_queued_detections_are_not_repeated_and_are_limited(db) -> None:
    first = db.create_detection("acme", "1", "2")
    assert db.create_detection("acme", "1", "2").id == first.id
    assert db.create_detection("acme", "1", "2", "running").id != first.id
    for number in range(MAX_QUEUED_DETECTIONS - 1):
        db.create_detection("acme", "1", f"3.{number}")
    with pytest.raises(QueueFull):
        db.create_detection("acme", "1", "4")
    assert db.create_detection("acme", "1", "2").id


def test_model_costs_count_in_full_until_settled(db, repo, release) -> None:
    run_id = db.create_run(repo.id, release.id, "test").summary.id
    db.reserve_llm_call("call_1", run_id, 300)
    db.reserve_llm_call("call_2", run_id, 300)
    db.settle_llm_call("call_1", 20)
    assert db.model_usage(run_id).cost_micro_usd == 320
    assert db.run(run_id).summary.cost_micro_usd == 320


def test_threads_share_the_connection(db, repo) -> None:
    def write() -> None:
        for _ in range(20):
            db.audit("t", "a", "s")

    threads = [threading.Thread(target=write) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(db.audit_entries()) == 81  # and one for the repository


def test_lock_excludes_another_process(tmp_path) -> None:
    lock = ProcessLock(tmp_path / "jobs.lock")
    assert lock.acquire()
    code = (
        "import sys; from pathlib import Path; from sma.db import ProcessLock; "
        "sys.exit(0 if ProcessLock(Path(sys.argv[1])).acquire() else 7)"
    )
    command = [sys.executable, "-c", code, str(tmp_path / "jobs.lock")]
    assert subprocess.run(command, check=False).returncode == 7
    lock.release()
    assert subprocess.run(command, check=False).returncode == 0


# --- settings ---


def test_defaults_are_the_safe_ones() -> None:
    settings = load_settings({})
    assert (settings.host, settings.publish, settings.test_execution) == ("127.0.0.1", "dry_run", "off")
    assert not settings.has_model and not settings.has_github_credentials
    assert settings.github_allowlist == frozenset()
    assert (settings.model_id, settings.model_effort) == ("claude-opus-5-6", "medium")


@pytest.mark.parametrize(
    "env",
    [
        {"SMA_HOST": "0.0.0.0"},
        {"SMA_HOST": "::"},
        {"SMA_HOST": "192.168.1.5"},
        {"SMA_HOST": "example.com"},
        {"SMA_PORT": "0"},
        {"SMA_PORT": "x"},
        {"SMA_PUBLISH": "GitHub"},
        {"SMA_TEST_EXECUTION": "on"},
        {"SMA_RUN_BUDGET_MICRO_USD": "1000001"},
        {"SMA_OFFLINE": "maybe"},
        {"SMA_MODEL_EFFORT": "none"},
    ],
)
def test_bad_settings_are_refused(env) -> None:
    with pytest.raises(ConfigError):
        load_settings(env)


def test_blank_key_is_no_key_and_a_key_is_never_printed() -> None:
    assert not load_settings({"ANTHROPIC_API_KEY": "  "}).has_model
    settings = Settings(anthropic_api_key=FAKE_KEY)
    assert FAKE_KEY not in repr(settings) and FAKE_KEY not in str(settings)
