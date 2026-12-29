"""The optional cross-check, with a small Python script in the place of the real program."""

import json
import sys
from pathlib import Path

import pytest

from sma.detect import oasdiff
from sma.detect.findings import Finding
from sma.detect.oasdiff import CrossCheck, cross_check

OURS = [Finding("response.field_removed", "conditional", "GET", "/known", "/a", "response")]


def run(tmp_path: Path, script: str) -> CrossCheck:
    program = tmp_path / "fake.py"
    program.write_text(script, encoding="utf-8")
    return cross_check(tmp_path / "old", tmp_path / "new", OURS, [sys.executable, "-I", str(program)])


def entry(path: str, level: object) -> dict[str, object]:
    return {"id": "removed", "text": "gone", "level": level, "operation": "get", "path": path}


def test_only_missed_breaking_operations_are_added(tmp_path: Path) -> None:
    entries = [entry("/known", 3), entry("/new", 3), entry("/new", 2), entry("/info", 1), entry("/odd", "3")]
    result = run(tmp_path, f"print({json.dumps(entries)!r})")
    assert [(item.method, item.path, item.kind) for item in result.missed] == [("GET", "/new", "unknown")]
    assert "5 changes" in result.note and "1 operation(s)" in result.note


def test_arguments_and_empty_folder(tmp_path: Path) -> None:
    script = (
        "import os, sys\n"
        "ok = '--allow-external-refs=false' in sys.argv and sys.argv[1] == 'changelog'\n"
        "ok = ok and not os.listdir() and 'OASDIFF_CONFIG' not in os.environ\n"
        "print('[]' if ok else 'wrong')\n"
    )
    assert run(tmp_path, script) == CrossCheck("oasdiff listed 0 changes")


@pytest.mark.parametrize("script", ["raise SystemExit(123)", "print('{')", "print('{}')"])
def test_unusable_output_is_a_note(tmp_path: Path, script: str) -> None:
    result = run(tmp_path, script)
    assert "no usable result" in result.note and not result.missed


def test_missing_program_is_a_note(tmp_path: Path) -> None:
    assert cross_check(tmp_path, tmp_path, OURS, ["sma-no-such-program"]) == CrossCheck(
        "oasdiff not available"
    )


def test_timeout_is_a_note(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(oasdiff, "TIMEOUT_S", 0.5)
    assert "did not finish" in run(tmp_path, "import time; time.sleep(20)").note
