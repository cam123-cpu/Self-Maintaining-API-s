"""These start real child processes, on small repositories written here."""

import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

import pytest

from sma.contracts import Snapshot, SnapshotFile, SuiteResult, compute_snapshot_id, compute_tree_sha
from sma.errors import RunnerError, RunnerRefused
from sma.interfaces import artifacts
from sma.scan.nodeworker import find_node
from sma.verify import allowlist, runner
from sma.verify.process import run_and_reap
from sma.verify.runner import FixtureRunner, _node_cases, _unique_name

pytestmark = pytest.mark.usefixtures("store")
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")


def snapshot(files: dict[str, str]) -> Snapshot:
    items = tuple(
        SnapshotFile(path=path, size=len(text.encode()), mode="100644", sha256=artifacts().put(text.encode()))
        for path, text in sorted(files.items())
    )
    return Snapshot(
        id=compute_snapshot_id("repo_x", "main", None, items), repo_id="repo_x", base_ref="main", files=items
    )


def run(files: dict[str, str], timeout_s: int = 60) -> SuiteResult:
    source = snapshot(files)
    return FixtureRunner(frozenset({compute_tree_sha(source.files)})).run(source, source, timeout_s)


def statuses(result: SuiteResult) -> dict[str, str]:
    return {case.name: case.status for case in result.cases}


def lines(result: SuiteResult) -> dict[str, tuple[int, ...]]:
    return {item.path: item.lines for item in result.executed}


SHOP = "def fee(p):\n    if p is None:\n        return 0\n    return p['fee']\n"


def test_pytest_run_is_recorded_per_test(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "canary")
    result = run(
        {
            "app/__init__.py": "",
            "app/shop.py": SHOP,
            "tests/test_shop.py": (
                "import os, pytest\n"
                "from app.shop import fee\n"
                "@pytest.mark.parametrize('n', [1, 2])\n"
                "def test_fee(n):\n    assert fee({'fee': n}) == n\n"
                "def test_bad():\n    assert fee({'fee': 1}) == 2\n"
                "@pytest.mark.skip\ndef test_later():\n    pass\n"
                "def test_no_secrets():\n"
                "    assert 'ANTHROPIC_API_KEY' not in os.environ and 'PATH' not in os.environ\n"
                "@pytest.fixture\ndef broken():\n    yield\n    raise ValueError\n"
                "def test_teardown(broken):\n    pass\n"
            ),
        }
    )
    assert statuses(result) == {
        "tests/test_shop.py::test_fee[1]": "passed",
        "tests/test_shop.py::test_fee[2]": "passed",
        "tests/test_shop.py::test_bad": "failed",
        "tests/test_shop.py::test_later": "skipped",
        "tests/test_shop.py::test_no_secrets": "passed",
        "tests/test_shop.py::test_teardown": "failed",
    }
    assert lines(result)["app/shop.py"] == (1, 2, 4)
    assert result.exit_code == 1 and not result.timed_out
    assert str(Path.home()) not in result.command


def test_forged_success_leaves_no_results() -> None:
    result = run({"conftest.py": "import os\nos._exit(0)\n", "test_a.py": "def test_a():\n    pass\n"})
    assert result.exit_code == 0 and result.cases == ()


def test_file_that_does_not_load_is_a_failed_case() -> None:
    result = run({"test_a.py": "def test_a():\n    pass\n", "test_b.py": "import missing_module\n"})
    assert statuses(result)["test_b.py (could not be loaded)"] == "failed"


def test_no_tests_at_all() -> None:
    result = run({"a.py": "x = 1\n"})
    assert result.cases == () and result.exit_code == 5


