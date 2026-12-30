"""SQLite rows and the disk artifact store. Rows hold hashes; large JSON lives in the store.

One connection, guarded by a lock, is shared by the web threads and the worker.
"""

import json
import os
import secrets
import sqlite3
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError

from sma.contracts import (
    STAGE_NAMES,
    Approval,
    Delivery,
    DetectedVersion,
    Detection,
    ErrorBody,
    KillSwitchState,
    ModelUsage,
    OutdatedRelease,
    Release,
    Repo,
    RunOutcome,
    RunStatus,
    RunSummary,
    StageName,
    StageView,
    branch_for,
    canonical_json,
    sha256_hex,
)
from sma.errors import ArtifactMissing, ReleaseOutdated
from sma.interfaces import artifacts

SCHEMA_VERSION = 1
BUSY_TIMEOUT_S = 10.0  # how long to wait for another process that writes
MAX_QUEUED_DETECTIONS = 20
SCHEMA = """
CREATE TABLE release (
  id TEXT PRIMARY KEY, provider TEXT NOT NULL, package TEXT NOT NULL, from_version TEXT NOT NULL,
  to_version TEXT NOT NULL, artifact TEXT NOT NULL, created_at TEXT NOT NULL
) STRICT;
CREATE TABLE detection (
  id TEXT PRIMARY KEY, provider TEXT NOT NULL, from_version TEXT NOT NULL, to_version TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'finished', 'failed')),
  created_at TEXT NOT NULL, release_id TEXT REFERENCES release(id), error_code TEXT, error_message TEXT
) STRICT;
CREATE TABLE approval (
  seq INTEGER PRIMARY KEY, change_id TEXT NOT NULL, fingerprint TEXT NOT NULL,
  decision TEXT NOT NULL CHECK (decision IN ('approve', 'reject')),
  replacement_confirmed INTEGER NOT NULL, decided_at TEXT NOT NULL
) STRICT;
CREATE INDEX approval_change ON approval(change_id, seq);
CREATE TABLE repo (
  id TEXT PRIMARY KEY, numeric_id INTEGER NOT NULL UNIQUE, body TEXT NOT NULL, created_at TEXT NOT NULL
) STRICT;
CREATE TABLE run (
  id TEXT PRIMARY KEY, repo_id TEXT NOT NULL REFERENCES repo(id),
  release_id TEXT NOT NULL REFERENCES release(id),
  repo_body TEXT NOT NULL, release_artifact TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'finished', 'tool_error', 'cancelled')),
  outcome TEXT, label TEXT, created_at TEXT NOT NULL, finished_at TEXT,
  sites_total INTEGER NOT NULL DEFAULT 0, sites_fixed INTEGER NOT NULL DEFAULT 0,
  detected_version TEXT, cancel_reason TEXT, restarts INTEGER NOT NULL DEFAULT 0,
  error_code TEXT, error_message TEXT,
  CHECK ((status = 'finished') = (outcome IS NOT NULL)),
  CHECK ((status IN ('queued', 'running')) = (finished_at IS NULL)),
  CHECK ((status = 'tool_error') = (error_code IS NOT NULL))
) STRICT;
CREATE UNIQUE INDEX run_active ON run(repo_id, release_id) WHERE status IN ('queued', 'running');
CREATE TABLE stage (
  run_id TEXT NOT NULL REFERENCES run(id), name TEXT NOT NULL, status TEXT NOT NULL,
  started_at TEXT, finished_at TEXT, detail TEXT, artifact TEXT, PRIMARY KEY (run_id, name)
) STRICT;
CREATE TABLE llm_call (
  id TEXT PRIMARY KEY, run_id TEXT REFERENCES run(id), role TEXT, model TEXT, request_hash TEXT,
  stop_reason TEXT, input_tokens INTEGER NOT NULL DEFAULT 0, output_tokens INTEGER NOT NULL DEFAULT 0,
  cost_micro_usd INTEGER NOT NULL, settled INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
) STRICT;
CREATE INDEX llm_call_run ON llm_call(run_id);
CREATE TABLE delivery (
  change_key TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES run(id), mode TEXT NOT NULL,
  state TEXT NOT NULL, url TEXT, detail TEXT, draft_artifact TEXT NOT NULL, updated_at TEXT NOT NULL
) STRICT;
CREATE TABLE audit (
  seq INTEGER PRIMARY KEY, at TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
  subject TEXT NOT NULL, detail TEXT NOT NULL
) STRICT;
CREATE TABLE setting (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL) STRICT;
"""


