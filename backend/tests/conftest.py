"""Shared fixtures. Each module keeps its own fixtures in its own test folder."""

import hashlib
from collections.abc import Iterator
from pathlib import Path

import pytest

from sma.errors import ArtifactMissing
from sma.interfaces import set_artifact_store

ROOT = Path(__file__).resolve().parents[2]


class MemoryStore:
    def __init__(self) -> None:
        self._data: dict[str, bytes] = {}

    def put(self, data: bytes) -> str:
        key = hashlib.sha256(data).hexdigest()
        self._data[key] = data
        return key

    def get(self, sha256: str) -> bytes:
        try:
            return self._data[sha256]
        except KeyError:
            raise ArtifactMissing(sha256) from None


@pytest.fixture
def store() -> Iterator[MemoryStore]:
    """An empty in-memory artifact store, active for one test."""
    memory = MemoryStore()
    set_artifact_store(memory)
    yield memory
    set_artifact_store(None)


@pytest.fixture(scope="session")
def samples_dir() -> Path:
    return ROOT / "fixtures" / "samples"
