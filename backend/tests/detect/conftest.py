"""Fixtures for the detection tests."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))  # for detect_helpers; importlib mode does not add it


@pytest.fixture
def no_oasdiff(monkeypatch: pytest.MonkeyPatch) -> None:
    """Detection tests must not depend on whether this machine can start oasdiff."""
    from sma.detect import release

    monkeypatch.setattr(release, "_oasdiff_command", lambda: ["sma-no-such-program"])
