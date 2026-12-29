"""Optional second opinion from oasdiff. Its absence is a note, never a failure.

It lists what oasdiff reports as breaking for an operation where our own diff has nothing at all.
"""

import json
import platform
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sma.detect.findings import Finding
from sma.detect.isolate import empty_environment

TIMEOUT_S = 120
SOFT_MEMORY_LIMIT = "700MiB"  # it used 1.1 GB on GitHub's 15 MB files without one
MAX_OUTPUT_BYTES = 50_000_000
_PACKAGES = Path(__file__).resolve().parents[3] / "tsworker" / "node_modules" / "@oasdiff"
_WARNING = 2  # 1 is information, 3 is an error


@dataclass(frozen=True)
class CrossCheck:
    note: str
    missed: tuple[Finding, ...] = ()


def installed_command() -> list[str]:
    """The pinned binary from the npm package. A binary on PATH is not pinned, so it is not used."""
    machine = {"amd64": "x64", "x86_64": "x64", "aarch64": "arm64"}.get(platform.machine().lower(), "arm64")
    system = {"win32": f"win32-{machine}", "darwin": "darwin"}.get(sys.platform, f"linux-{machine}")
    name = "oasdiff.exe" if sys.platform == "win32" else "oasdiff"
    return [str(_PACKAGES / f"oasdiff-{system}" / "bin" / name)]


def cross_check(old: Path, new: Path, ours: Sequence[Finding], command: Sequence[str]) -> CrossCheck:
    arguments = ["changelog", str(old), str(new), "-f", "json", "--allow-external-refs=false",
                 "--stability-level", "draft"]  # fmt: skip
    environment = {**empty_environment(), "GOMEMLIMIT": SOFT_MEMORY_LIMIT}
    try:
        # An empty folder and environment: oasdiff loads configuration from both.
        with tempfile.TemporaryDirectory() as empty:
            done = subprocess.run(
                [*command, *arguments], cwd=empty, env=environment,
                capture_output=True, timeout=TIMEOUT_S, check=False,
            )  # fmt: skip
    except subprocess.TimeoutExpired:
        return CrossCheck(f"oasdiff did not finish in {TIMEOUT_S} seconds")
    except OSError:
        return CrossCheck("oasdiff not available")
    entries = _entries(done.stdout) if done.returncode == 0 else None
    if entries is None:
        return CrossCheck(f"oasdiff gave no usable result (exit code {done.returncode})")
    return _compare(entries, ours)


def _entries(output: bytes) -> list[dict[str, Any]] | None:
    if len(output) > MAX_OUTPUT_BYTES:
        return None
    try:
        value = json.loads(output or b"[]")
    except ValueError:
        return None
    if value is None:
        return []
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else None


def _compare(entries: list[dict[str, Any]], ours: Sequence[Finding]) -> CrossCheck:
    known = {(item.method, item.path) for item in ours}
    missed: dict[tuple[str, str], Finding] = {}
    for entry in entries:
        method, path, level = entry.get("operation"), entry.get("path"), entry.get("level")
        if not isinstance(method, str) or not isinstance(path, str) or not isinstance(level, int):
            continue
        key = (method.upper(), path)
        if level >= _WARNING and key not in known and key not in missed:
            text = f"oasdiff: {entry.get('text') or entry.get('id')}"
            missed[key] = Finding("unknown", "unknown", *key, pointer="#/oasdiff", before=text)
    note = f"oasdiff listed {len(entries)} changes"
    if missed:
        note += (
            f"; {len(missed)} operation(s) it calls breaking are not in our diff and were added as unknown"
        )
    return CrossCheck(note, tuple(missed.values()))
