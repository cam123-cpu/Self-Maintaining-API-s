"""The child process: limits, errors and an empty environment."""

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from detect_helpers import fields, operation, spec

from sma.detect import isolate
from sma.detect.isolate import empty_environment, run_job
from sma.errors import DetectError, InputLimitExceeded, InvalidSpec, ReferenceRefused


def job(folder: Path, old: bytes, new: bytes, **extra: Any) -> dict[str, Any]:
    sources = {}
    for name, data in (("old", old), ("new", new)):
        path = folder / f"{name}.json"
        path.write_bytes(data)
        expected = {"identity": "declared", "name": "t", "title": "t", "version": "1", "base_urls": []}
        sources[name] = {
            "path": str(path),
            "sha256": hashlib.sha256(data).hexdigest(),
            "expected": expected,
        }
    return {"kind": "openapi", "import_name": None, "probes": [], "work_dir": str(folder), **sources, **extra}


def encoded(**props: Any) -> bytes:
    return json.dumps(spec({"/a": {"get": operation(response=fields(**props))}})).encode()


def test_finds_a_change_and_answers_questions(tmp_path: Path) -> None:
    probes = [("GET", "/a", "response", "/b"), ("GET", "/a", "response", "/c")]
    old, new = encoded(b={"type": "string"}), encoded(c={"type": "integer"})
    reply = run_job(job(tmp_path, old, new, probes=probes))
    assert [item["pointer"] for item in reply["findings"]] == ["/b"]
    assert reply["probes"] == [[True, False], [False, True]]


@pytest.mark.parametrize(
    ("data", "error"),
    [
        (b"{", InvalidSpec),
        (json.dumps(spec({"/a": {"$ref": "http://169.254.169.254/x"}})).encode(), ReferenceRefused),
        (b'{"openapi": "3.1.0", "a":' + b"[" * 100_000, InputLimitExceeded),
    ],
)
def test_errors_keep_their_type(tmp_path: Path, data: bytes, error: type[DetectError]) -> None:
    with pytest.raises(error):
        run_job(job(tmp_path, data, encoded()))


def test_time_limit_kills_the_child(tmp_path: Path) -> None:
    with pytest.raises(InputLimitExceeded, match="longer than"):
        run_job(job(tmp_path, encoded(), encoded()), timeout_s=0.01)


def test_memory_limit(tmp_path: Path) -> None:
    big = json.dumps({**spec({}), "x": [[] for _ in range(1_500_000)]}).encode()
    with pytest.raises(InputLimitExceeded, match="memory"):
        run_job(job(tmp_path, big, encoded()), max_memory=60_000_000)


def test_a_child_that_dies_is_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    script = tmp_path / "dies.py"
    script.write_text("raise SystemExit(3)", encoding="utf-8")
    monkeypatch.setattr(isolate, "CHILD", script)
    with pytest.raises(DetectError, match="exit code 3"):
        run_job(job(tmp_path, encoded(), encoded()))


def test_a_file_that_changed_is_an_error(tmp_path: Path) -> None:
    work = job(tmp_path, encoded(), encoded())
    (tmp_path / "new.json").write_bytes(b"{}")
    with pytest.raises(DetectError, match="changed"):
        run_job(work)


def test_environment_has_no_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-real-value")
    assert set(empty_environment()) <= {"SYSTEMROOT"}
