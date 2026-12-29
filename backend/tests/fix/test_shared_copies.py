"""`fix` may not import `scan`, so a few files exist twice. They must stay the same."""

from pathlib import Path

import pytest

SMA = Path(__file__).resolve().parents[2] / "sma"


@pytest.mark.parametrize("name", ["nodeworker.py", "pycalls.py", "pysource.py"])
def test_copies_are_identical(name: str) -> None:
    assert (SMA / "fix" / name).read_bytes() == (SMA / "scan" / name).read_bytes()
