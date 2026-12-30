"""Run one parsing job in a child process that can be killed."""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from sma import errors
from sma.errors import DetectError, InputLimitExceeded

CHILD = Path(__file__).with_name("child.py")
DEFAULT_TIMEOUT_S = 180
DEFAULT_MAX_MEMORY = 1_500_000_000
_ERRORS: dict[str, type[DetectError]] = {
    kind.code: kind
    for kind in (
        errors.ArtifactIdentityError,
        errors.InvalidSpec,
        errors.InputLimitExceeded,
        errors.ReferenceRefused,
        DetectError,
    )
}


def run_job(
    job: dict[str, Any], timeout_s: float = DEFAULT_TIMEOUT_S, max_memory: int = DEFAULT_MAX_MEMORY
) -> dict[str, Any]:
    """The child's reply. Raises the child's DetectError, or one of ours if it died or ran out of time."""
    try:
        done = subprocess.run(
            [sys.executable, "-I", str(CHILD)],
            input=json.dumps({**job, "max_memory": max_memory}).encode(),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=empty_environment(),
            cwd=job["work_dir"],
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise InputLimitExceeded(f"reading the files took longer than {timeout_s:g} seconds") from None
    try:
        reply = json.loads(done.stdout)
    except ValueError:
        raise DetectError(f"the reader process stopped with exit code {done.returncode}") from None
    if not reply["ok"]:
        raise _ERRORS.get(reply["code"], DetectError)(reply["message"])
    return dict(reply)


def empty_environment() -> dict[str, str]:
    """Nothing from our own environment, except what Windows needs to start a program."""
    return {name: os.environ[name] for name in ("SYSTEMROOT",) if name in os.environ}
