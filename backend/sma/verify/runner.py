"""Run the tests of our own fixtures and record the result ourselves.

This is not a security boundary. It refuses every repository whose tree hash is not on the fixture list.
"""

import json
import os
import re
import string
import subprocess
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Any, ClassVar

from sma.contracts import CaseResult, ExecutedLines, Snapshot, SuiteResult, compute_tree_sha, sha256_hex
from sma.errors import RunnerError, RunnerRefused
from sma.interfaces import artifacts
from sma.safety.paths import SCRIPT_SUFFIXES, path_problem
from sma.scan.nodeworker import find_node
from sma.verify.allowlist import allowed_trees
from sma.verify.nodecoverage import node_lines
from sma.verify.process import Finished, run_and_reap

HARNESS = Path(__file__).with_name("harness")
MAX_RESULT_BYTES = 20_000_000
MAX_NAME = 300  # of the contract
MAX_COMMAND_LINE = 30_000  # Windows allows 32,767 characters

_PYTHON_TEST = re.compile(r"(?:test_.*|.*_test)\.py")
_NODE_TEST = re.compile(r"(?:.*[.-_])?test\.[cm]?[jt]s|test-.*\.[cm]?[jt]s")

_REPEAT = re.compile(r" \(same name, [0-9]+\)$")
_PLAIN = frozenset(string.ascii_letters + string.digits + " _")  # nothing here has a meaning in a pattern

Cases = dict[str, str]
Lines = dict[str, set[int]]
_RANK = {"passed": 0, "skipped": 1, "failed": 2}
Suite = Callable[[Path, Path, dict[str, str], float], tuple[str, Finished, Cases, Lines]]


class FixtureRunner:
    __test__: ClassVar[bool] = False  # not a pytest class; the TestRunner protocol asks for it

    def __init__(self, allowed: frozenset[str] | None = None) -> None:
        self._allowed = allowed_trees() if allowed is None else allowed

    @property
    def is_security_boundary(self) -> bool:
        return False

    def run(self, snapshot: Snapshot, original: Snapshot, timeout_s: int = 600) -> SuiteResult:
        if compute_tree_sha(original.files) not in self._allowed:
            raise RunnerRefused("only the tests of our own fixtures may run")
        if [(f.path, f.mode) for f in snapshot.files] != [(f.path, f.mode) for f in original.files]:
            raise RunnerRefused("the patched files are not the fixture's files")
        suites = _suites(file.path for file in snapshot.files)
        # `ignore_cleanup_errors`: Windows may hold a file for a moment after its process was killed.
        with tempfile.TemporaryDirectory(prefix="sma-run-", ignore_cleanup_errors=True) as name:
            base = Path(name).resolve()
            work = base / "repo"
            _write_files(snapshot, work)
            known = {file.path for file in snapshot.files}
            return _run_suites(suites, base, work, known, timeout_s)


def _suites(paths: Iterable[str]) -> list[Suite]:
    python = node = scripts = False
    for path in map(PurePosixPath, paths):
        python = python or _PYTHON_TEST.fullmatch(path.name) is not None
        is_script = path.suffix in SCRIPT_SUFFIXES
        scripts = scripts or is_script
        node = node or (
            is_script and (_NODE_TEST.fullmatch(path.name) is not None or "test" in path.parts[:-1])
        )
    if python or node:
        return [suite for wanted, suite in ((python, _pytest), (node, _node_test)) if wanted]
    # No test found: run the likely tool anyway, so its own answer is on record.
    return [_node_test if scripts else _pytest]


