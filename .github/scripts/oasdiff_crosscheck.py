"""CI only: compare our OpenAPI diff with oasdiff. Run from `backend/`.

The product treats a missing oasdiff as a note. Here it must be present, so this check cannot pass by
doing nothing.
"""

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from sma.contracts import sha256_hex  # noqa: E402
from sma.detect import build_release  # noqa: E402
from sma.interfaces import set_artifact_store  # noqa: E402

SPECS = ROOT / "fixtures" / "specs" / "acmepay"
OLD, NEW = "2026-01-15", "2026-10-01"


class FolderStore:
    def __init__(self, folder: str) -> None:
        self._folder = Path(folder)

    def put(self, data: bytes) -> str:
        key = sha256_hex(data)
        (self._folder / key).write_bytes(data)
        return key

    def get(self, sha256: str) -> bytes:
        return (self._folder / sha256).read_bytes()


def main() -> int:
    with tempfile.TemporaryDirectory() as folder:
        set_artifact_store(FolderStore(folder))
        release = build_release(
            "acmepay",
            OLD,
            NEW,
            SPECS / f"openapi-{OLD}.yaml",
            SPECS / f"openapi-{NEW}.yaml",
        )
    notes = [note for note in release.crosscheck_notes if "oasdiff" in note]
    missed = [item for change in release.changes for item in change.evidence if item.source == "oasdiff"]
    lines = [*notes, *(f"missed by our diff: {item.excerpt}" for item in missed)]
    print("\n".join(lines) or "no cross-check note")
    ran = any(note.startswith("oasdiff listed") for note in notes)
    return 0 if ran and not missed else 1


if __name__ == "__main__":
    os.environ.pop("OASDIFF_CONFIG", None)
    raise SystemExit(main())
