"""Run one child process and always leave nothing of it behind.

This limits accidents. It is not a sandbox: only our own fixtures may run here.
"""

import os
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from sma.errors import RunnerError

if sys.platform == "win32":
    from sma.verify import windows_job
else:
    import signal


@dataclass(frozen=True)
class Finished:
    exit_code: int | None  # None when we killed it
    timed_out: bool
    duration_ms: int


def run_and_reap(argv: Sequence[str], cwd: Path, env: Mapping[str, str], timeout_s: float) -> Finished:
    """Output is discarded: results come from files, so a chatty or fake report cannot matter."""
    started = time.monotonic()
    if sys.platform == "win32":
        exit_code = _run_windows(argv, cwd, env, timeout_s)
    else:
        exit_code = _run_posix(argv, cwd, env, timeout_s)
    elapsed = int((time.monotonic() - started) * 1000)
    return Finished(exit_code=exit_code, timed_out=exit_code is None, duration_ms=elapsed)


def _wait(process: subprocess.Popen[bytes], timeout_s: float) -> int | None:
    try:
        return process.wait(timeout_s)
    except subprocess.TimeoutExpired:
        return None


if sys.platform == "win32":

    def _run_windows(argv: Sequence[str], cwd: Path, env: Mapping[str, str], timeout_s: float) -> int | None:
        # Started suspended, so it cannot create a child before it is inside the job.
        flags = windows_job.CREATE_SUSPENDED | subprocess.CREATE_NO_WINDOW
        with windows_job.Job() as job:
            try:
                process = subprocess.Popen(
                    argv,
                    cwd=cwd,
                    env=dict(env),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=flags,
                )
            except OSError as error:
                raise RunnerError("the test process could not be started") from error
            try:
                job.add_and_resume(process)
                return _wait(process, timeout_s)
            finally:
                job.kill()
                process.kill()
                process.wait()

else:

    def _run_posix(argv: Sequence[str], cwd: Path, env: Mapping[str, str], timeout_s: float) -> int | None:
        try:
            process = subprocess.Popen(
                argv,
                cwd=cwd,
                env=dict(env),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError as error:
            raise RunnerError("the test process could not be started") from error
        try:
            return _wait(process, timeout_s)
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