def _run_suites(suites: list[Suite], base: Path, work: Path, known: set[str], timeout_s: int) -> SuiteResult:
    scratch = base / "scratch"
    scratch.mkdir()
    deadline = time.monotonic() + timeout_s
    commands: list[str] = []
    codes: list[int | None] = []
    cases: Cases = {}
    lines: Lines = {}
    duration = 0
    for suite in suites:
        left = max(deadline - time.monotonic(), 0.0)
        command, finished, new_cases, new_lines = suite(base, work, _environment(scratch), left)
        commands.append(command)
        codes.append(finished.exit_code)
        duration += finished.duration_ms
        cases |= new_cases
        for path, numbers in new_lines.items():
            lines.setdefault(path, set()).update(numbers)
    failed = next((code for code in codes if code != 0), 0)
    return SuiteResult(
        command=" && ".join(commands),
        exit_code=None if None in codes else failed,
        timed_out=None in codes,
        duration_ms=duration,
        cases=tuple(
            CaseResult.model_validate({"name": name, "status": status})
            for name, status in sorted(cases.items())
        ),
        executed=tuple(
            ExecutedLines(path=path, lines=tuple(sorted(numbers)))
            for path, numbers in sorted(lines.items())
            if numbers and path in known
        ),
    )


def _write_files(snapshot: Snapshot, work: Path) -> None:
    work.mkdir()
    for file in snapshot.files:
        if path_problem(file.path) is not None:
            raise RunnerRefused("the fixture holds an unsafe path")
        target = work / file.path
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as handle:
            handle.write(artifacts().get(file.sha256))


def _environment(scratch: Path) -> dict[str, str]:
    """Built from nothing, so no key or token of ours can reach a test."""
    env = {
        "HOME": str(scratch),
        "USERPROFILE": str(scratch),
        "TEMP": str(scratch),
        "TMP": str(scratch),
        "TMPDIR": str(scratch),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONHASHSEED": "0",
        "PYTHONUTF8": "1",
        "PYTHONNOUSERSITE": "1",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        "NO_COLOR": "1",
    }
    # Windows needs this to load its own libraries. It holds no secret.
    if "SYSTEMROOT" in os.environ:
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    return env


def _pytest(
    base: Path, work: Path, env: dict[str, str], timeout_s: float
) -> tuple[str, Finished, Cases, Lines]:
    output = base / "pytest.json"
    harness = HARNESS / "pytest_harness.py"
    # -P keeps the harness folder off the import path of the tests.
    argv = [sys.executable, "-P", str(harness), str(work), str(output)]
    finished = run_and_reap(argv, work, env, timeout_s)
    command = "python -P pytest_harness.py . (pytest under coverage)"
    result = _read_json(output) if not finished.timed_out else None
    if result is None or result.get("exit_code") != finished.exit_code:
        return command, finished, {}, {}
    cases = _by_name([(_unique_name(name), status) for name, status in result["cases"].items()])
    # Python reports the start of a module as line 0.
    return (
        command,
        finished,
        cases,
        {path: {n for n in numbers if n > 0} for path, numbers in result["executed"].items()},
    )


def _node_test(
    base: Path, work: Path, env: dict[str, str], timeout_s: float
) -> tuple[str, Finished, Cases, Lines]:
    node = find_node()
    if node is None:
        raise RunnerError("Node.js is not installed")
    # Node looks in the folders above for the nearest package.json, so it finds this one of ours.
    (base / "package.json").write_text("{}\n", encoding="utf-8")

    def arguments(name: str, options: list[str]) -> list[str]:
        reporter = f"--test-reporter={(HARNESS / 'node_reporter.mjs').as_uri()}"
        destination = f"--test-reporter-destination={base / f'{name}.jsonl'}"
        return [node, "--test", reporter, destination, *options]

    def run(name: str, options: list[str], seconds: float) -> tuple[Finished, list[_Row], Path]:
        """Every test process writes the raw counts of V8 to a folder. A report by line would count a function
        on one line as run although nothing called it."""
        results, coverage = base / f"{name}.jsonl", base / f"{name}-coverage"
        settings = {**env, "NODE_V8_COVERAGE": str(coverage)}
        done = run_and_reap(arguments(name, options), work, settings, seconds)
        return done, [] if done.timed_out else _node_rows(_read_text(results), work), coverage

    command = "node --test (with V8 coverage)"
    finished, rows, coverage = run("node", [], timeout_s)
    if finished.timed_out:
        return command, finished, {}, {}
    cases = _by_name([(row.name, row.status) for row in rows])
    if any(row.status != "passed" for row in rows):
        # V8 counts per process, so the lines of a test that did not pass are only left out by running the
        # others without it.
        left_out = {row.own_name for row in rows if row.status != "passed"}
        options = [f"--test-skip-pattern={_exactly(name)}" for name in sorted(left_out)]
        if len(subprocess.list2cmdline(arguments("node-passed", options))) > MAX_COMMAND_LINE:
            return command, finished, cases, {}  # the results stand, but nothing is known about the lines
        again, rows, coverage = run("node-passed", options, timeout_s - finished.duration_ms / 1000)
        finished = replace(finished, duration_ms=finished.duration_ms + again.duration_ms)
        if again.timed_out:
            return command, finished, cases, {}
    unproven = {row.file for row in rows if row.status != "passed"}
    return command, finished, cases, node_lines(coverage, work, unproven)