class NotFound(LookupError):
    """No row with this ID."""


class RunActive(Exception):
    """This repository and release already have a queued or running run."""


class QueueFull(Exception):
    """Too many detections are waiting."""


class StaleFingerprint(Exception):
    """The change was edited after the operator saw it."""


class DiskStore:
    """Artifacts as files named by their SHA-256. Implements `interfaces.ArtifactStore`."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder
        folder.mkdir(parents=True, exist_ok=True)

    def put(self, data: bytes) -> str:
        key = sha256_hex(data)
        path = self._folder / key
        if path.exists() and path.stat().st_size == len(data) and sha256_hex(path.read_bytes()) == key:
            return key
        # Write aside and rename, so a crash never leaves half a file under a valid name.
        temporary = self._folder / f".{key}.{secrets.token_hex(4)}"
        try:
            temporary.write_bytes(data)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
        return key

    def get(self, sha256: str) -> bytes:
        if len(sha256) != 64 or not set(sha256) <= set("0123456789abcdef"):
            raise ArtifactMissing("not a SHA-256")
        try:
            data = (self._folder / sha256).read_bytes()
        except OSError:
            raise ArtifactMissing(sha256) from None
        if sha256_hex(data) != sha256:
            raise ArtifactMissing(f"{sha256} is damaged")
        return data


@dataclass(frozen=True)
class RunRecord:
    """One run, with the repository settings and the release as they were when it was created. A permission
    that was withdrawn later is withdrawn here too."""

    summary: RunSummary
    repo: Repo
    release_artifact: str
    error: ErrorBody | None
    detected_version: DetectedVersion | None
    restarts: int


@dataclass(frozen=True)
class DeliveryRecord:
    run_id: str
    delivery: Delivery
    draft_artifact: str


def now() -> datetime:
    return datetime.now(UTC)


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(8)}"


class Database:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(
            path, isolation_level=None, check_same_thread=False, timeout=BUSY_TIMEOUT_S
        )
        self._db.row_factory = sqlite3.Row
        self._use_wal()
        self._db.execute("PRAGMA synchronous = NORMAL")
        self._db.execute("PRAGMA foreign_keys = ON")
        self._migrate()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def _use_wal(self) -> None:
        """SQLite does not wait for another process here, not even with a timeout, so we do."""
        deadline = time.monotonic() + BUSY_TIMEOUT_S
        while True:
            try:
                self._db.execute("PRAGMA journal_mode = WAL")
                return
            except sqlite3.OperationalError as error:
                busy = error.sqlite_errorcode & 0xFF in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
                if not busy or time.monotonic() > deadline:
                    raise
            time.sleep(0.05)

    def _migrate(self) -> None:
        with self.transaction() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == SCHEMA_VERSION:
                return
            if version != 0:
                raise RuntimeError(f"the database has schema {version}, this program needs {SCHEMA_VERSION}")
            for statement in SCHEMA.split(";\n"):
                if statement.strip():
                    db.execute(statement)
            db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """All or nothing. Nested use joins the outer transaction."""
        with self._lock:
            if self._db.in_transaction:
                yield self._db
                return
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self._db
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    def _all(self, sql: str, *values: object) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, values).fetchall()

    def _one(self, sql: str, *values: object) -> sqlite3.Row | None:
        rows = self._all(sql, *values)
        return rows[0] if rows else None

    # --- audit and settings ---

    def audit(self, actor: str, action: str, subject: str, detail: str = "") -> None:
        with self.transaction() as db:
            db.execute(
                "INSERT INTO audit (at, actor, action, subject, detail) VALUES (?, ?, ?, ?, ?)",
                (now().isoformat(), actor, action, subject, detail),
            )

    def audit_entries(self) -> list[tuple[str, str, str, str]]:
        rows = self._all("SELECT actor, action, subject, detail FROM audit ORDER BY seq")
        return [(row["actor"], row["action"], row["subject"], row["detail"]) for row in rows]

    def kill_switch(self) -> KillSwitchState:
        row = self._one("SELECT value, updated_at FROM setting WHERE key = 'kill_switch'")
        if row is None:
            return KillSwitchState(engaged=False)
        # Anything we do not recognise counts as engaged.
        return KillSwitchState(engaged=row["value"] != "off", changed_at=row["updated_at"])

    def set_kill_switch(self, engaged: bool, actor: str) -> KillSwitchState:
        """Engaging also cancels every active run, so a quick off again cannot let one slip through."""
        with self.transaction() as db:
            db.execute(
                "INSERT INTO setting VALUES ('kill_switch', ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                ("on" if engaged else "off", now().isoformat()),
            )
            if engaged:
                db.execute(
                    "UPDATE run SET cancel_reason = 'kill_switch' WHERE status IN ('queued', 'running')"
                )
                db.execute(
                    "UPDATE detection SET status = 'failed', error_code = 'kill_switch_engaged', "
                    "error_message = 'Stopped by the kill switch' WHERE status = 'queued'"
                )
            self.audit(actor, "kill_switch", "all", "on" if engaged else "off")
        return self.kill_switch()

    # --- releases, detections, approvals ---

    def save_release(self, release: Release) -> None:
        artifact = artifacts().put(canonical_json(release))
        with self.transaction() as db:
            db.execute(
                "INSERT INTO release VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET artifact = excluded.artifact",
                (
                    release.id,
                    release.provider,
                    release.package,
                    release.from_version,
                    release.to_version,
                    artifact,
                    now().isoformat(),
                ),
            )

    def release(self, release_id: str) -> tuple[Release, datetime]:
        row = self._one("SELECT artifact, created_at FROM release WHERE id = ?", release_id)
        if row is None:
            raise NotFound(release_id)
        return read_release(row["artifact"]), datetime.fromisoformat(row["created_at"])

    def releases(self) -> list[tuple[Release, datetime]]:
        """The releases that can be used, newest first."""
        return self.saved_releases()[0]

    def saved_releases(self) -> tuple[list[tuple[Release, datetime]], list[OutdatedRelease]]:
        """The releases that can be used, and those that have to be detected again."""
        usable, old_rows = [], []
        for row in self._all("SELECT * FROM release ORDER BY created_at DESC, id"):
            try:
                usable.append((read_release(row["artifact"]), datetime.fromisoformat(row["created_at"])))
            except ReleaseOutdated:
                old_rows.append(dict(row))
        same = ("provider", "package", "surface", "from_version", "to_version")
        current = {tuple(getattr(release, name) for name in same) for release, _ in usable}
        outdated = []
        for fields in old_rows:
            # The table has no column for the surface, and two surfaces may share all the rest.
            fields["surface"] = json.loads(artifacts().get(fields.pop("artifact"))).get("surface")
            again = tuple(fields[name] for name in same) in current
            del fields["surface"]
            outdated.append(OutdatedRelease(**fields, compared_again=again))
        return usable, outdated

    def create_detection(
        self, provider: str, from_version: str, to_version: str, status: str = "queued"
    ) -> Detection:
        """A queued one is not added twice: the same comparison that still waits or runs is returned instead.

        `running` is for the command line, which may compare other files under the same versions.
        """
        detection_id = new_id("det")
        with self.transaction() as db:
            if status == "queued":
                same = db.execute(
                    "SELECT id FROM detection WHERE status IN ('queued', 'running') AND provider = ? "
                    "AND from_version = ? AND to_version = ?",
                    (provider, from_version, to_version),
                ).fetchone()
                if same is not None:
                    return self.detection(same["id"])
                waiting = db.execute("SELECT count(*) FROM detection WHERE status = 'queued'").fetchone()[0]
                if waiting >= MAX_QUEUED_DETECTIONS:
                    raise QueueFull
            db.execute(
                "INSERT INTO detection (id, provider, from_version, to_version, status, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (detection_id, provider, from_version, to_version, status, now().isoformat()),
            )
        return self.detection(detection_id)

    def detection(self, detection_id: str) -> Detection:
        row = self._one("SELECT * FROM detection WHERE id = ?", detection_id)
        if row is None:
            raise NotFound(detection_id)
        return _detection(row)

    def detections(self) -> list[Detection]:
        """Those not finished, and failures that no later attempt at the same versions replaced."""
        rows = self._all(
            "SELECT * FROM detection AS d WHERE status != 'finished' AND NOT EXISTS ("
            "SELECT 1 FROM detection AS later WHERE later.rowid > d.rowid AND later.provider = d.provider "
            "AND later.from_version = d.from_version AND later.to_version = d.to_version) "
            "ORDER BY rowid DESC LIMIT 50"
        )
        return [_detection(row) for row in rows]

    def start_detection(self, detection_id: str) -> bool:
        with self.transaction() as db:
            cursor = db.execute(
                "UPDATE detection SET status = 'running' WHERE id = ? AND status = 'queued'", (detection_id,)
            )
            return cursor.rowcount == 1

    def finish_detection(self, detection_id: str, release_id: str) -> None:
        with self.transaction() as db:
            db.execute(
                "UPDATE detection SET status = 'finished', release_id = ? WHERE id = ?",
                (release_id, detection_id),
            )

    def fail_detection(self, detection_id: str, error: ErrorBody) -> None:
        with self.transaction() as db:
            db.execute(
                "UPDATE detection SET status = 'failed', error_code = ?, error_message = ? WHERE id = ?",
                (error.code, error.message, detection_id),
            )

    def change_release(self, change_id: str) -> Release:
        """The newest release that holds this change. Raises ReleaseOutdated if only an outdated one does."""
        for release, _ in self.releases():
            if any(change.id == change_id for change in release.changes):
                return release
        for row in self._all("SELECT artifact FROM release"):
            saved = json.loads(artifacts().get(row["artifact"]))
            if any(change["id"] == change_id for change in saved["changes"]):
                read_release(row["artifact"])  # raises ReleaseOutdated
        raise NotFound(change_id)

    def decide(self, change_id: str, approval: Approval, actor: str) -> None:
        """Saved only if the stored change still has the fingerprint the operator saw."""
        with self.transaction() as db:
            changes = self.change_release(change_id).changes
            change = next(item for item in changes if item.id == change_id)
            if change.fingerprint != approval.fingerprint:
                raise StaleFingerprint(change_id)
            db.execute(
                "INSERT INTO approval (change_id, fingerprint, decision, replacement_confirmed, decided_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    change_id,
                    approval.fingerprint,
                    approval.decision,
                    approval.replacement_confirmed,
                    approval.decided_at.isoformat(),
                ),
            )
            self.audit(actor, approval.decision, change_id, approval.fingerprint)

    def approvals(self, release: Release) -> dict[str, Approval]:
        """The latest decision per change, left out when the change was edited since."""
        found = {}
        for change in release.changes:
            row = self._one("SELECT * FROM approval WHERE change_id = ? ORDER BY seq DESC LIMIT 1", change.id)
            if row is not None and row["fingerprint"] == change.fingerprint:
                found[change.id] = Approval(
                    change_id=change.id,
                    fingerprint=row["fingerprint"],
                    decision=row["decision"],
                    replacement_confirmed=bool(row["replacement_confirmed"]),
                    decided_at=row["decided_at"],
                )
        return found

    # --- repositories ---

    def next_local_id(self) -> int:
        row = self._one("SELECT min(numeric_id) AS low FROM repo")
        return min(row["low"] or 0, 0) - 1 if row else -1

    def save_repo(self, repo: Repo, actor: str) -> None:
        with self.transaction() as db:
            db.execute(
                "INSERT INTO repo VALUES (?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
                "numeric_id = excluded.numeric_id, body = excluded.body",
                (repo.id, repo.numeric_id, repo.model_dump_json(), now().isoformat()),
            )
            flags = (
                f"model={repo.allow_model} draft={repo.allow_unverified_draft} publish={repo.allow_publish}"
            )
            self.audit(actor, "save_repo", repo.id, flags)

    def repo(self, repo_id: str) -> Repo:
        row = self._one("SELECT body FROM repo WHERE id = ?", repo_id)
        if row is None:
            raise NotFound(repo_id)
        return Repo.model_validate_json(row["body"])

    def repos(self) -> list[Repo]:
        return [
            Repo.model_validate_json(row["body"]) for row in self._all("SELECT body FROM repo ORDER BY id")
        ]

    # --- runs ---

    def create_run(self, repo_id: str, release_id: str, actor: str, status: str = "queued") -> RunRecord:
        run_id = new_id("run")
        with self.transaction() as db:
            repo = self.repo(repo_id)
            release = db.execute("SELECT artifact FROM release WHERE id = ?", (release_id,)).fetchone()
            if release is None:
                raise NotFound(release_id)
            read_release(release["artifact"])  # raises ReleaseOutdated before anything is saved
            try:
                db.execute(
                    "INSERT INTO run "
                    "(id, repo_id, release_id, repo_body, release_artifact, status, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        run_id,
                        repo_id,
                        release_id,
                        repo.model_dump_json(),
                        release["artifact"],
                        status,
                        now().isoformat(),
                    ),
                )
            except sqlite3.IntegrityError as error:
                raise RunActive(f"{repo_id} already has an active run for {release_id}") from error
            db.executemany(
                "INSERT INTO stage (run_id, name, status) VALUES (?, ?, 'pending')",
                [(run_id, name) for name in STAGE_NAMES],
            )
            self.audit(actor, "create_run", run_id, f"{repo_id} {release_id}")
        return self.run(run_id)

    def run(self, run_id: str) -> RunRecord:
        rows = self._runs("WHERE run.id = ?", run_id)
        if not rows:
            raise NotFound(run_id)
        return rows[0]

    def runs(self, limit: int = 200) -> list[RunRecord]:
        return self._runs("ORDER BY run.rowid DESC LIMIT ?", limit)

    def runs_of_repo(self, repo_id: str) -> list[RunRecord]:
        return self._runs("WHERE run.repo_id = ? ORDER BY run.rowid DESC", repo_id)

    def _runs(self, clause: str, *values: object) -> list[RunRecord]:
        rows = self._all(
            "SELECT run.*, release.provider, release.package, release.from_version, release.to_version, "
            "(SELECT coalesce(sum(cost_micro_usd), 0) FROM llm_call WHERE run_id = run.id) AS cost "
            f"FROM run JOIN release ON release.id = run.release_id {clause}",
            *values,
        )
        return [_run_record(row) for row in rows]

    def next_job(self) -> tuple[str, str] | None:
        """The oldest work that is not finished: ("detection" or "run", ID). A run that was `running` when
        the process died comes back here and resumes."""
        row = self._one(
            "SELECT kind, id FROM ("
            "SELECT 'detection' AS kind, id, created_at FROM detection WHERE status = 'queued' UNION ALL "
            "SELECT 'run', id, created_at FROM run WHERE status IN ('queued', 'running')) "
            "ORDER BY created_at, id LIMIT 1"
        )
        return (row["kind"], row["id"]) if row else None

    def fail_interrupted_detections(self) -> None:
        """At startup: a detection has no saved steps, so one that was cut off cannot resume."""
        with self.transaction() as db:
            db.execute(
                "UPDATE detection SET status = 'failed', error_code = 'interrupted', "
                "error_message = 'The program stopped during detection. Start it again' "
                "WHERE status = 'running'"
            )

    def mark_running(self, run_id: str) -> None:
        with self.transaction() as db:
            db.execute("UPDATE run SET status = 'running' WHERE id = ? AND status = 'queued'", (run_id,))

    def request_cancel(self, run_id: str, actor: str) -> RunRecord:
        """A queued run ends now; a running one ends at its next stop check. Ended runs do not change."""
        with self.transaction() as db:
            status = self.run(run_id).summary.status
            if status in ("queued", "running"):
                db.execute(
                    "UPDATE run SET cancel_reason = coalesce(cancel_reason, 'user') WHERE id = ?", (run_id,)
                )
                self.audit(actor, "cancel_run", run_id)
            if status == "queued":
                self.end_run(run_id, "cancelled")
        return self.run(run_id)

    def cancel_reason(self, run_id: str) -> str | None:
        row = self._one("SELECT cancel_reason FROM run WHERE id = ?", run_id)
        if row is None:
            raise NotFound(run_id)
        reason: str | None = row["cancel_reason"]
        return reason

    def end_run(
        self,
        run_id: str,
        status: RunStatus,
        outcome: RunOutcome | None = None,
        error: ErrorBody | None = None,
    ) -> None:
        with self.transaction() as db:
            db.execute(
                "UPDATE run SET status = ?, outcome = ?, finished_at = ?, error_code = ?, error_message = ? "
                "WHERE id = ? AND status IN ('queued', 'running')",
                (
                    status,
                    outcome,
                    now().isoformat(),
                    error.code if error else None,
                    error.message if error else None,
                    run_id,
                ),
            )
            self.audit("pipeline", "end_run", run_id, outcome or (error.code if error else status))

    def update_run(
        self,
        run_id: str,
        *,
        sites_total: int | None = None,
        sites_fixed: int | None = None,
        label: str | None = None,
        detected_version: DetectedVersion | None = None,
    ) -> None:
        with self.transaction() as db:
            db.execute(
                "UPDATE run SET sites_total = coalesce(?, sites_total), "
                "sites_fixed = coalesce(?, sites_fixed), label = coalesce(?, label), "
                "detected_version = coalesce(?, detected_version) WHERE id = ?",
                (
                    sites_total,
                    sites_fixed,
                    label,
                    detected_version.model_dump_json() if detected_version else None,
                    run_id,
                ),
            )

    def narrow_run(self, run_id: str, repo: Repo) -> None:
        """Replace the run's copy of its repository, after a permission was withdrawn."""
        with self.transaction() as db:
            db.execute("UPDATE run SET repo_body = ? WHERE id = ?", (repo.model_dump_json(), run_id))

    def restart_run(self, run_id: str) -> None:
        """Forget all stages. Used when the base branch moved under us. Money already spent stays counted."""
        with self.transaction() as db:
            db.execute(
                "UPDATE stage SET status = 'pending', started_at = NULL, finished_at = NULL, "
                "detail = NULL, artifact = NULL WHERE run_id = ?",
                (run_id,),
            )
            db.execute(
                "UPDATE run SET restarts = restarts + 1, label = NULL, sites_total = 0, sites_fixed = 0 "
                "WHERE id = ?",
                (run_id,),
            )

    # --- stages ---

    def stages(self, run_id: str) -> dict[StageName, StageView]:
        rows = {row["name"]: row for row in self._all("SELECT * FROM stage WHERE run_id = ?", run_id)}
        if not rows:
            raise NotFound(run_id)
        return {
            name: StageView(
                name=name,
                status=rows[name]["status"],
                started_at=rows[name]["started_at"],
                finished_at=rows[name]["finished_at"],
                detail=rows[name]["detail"],
                artifact_sha256=rows[name]["artifact"],
            )
            for name in STAGE_NAMES
        }

    def start_stage(self, run_id: str, name: StageName) -> None:
        with self.transaction() as db:
            db.execute(
                "UPDATE stage SET status = 'running', started_at = ?, finished_at = NULL, detail = NULL "
                "WHERE run_id = ? AND name = ?",
                (now().isoformat(), run_id, name),
            )

    def reset_stage(self, run_id: str, name: StageName) -> None:
        """After an orderly stop, so that the next start does not take the stage for one that crashed."""
        with self.transaction() as db:
            db.execute(
                "UPDATE stage SET status = 'pending', started_at = NULL WHERE run_id = ? AND name = ?",
                (run_id, name),
            )

    def count_interruption(self, run_id: str, name: StageName) -> int:
        """Record that the process died during this stage, and say how often that has happened."""
        action = f"interrupted_{name}"
        with self.transaction():
            self.audit("pipeline", action, run_id)
            row = self._one(
                "SELECT count(*) AS n FROM audit WHERE action = ? AND subject = ?", action, run_id
            )
        return int(row["n"]) if row is not None else 1

    def finish_stage(
        self,
        run_id: str,
        name: StageName,
        status: str,
        detail: str | None = None,
        artifact: str | None = None,
    ) -> None:
        with self.transaction() as db:
            db.execute(
                "UPDATE stage SET status = ?, finished_at = ?, detail = ?, artifact = ? "
                "WHERE run_id = ? AND name = ?",
                (status, now().isoformat(), detail, artifact, run_id, name),
            )

    # --- model calls ---

    def reserve_llm_call(self, call_id: str, run_id: str | None, worst_case_micro_usd: int) -> None:
        """Counted at the worst case until settled, so a crash during a call cannot hide its cost."""
        with self.transaction() as db:
            db.execute(
                "INSERT INTO llm_call (id, run_id, cost_micro_usd, created_at) VALUES (?, ?, ?, ?)",
                (call_id, run_id, worst_case_micro_usd, now().isoformat()),
            )

    def settle_llm_call(self, call_id: str, actual_micro_usd: int) -> None:
        with self.transaction() as db:
            db.execute(
                "UPDATE llm_call SET cost_micro_usd = ?, settled = 1 WHERE id = ?",
                (actual_micro_usd, call_id),
            )

    def describe_llm_call(
        self,
        call_id: str,
        *,
        role: str,
        model: str,
        request_hash: str,
        stop_reason: str,
        input_tokens: int,
        output_tokens: int,
    ) -> None:
        with self.transaction() as db:
            db.execute(
                "UPDATE llm_call SET role = ?, model = ?, request_hash = ?, stop_reason = ?, "
                "input_tokens = ?, output_tokens = ? WHERE id = ?",
                (role, model, request_hash, stop_reason, input_tokens, output_tokens, call_id),
            )

    def model_usage(self, run_id: str) -> ModelUsage | None:
        row = self._one(
            "SELECT count(*) AS calls, coalesce(sum(input_tokens), 0) AS input, "
            "coalesce(sum(output_tokens), 0) AS output, coalesce(sum(cost_micro_usd), 0) AS cost "
            "FROM llm_call WHERE run_id = ?",
            run_id,
        )
        if row is None or row["calls"] == 0:
            return None
        return ModelUsage(
            calls=row["calls"],
            input_tokens=row["input"],
            output_tokens=row["output"],
            cost_micro_usd=row["cost"],
        )

    # --- deliveries ---

    def save_delivery(self, run_id: str, delivery: Delivery, draft_artifact: str) -> None:
        """One row per change key, holding what GitHub has. It is not replaced by a later dry run, nor by a
        later draft that was not sent because an earlier one is there. The audit log gets every result."""
        with self.transaction() as db:
            parts = [delivery.mode, delivery.state, branch_for(delivery.change_key), delivery.url or ""]
            self.audit("pipeline", "delivery", run_id, " ".join(parts).rstrip())
            row = self._one("SELECT * FROM delivery WHERE change_key = ?", delivery.change_key)
            old = _delivery_record(row) if row is not None else None
            if old is not None and old.delivery.mode == "github":
                if delivery.mode == "dry_run":
                    return
                was_sent = old.delivery.state != "blocked" or old.delivery.url is not None
                if was_sent and old.draft_artifact != draft_artifact:
                    if delivery.state == "blocked" or delivery.state == old.delivery.state:
                        return
                    if old.delivery.state != "branch_pushed":
                        run_id, draft_artifact = old.run_id, old.draft_artifact
                        delivery = delivery.model_copy(update={"detail": None})
            db.execute(
                "INSERT OR REPLACE INTO delivery VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    delivery.change_key,
                    run_id,
                    delivery.mode,
                    delivery.state,
                    delivery.url,
                    delivery.detail,
                    draft_artifact,
                    now().isoformat(),
                ),
            )

    def deliveries(self) -> list[DeliveryRecord]:
        rows = self._all("SELECT * FROM delivery ORDER BY updated_at DESC")
        return [_delivery_record(row) for row in rows]

    def delivery_of_run(self, run_id: str) -> DeliveryRecord | None:
        row = self._one("SELECT * FROM delivery WHERE run_id = ?", run_id)
        return _delivery_record(row) if row is not None else None