@needs_node
def test_node_run_is_recorded_per_test() -> None:
    result = run(
        {
            "package.json": '{"type": "module"}\n',
            "src/shop.ts": (
                "export function fee(p: { fee: number } | null): number {\n"
                "  if (p === null) {\n    return 0;\n  }\n  return p.fee;\n}\n"
            ),
            "test/shop.test.ts": (
                'import { describe, it, test } from "node:test";\n'
                'import assert from "node:assert";\n'
                'import { fee } from "../src/shop.ts";\n'
                'describe("fee", () => {\n'
                '  it("reads", () => assert.equal(fee({ fee: 3 }), 3));\n'
                '  it.skip("later", () => {});\n});\n'
                'test("bad", () => assert.fail());\n'
                'test("env", () => assert.equal(process.env.PATH, undefined));\n'
            ),
            "test/exits.test.ts": "process.exit(0);\n",
            "test/throws.test.ts": 'throw new Error("no");\n',
        }
    )
    assert statuses(result) == {
        "test/shop.test.ts > fee > reads": "passed",
        "test/shop.test.ts > fee > later": "skipped",
        "test/shop.test.ts > bad": "failed",
        "test/shop.test.ts > env": "passed",
        "test/throws.test.ts > (could not be run)": "failed",
    }
    assert 5 in lines(result)["src/shop.ts"] and 3 not in lines(result)["src/shop.ts"]
    assert result.exit_code == 1


@needs_node
def test_a_script_line_counts_only_when_all_of_it_ran() -> None:
    body = [
        "// é 😀 characters outside the basic plane are two units for V8",
        "const never = (p) => p.fee;",
        "const called = (p) => p.fee;",
        "function unused(p) { return p.fee; }",
        "const pick = (p) => (p ? p.fee : p.cost);",
        "const both = (p) => (p ? p.fee : p.cost);",
        "const guard = (p) => p && p.fee;",
        "function early(p) { if (p) return p.fee; return 0; }",
        "function used(p) { return p.fee; }",
        "const later = [1].filter((p) => p > 1).map((p) => p.fee);",
    ]
    test = (
        'const { test } = require("node:test");\n'
        'const shop = require("../src/shop.cjs");\n'
        'test("a", () => {\n  shop.called({}); shop.pick({}); shop.guard(null); shop.early(null);\n'
        "  shop.used({}); shop.both({}); shop.both(0);\n});\n"
    )
    source = "\n".join([*body, "module.exports = { called, pick, both, guard, early, used };", ""])
    result = run({"src/shop.cjs": source, "test/shop.test.cjs": test})
    assert statuses(result) == {"test/shop.test.cjs > a": "passed"}
    ran = lines(result)["src/shop.cjs"]
    assert {number: number in ran for number in range(2, 11)} == {
        2: False,
        3: True,
        4: False,
        5: False,
        6: True,
        7: False,
        8: False,
        9: True,
        10: False,
    }


def test_same_node_name_twice_keeps_the_worse_result(tmp_path: Path) -> None:
    rows = [
        {"file": str(tmp_path / "a.test.js"), "path": ["x"], "suite": False, "status": status}
        for status in ("failed", "passed")
    ]
    assert _node_cases("\n".join(map(json.dumps, rows)), tmp_path) == {"a.test.js > x": "failed"}
    with pytest.raises(RunnerError):
        _node_cases('{"file":', tmp_path)


def test_long_names_stay_different() -> None:
    first, second = _unique_name("x" * 400 + "a"), _unique_name("x" * 400 + "b")
    assert first != second and len(first) <= 300


def test_only_listed_fixtures_run(tmp_path: Path) -> None:
    marker = tmp_path / "ran"
    fixture = snapshot({"test_a.py": "def test_a():\n    pass\n"})
    runner = FixtureRunner(frozenset({compute_tree_sha(fixture.files)}))
    stranger = snapshot({"test_a.py": f"open({str(marker)!r}, 'w')\n"})
    with pytest.raises(RunnerRefused):
        runner.run(stranger, stranger)
    with pytest.raises(RunnerRefused):
        runner.run(snapshot({"test_a.py": "", "conftest.py": ""}), fixture)
    assert not marker.exists()
    assert runner.is_security_boundary is False
    assert runner.run(snapshot({"test_a.py": "def test_a():\n    assert 0\n"}), fixture).exit_code == 1


