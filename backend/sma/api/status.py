"""What is on, what is off, and why. Shared by the status route and `doctor`."""

import os
import platform
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from sma import __version__
from sma.config import Settings
from sma.contracts import ModelStatus, NetworkStatus, PublishStatus, StatusResponse, ToolStatus
from sma.db import Database
from sma.pipeline import find_node

type Tools = tuple[ToolStatus, ...]


def find_tools(root: Path) -> Tools:
    """Starts each tool once to read its version, so call it at startup and keep the result."""
    return (
        ToolStatus(name="python", available=True, version=platform.python_version()),
        _node(root),
        _oasdiff(root),
    )


def _node(root: Path) -> ToolStatus:
    program = find_node()
    if program is None:
        return ToolStatus(name="node", available=False, detail="Not installed. TypeScript cannot be scanned")
    version = _version([program, "--version"])
    if version is None:
        return ToolStatus(name="node", available=False, detail="Found, but it does not start")
    if not (root / "tsworker" / "node_modules" / "ts-morph").is_dir():
        detail = "Run `npm ci` in tsworker/ to scan TypeScript"
        return ToolStatus(name="node", available=True, version=version.lstrip("v"), detail=detail)
    return ToolStatus(name="node", available=True, version=version.lstrip("v"))


def _oasdiff(root: Path) -> ToolStatus:
    folder = root / "tsworker" / "node_modules" / "@oasdiff"
    names = ("oasdiff.exe", "oasdiff")
    program = next(
        (path for name in names for path in sorted(folder.glob(f"*/**/{name}")) if path.is_file()), None
    )
    version = _version([str(program), "--version"]) if program is not None else None
    if version is None:
        reason = "Not installed" if program is None else "Blocked or broken on this machine"
        return ToolStatus(name="oasdiff", available=False, detail=f"{reason}; it is only a cross-check")
    return ToolStatus(name="oasdiff", available=True, version=version.split()[-1])


def _version(command: list[str]) -> str | None:
    env = {name: os.environ[name] for name in ("SYSTEMROOT", "PATH") if name in os.environ}
    try:
        done = subprocess.run(
            command, capture_output=True, text=True, timeout=10, env=env, stdin=subprocess.DEVNULL, check=True
        )
    except (OSError, subprocess.SubprocessError):
        return None
    line = done.stdout.strip().splitlines()
    return line[0][:100] if line else None


def model_status(settings: Settings) -> ModelStatus:
    detail = (
        "Used only where a repository allows it"
        if settings.has_model
        else "No API key. Sites that need a model are listed, not fixed"
    )
    return ModelStatus(available=settings.has_model, model_id=settings.model_id, detail=detail)


def publish_status(settings: Settings) -> PublishStatus:
    if settings.publish == "dry_run":
        return PublishStatus(mode="dry_run", detail="Dry run. Nothing is sent to GitHub")
    missing = []
    if not settings.has_github_credentials:
        missing.append("GitHub App credentials")
    if not settings.github_allowlist:
        missing.append("a repository in SMA_GITHUB_ALLOWLIST")
    if missing:
        detail = f"Dry run. GitHub mode was asked for but lacks {' and '.join(missing)}"
        return PublishStatus(mode="dry_run", detail=detail)
    return PublishStatus(
        mode="github", detail="Pull requests are opened for allowlisted repositories that allow publishing"
    )


def _last_fetch(folder: Path) -> datetime | None:
    times = [path.stat().st_mtime for path in folder.iterdir() if path.is_file()] if folder.is_dir() else []
    return datetime.fromtimestamp(max(times), UTC) if times else None


def status_response(db: Database, settings: Settings, tools: Tools) -> StatusResponse:
    running = (record.summary for record in db.runs() if record.summary.status in ("running", "queued"))
    active = min(running, key=lambda run: (run.status != "running", run.created_at), default=None)
    return StatusResponse(
        app_version=__version__,
        model=model_status(settings),
        publish=publish_status(settings),
        test_execution=settings.test_execution,
        network=NetworkStatus(offline=settings.offline, files_fetched_at=_last_fetch(settings.spec_cache)),
        kill_switch=db.kill_switch(),
        tools=tools,
        active_run_id=active.id if active is not None else None,
    )
