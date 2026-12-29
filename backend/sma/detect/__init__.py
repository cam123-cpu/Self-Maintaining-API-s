"""Provider flow: two files in, one Release out (docs/ARCHITECTURE.md section 4.1)."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from sma.contracts import Release

__all__ = ["build_release", "release_files"]


# Imports are inside the functions because the child process loads this package without pydantic or httpx2.
def build_release(
    provider: str, from_version: str, to_version: str, old_path: Path, new_path: Path
) -> Release:
    """See `interfaces.DetectModule`."""
    from sma.detect.release import build

    return build(provider, from_version, to_version, old_path, new_path)


def release_files(
    provider: str, from_version: str, to_version: str, cache_dir: Path, offline: bool = False
) -> tuple[Path, Path]:
    """Find or fetch the two catalog files for `build_release`. Raises UnknownProvider or FetchError."""
    from sma.detect import fetch

    return fetch.release_files(provider, from_version, to_version, cache_dir, offline)