def test_timeout_kills_the_whole_tree(tmp_path: Path) -> None:
    """A grandchild whose parent has already gone must die too."""
    beat = tmp_path / "beat"
    beat.write_text("")
    grandchild = f"import time\nwhile True:\n    open({str(beat)!r}, 'a').write('x')\n    time.sleep(0.01)\n"
    child = f"import subprocess, sys\nsubprocess.Popen([sys.executable, '-c', {grandchild!r}])\n"
    parent = (
        f"import subprocess, sys, time\nsubprocess.run([sys.executable, '-c', {child!r}])\n"
        f"while not open({str(beat)!r}).read():\n    time.sleep(0.01)\nopen({str(tmp_path / 'up')!r}, 'w')\n"
        "time.sleep(60)\n"
    )
    env = {"SYSTEMROOT": os.environ.get("SYSTEMROOT", "")}
    result = run_and_reap([sys.executable, "-c", parent], tmp_path, env, timeout_s=3)
    assert (tmp_path / "up").exists(), "the grandchild never started, so this test proves nothing"
    assert result.timed_out and result.exit_code is None and result.duration_ms < 15_000
    size = beat.stat().st_size
    time.sleep(0.1)
    assert beat.stat().st_size == size


def test_program_that_does_not_exist(tmp_path: Path) -> None:
    with pytest.raises(RunnerError):
        run_and_reap([str(tmp_path / "missing.exe")], tmp_path, {}, 1)


def test_hanging_suite_has_no_exit_code() -> None:
    result = run({"test_a.py": "import time\ntime.sleep(60)\n"}, timeout_s=1)
    assert result.timed_out and result.exit_code is None and result.cases == ()


def test_fixture_list_matches_the_fixtures_on_disk() -> None:
    """If this fails after a deliberate change: run `python -m sma.verify.allowlist` and review the diff."""
    listed = json.loads(allowlist.LIST_FILE.read_text(encoding="utf-8"))
    assert listed == allowlist.current_trees()
    assert allowlist.allowed_trees() == frozenset(listed.values())


def test_allowlist_command_hashes_each_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "repos" / "shop").mkdir(parents=True)
    (tmp_path / "repos" / "shop" / "a.py").write_bytes(b"x")
    monkeypatch.setattr(allowlist, "FIXTURES", tmp_path / "repos")
    monkeypatch.setattr(allowlist, "LIST_FILE", tmp_path / "list.json")
    monkeypatch.setattr(allowlist, "set_artifact_store", lambda store: None)
    allowlist.main()
    assert allowlist.allowed_trees() == {compute_tree_sha(snapshot({"a.py": "x"}).files)}


def test_lines_run_only_by_an_expected_failure_do_not_count() -> None:
    result = run(
        {
            "shop.py": SHOP,
            "test_shop.py": (
                "import pytest\nfrom shop import fee\n"
                "def test_none():\n    assert fee(None) == 0\n"
                "@pytest.mark.xfail\ndef test_fee():\n    assert fee({'fee': 1}) == 2\n"
            ),
        }
    )
    assert lines(result)["shop.py"] == (1, 2, 3)


@needs_node
def test_script_lines_run_only_by_a_test_that_did_not_pass_do_not_count() -> None:
    result = run(
        {
            "src/shop.mjs": "export function a() {\n  return 1;\n}\nexport function b() {\n  return 2;\n}\n",
            "test/shop.test.mjs": (
                'import { test } from "node:test";\nimport { a, b } from "../src/shop.mjs";\n'
                'test("good (1+1)", () => { a(); });\n'
                'test("later [x]", { todo: true }, () => { b(); throw new Error("x"); });\n'
            ),
        }
    )
    assert statuses(result) == {
        "test/shop.test.mjs > good (1+1)": "passed",
        "test/shop.test.mjs > later [x]": "skipped",
    }
    assert 2 in lines(result)["src/shop.mjs"] and 5 not in lines(result)["src/shop.mjs"]


@needs_node
def test_a_lost_test_with_a_repeated_name_shows() -> None:
    text = 'import { test } from "node:test";\n' + 'test("same", () => {});\n' * 2
    assert len(run({"a.test.mjs": text}).cases) == 2
    assert statuses(run({"a.test.mjs": text + 'test("same", () => { throw 1; });\n'})) == {
        "a.test.mjs > same": "failed",
        "a.test.mjs > same (same name, 2)": "failed",
        "a.test.mjs > same (same name, 3)": "failed",
    }