def _delivery_record(row: sqlite3.Row) -> DeliveryRecord:
    return DeliveryRecord(
        run_id=row["run_id"],
        delivery=Delivery(
            change_key=row["change_key"],
            mode=row["mode"],
            state=row["state"],
            url=row["url"],
            detail=row["detail"],
        ),
        draft_artifact=row["draft_artifact"],
    )


def read_release(artifact: str) -> Release:
    """A saved release. Raises ReleaseOutdated for one without the identity of its two artifacts."""
    data = artifacts().get(artifact)
    try:
        return Release.model_validate_json(data)
    except ValidationError:
        saved = json.loads(data)
        if isinstance(saved, dict) and not {"from_identity", "to_identity"} & saved.keys():
            raise ReleaseOutdated(
                "This release was saved before we checked which package and version its files are. "
                "Compare the two versions again, then approve the changes again"
            ) from None
        raise


def _error(row: sqlite3.Row) -> ErrorBody | None:
    if row["error_code"] is None:
        return None
    return ErrorBody(code=row["error_code"], message=row["error_message"])


def _detection(row: sqlite3.Row) -> Detection:
    return Detection(
        id=row["id"],
        provider=row["provider"],
        from_version=row["from_version"],
        to_version=row["to_version"],
        status=row["status"],
        created_at=row["created_at"],
        release_id=row["release_id"],
        error=_error(row),
    )


def _run_record(row: sqlite3.Row) -> RunRecord:
    repo = Repo.model_validate_json(row["repo_body"])
    version = row["detected_version"]
    return RunRecord(
        summary=RunSummary(
            id=row["id"],
            repo_id=repo.id,
            repo_name=repo.name,
            release_id=row["release_id"],
            provider=row["provider"],
            package=row["package"],
            from_version=row["from_version"],
            to_version=row["to_version"],
            status=row["status"],
            outcome=row["outcome"],
            label=row["label"],
            created_at=row["created_at"],
            finished_at=row["finished_at"],
            sites_total=row["sites_total"],
            sites_fixed=row["sites_fixed"],
            cost_micro_usd=row["cost"],
        ),
        repo=repo,
        release_artifact=row["release_artifact"],
        error=_error(row),
        detected_version=DetectedVersion.model_validate_json(version) if version else None,
        restarts=row["restarts"],
    )


class ProcessLock:
    """Lets one process at a time run jobs on this data folder. The system frees it if the process dies."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._file = path.open("a+b")

    def acquire(self) -> bool:
        try:
            if sys.platform == "win32":
                import msvcrt

                self._file.seek(0)
                msvcrt.locking(self._file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        return True

    def release(self) -> None:
        self._file.close()