@dataclass(frozen=True)
class _Row:
    file: str
    name: str  # with its file and suites
    own_name: str
    status: str


def _node_rows(text: str, work: Path) -> list[_Row]:
    rows: list[_Row] = []
    for line in text.splitlines():
        try:
            item: dict[str, Any] = json.loads(line)
        except ValueError as error:
            raise RunnerError("the test results are cut off") from error
        if item["suite"]:
            continue
        file = _relative(item["file"], work)
        path = [str(part) for part in item["path"]]
        if len(path) == 1 and path[0].replace("\\", "/") == file:
            # Node reports a file without any test as one passing test.
            if item["status"] != "failed":
                continue
            path = ["(could not be run)"]
        rows.append(_Row(file, _unique_name(" > ".join([file, *path])), path[-1], item["status"]))
    return rows


def _node_cases(text: str, work: Path) -> Cases:
    return _worst([(row.name, row.status) for row in _node_rows(text, work)])


def _worst(results: Iterable[tuple[str, str]]) -> Cases:
    """The same name twice cannot be told apart, so the worst result counts for all of them."""
    cases: Cases = {}
    for name, status in results:
        cases[name] = max(status, cases.get(name, status), key=_RANK.__getitem__)
    return cases


def _by_name(results: list[tuple[str, str]]) -> Cases:
    """One case per test. Repeated names get a number, so that it shows when one of them is gone."""
    cases = _worst(results)
    for name, count in Counter(name for name, _ in results).items():
        for number in range(2, count + 1):
            cases[_numbered(name, number)] = cases[name]
    return cases


def _numbered(name: str, number: int) -> str:
    """The number stays readable for `is_repeat`, also when the name has to be cut."""
    tag = f" (same name, {number})"
    if len(name) + len(tag) > MAX_NAME:
        name = f"{name[: MAX_NAME - 40]}...{sha256_hex(name.encode())[:16]}"
    return name + tag


def is_repeat(name: str) -> bool:
    """Whether another test has this name too, so that nobody can say which of them passed."""
    return _REPEAT.search(name) is not None


def _exactly(name: str) -> str:
    """A pattern for Node that matches this name and nothing else."""
    units = [int.from_bytes(pair) for pair in _pairs(name.encode("utf-16-be", "surrogatepass"))]
    return "^" + "".join(chr(u) if chr(u) in _PLAIN else f"\\u{u:04x}" for u in units) + "$"


def _pairs(data: bytes) -> list[bytes]:
    return [data[at : at + 2] for at in range(0, len(data), 2)]


def _relative(file: str | None, work: Path) -> str:
    try:
        return Path(file or "").relative_to(work).as_posix()
    except ValueError:
        return "(unknown file)"


def _unique_name(name: str) -> str:
    """Fit the contract's limit without letting two long names become one."""
    clean = " ".join(name.split()) or "(no name)"
    return clean if len(clean) <= MAX_NAME else f"{clean[:280]}...{sha256_hex(name.encode())[:16]}"


def _read_text(path: Path) -> str:
    try:
        if path.stat().st_size > MAX_RESULT_BYTES:
            raise RunnerError("the test results are too large")
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""
    except (OSError, UnicodeDecodeError) as error:
        raise RunnerError("the test results could not be read") from error


def _read_json(path: Path) -> dict[str, Any] | None:
    text = _read_text(path)
    try:
        value = json.loads(text) if text else None
    except ValueError:
        return None
    return value if isinstance(value, dict) else None