def test_node_is_not_taken_from_the_current_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    name = "node.exe" if sys.platform == "win32" else "node"
    here, there = tmp_path / "here", tmp_path / "there"
    for folder in (here, there):
        folder.mkdir()
        (folder / name).write_bytes(b"")
        (folder / name).chmod(0o755)
    monkeypatch.chdir(here)
    monkeypatch.setenv("PATH", os.pathsep.join([".", "", str(here), str(there)]))
    assert find_node() == str(there / name)
    monkeypatch.setenv("PATH", str(here))
    assert find_node() is None


@needs_node
def test_a_package_file_above_the_work_folder_has_no_effect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "package.json").write_text('{"type": "module"}')
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    result = run({"a.test.js": 'const { test } = require("node:test");\ntest("a", () => {});\n'})
    assert statuses(result) == {"a.test.js > a": "passed"}


def test_only_a_statement_that_ran_to_the_end_counts() -> None:
    """Coverage counts a line as soon as it starts, so a call that only ever failed would look executed."""
    code = """import contextlib


def fails(value):
    raise ValueError(value)


def plain(value):
    return int(
        value,
        base=10,
    )


def handled(value):
    try:
        number = fails(
            value
        )
    except ValueError:
        number = 0
    return number


def nested(value):
    with contextlib.suppress(ValueError):
        ok = [int(item) for item in value]
        ok = max(
            fails(item) for item in ok
        )
    return ok


def stream(value):
    for item in value:
        yield int(item)


async def later(value):
    number = await waiting(value)
    return number


async def waiting(value):
    return fails(value) if value == "x" else int(value)
"""
    tests = """import asyncio

import pytest

from code_ import handled, later, nested, plain, stream


def test_all():
    assert plain("1") == 1
    assert handled("1") == 0
    assert nested("12") == [1, 2]
    assert list(stream("12")) == [1, 2]
    assert asyncio.run(later("1")) == 1


def test_errors():
    with pytest.raises(ValueError):
        plain("x")
    with pytest.raises(ValueError):
        asyncio.run(later("x"))
"""
    ran = lines(run({"code_.py": code, "test_code.py": tests}))["code_.py"]
    text = dict(enumerate(code.splitlines(), start=1))
    assert [text[line].strip() for line in text if line >= 4 and line in ran] == [
        "def fails(value):",
        "def plain(value):",
        "return int(",
        "value,",
        "base=10,",
        "def handled(value):",
        "try:",
        "except ValueError:",
        "number = 0",
        "return number",
        "def nested(value):",
        "with contextlib.suppress(ValueError):",
        "ok = [int(item) for item in value]",
        "return ok",
        "def stream(value):",
        "for item in value:",
        "yield int(item)",
        "async def later(value):",
        "number = await waiting(value)",
        "return number",
        "async def waiting(value):",
        'return fails(value) if value == "x" else int(value)',
    ]


def test_a_call_that_works_only_in_one_test_counts() -> None:
    code = "def read(value):\n    return int(value)\n"
    bad = "import pytest\nfrom code_ import read\n\n\ndef test_bad():\n"
    bad += '    with pytest.raises(ValueError):\n        read("x")\n'
    good = '\n\ndef test_good():\n    assert read("1") == 1\n'
    assert 2 not in lines(run({"code_.py": code, "test_code.py": bad}))["code_.py"]
    assert 2 in lines(run({"code_.py": code, "test_code.py": bad + good}))["code_.py"]


@needs_node
def test_a_command_line_that_would_be_too_long_costs_only_the_lines(monkeypatch: pytest.MonkeyPatch) -> None:
    text = 'import { test } from "node:test";\ntest("a", () => {});\ntest.skip("b", () => {});\n'
    assert run({"a.test.mjs": text}).executed != ()
    monkeypatch.setattr(runner, "MAX_COMMAND_LINE", 10)
    result = run({"a.test.mjs": text})
    assert statuses(result) == {"a.test.mjs > a": "passed", "a.test.mjs > b": "skipped"}
    assert result.executed == ()


def test_the_number_of_a_repeated_long_name_is_kept() -> None:
    long = "x" * runner.MAX_NAME
    names = list(runner._by_name([(long, "passed"), (long, "failed"), ("y", "passed")]))
    assert len(names) == 3 and max(map(len, names)) <= runner.MAX_NAME
    assert [name for name in names if runner.is_repeat(name)] == [names[2]]
