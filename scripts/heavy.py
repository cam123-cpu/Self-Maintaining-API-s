"""Run one heavy command at a time on this machine: python scripts/heavy.py npm test

Waits for a lock shared by every process in this checkout. The operating system
releases the lock if the holder dies, so a crash cannot leave it stuck.
"""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

LOCK = Path(__file__).resolve().parent.parent / ".sma" / "heavy.lock"


def acquire(handle) -> bool:
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    LOCK.parent.mkdir(exist_ok=True)
    with LOCK.open("a+b") as handle:
        started = time.monotonic()
        while not acquire(handle):
            time.sleep(0.5)
        waited = time.monotonic() - started
        if waited > 1:
            print(f"[heavy] waited {waited:.0f}s", file=sys.stderr)
        program = shutil.which(sys.argv[1]) or sys.argv[1]
        return subprocess.run([program, *sys.argv[2:]]).returncode


if __name__ == "__main__":
    raise SystemExit(main())
