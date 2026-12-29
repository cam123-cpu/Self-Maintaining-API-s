"""Started by the runner as a script: python -P pytest_harness.py <repository> <result file>

Runs pytest under coverage and writes per-test results. If the process dies early there is no result file, so
`os._exit(0)` in a test cannot look like success.

A line counts as executed when its whole statement ran to the end, while the files were loaded or during a
test that passed. A test that fails, or is expected to fail, shows nothing about the lines it ran, and neither
does a statement that only ever ended in an error.
"""

import ast
import json
import sys
from collections.abc import Generator
from pathlib import Path
from types import CodeType

import coverage
import pytest

_RANK = {"passed": 0, "skipped": 1, "failed": 2}
_CONFIG = Path(__file__).with_name("pytest.ini")
_LOADING = ""  # the name coverage uses until it is given one
_BETWEEN = "(between tests)"
_TOOL = 4  # Python keeps no name for this number. A test may use the ones for a debugger or a profiler.
# Their code runs in a frame of its own, but it is only a part of a statement.
_PARTS = ("<lambda>", "<genexpr>")

Span = tuple[int, int]


class Finished:
    """Which statements ran to the end, and in which test. Coverage only knows that a line was started."""

    def __init__(self, root: Path) -> None:
        self.context = _LOADING
        self._root = str(root)
        self._statements: dict[str, dict[int, Span] | None] = {}
        self._current: dict[int, Span] = {}  # by frame
        self._done: dict[str, dict[Span, set[str]]] = {}

    def start(self) -> None:
        monitoring, events = sys.monitoring, sys.monitoring.events
        monitoring.use_tool_id(_TOOL, "sma")
        wanted = 0
        for event, callback in (
            (events.PY_START, self._entered),
            (events.LINE, self._line),
            (events.RAISE, self._stopped),
            # A cancelled `await` reports its line a second time while Python cleans up, then this.
            (events.RERAISE, self._stopped),
            (events.PY_UNWIND, self._stopped),
            (events.PY_RETURN, self._returned),
        ):
            monitoring.register_callback(_TOOL, event, callback)
            wanted |= event
        monitoring.set_events(_TOOL, wanted)

    def stop(self) -> None:
        sys.monitoring.free_tool_id(_TOOL)

    def lines(self, name: str, started: list[int], good: set[str]) -> list[int]:
        """Those of `started` whose statement ran to the end in a good context."""
        spans, done = self._statements.get(name) or {}, self._done.get(name, {})
        return sorted(line for line in started if line in spans and good & done.get(spans[line], set()))

    def _spans(self, code: CodeType) -> dict[int, Span] | None:
        name = code.co_filename
        if name not in self._statements:
            self._statements[name] = _statements(name) if name.startswith(self._root) else None
        return None if code.co_name in _PARTS else self._statements[name]

    def _entered(self, code: CodeType, offset: int) -> object:
        if self._spans(code) is None:
            return sys.monitoring.DISABLE
        self._current.pop(id(sys._getframe(1)), None)
        return None

    def _line(self, code: CodeType, line: int) -> object:
        spans = self._spans(code)
        if spans is None:
            return sys.monitoring.DISABLE
        frame, span = id(sys._getframe(1)), spans.get(line, (line, line))
        before = self._current.get(frame)
        if before is not None and before != span:
            self._finish(code, before)
        self._current[frame] = span
        return None

    def _stopped(self, code: CodeType, offset: int, error: BaseException) -> None:
        if self._spans(code) is not None:
            self._current.pop(id(sys._getframe(1)), None)

    def _returned(self, code: CodeType, offset: int, value: object) -> object:
        if self._spans(code) is None:
            return sys.monitoring.DISABLE
        before = self._current.pop(id(sys._getframe(1)), None)
        if before is not None:
            self._finish(code, before)
        return None

    def _finish(self, code: CodeType, span: Span) -> None:
        self._done.setdefault(code.co_filename, {}).setdefault(span, set()).add(self.context)


def _statements(name: str) -> dict[int, Span]:
    """The lines of each statement. The header of a block, such as `if` or `with`, counts by itself."""
    try:
        tree = ast.parse(Path(name).read_bytes())
    except (OSError, SyntaxError, ValueError, RecursionError):
        return {}
    spans: dict[int, Span] = {}
    for node in ast.walk(tree):  # from the outside to the inside
        if not isinstance(node, ast.stmt | ast.ExceptHandler | ast.match_case):
            continue
        body = getattr(node, "body", None) or getattr(node, "cases", None)
        first = getattr(node, "lineno", None) or node.pattern.lineno  # type: ignore[union-attr]
        first = min([first, *(item.lineno for item in getattr(node, "decorator_list", []))])
        last = max(first, _first_line(body[0]) - 1) if body else getattr(node, "end_lineno", None) or first
        spans.update(dict.fromkeys(range(first, last + 1), (first, last)))
    return spans


def _first_line(node: ast.AST) -> int:
    if isinstance(node, ast.match_case):
        return node.pattern.lineno
    first: int = node.lineno  # type: ignore[attr-defined]
    return min([first, *(item.lineno for item in getattr(node, "decorator_list", []))])


class Recorder:
    """The worst outcome of setup, call and teardown decides the result of a test."""

    def __init__(self, measure: coverage.Coverage, finished: Finished) -> None:
        self.cases: dict[str, str] = {}
        self._measure, self._finished = measure, finished

    @pytest.hookimpl(wrapper=True)
    def pytest_runtest_protocol(self, item: pytest.Item) -> Generator[None, object, object]:
        self._switch(item.nodeid)
        try:
            return (yield)
        finally:
            self._switch(_BETWEEN)

    def _switch(self, context: str) -> None:
        self._measure.switch_context(context)
        self._finished.context = context

    def record(self, name: str, outcome: str) -> None:
        if _RANK[outcome] >= _RANK[self.cases.get(name, "passed")]:
            self.cases[name] = outcome

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        # An expected failure counts as skipped; an unexpected pass under strict mode arrives as failed.
        if report.when == "call" or report.outcome != "passed":
            self.record(report.nodeid, report.outcome)

    def pytest_collectreport(self, report: pytest.CollectReport) -> None:
        if report.failed:
            self.record(f"{report.nodeid or 'collection'} (could not be loaded)", "failed")


def main(repository: str, result_file: str) -> int:
    root = Path(repository)
    sys.path.insert(0, str(root))
    measure = coverage.Coverage(data_file=None, config_file=False, include=[str(root / "*")])
    finished = Finished(root)
    recorder = Recorder(measure, finished)
    measure.start()
    finished.start()
    try:
        options = ["-q", "-p", "no:cacheprovider", "-c", str(_CONFIG)]
        options += [f"--rootdir={root}", f"--confcutdir={root}", str(root)]
        exit_code = int(pytest.main(options, plugins=[recorder]))
    finally:
        finished.stop()
        measure.stop()
    data = measure.get_data()
    good = {_LOADING, *(name for name, status in recorder.cases.items() if status == "passed")}
    executed = {
        Path(name).relative_to(root).as_posix(): finished.lines(
            name,
            [line for line, contexts in data.contexts_by_lineno(name).items() if good & set(contexts)],
            good,
        )
        for name in data.measured_files()
    }
    result = {"exit_code": exit_code, "cases": recorder.cases, "executed": executed}
    Path(result_file).write_text(json.dumps(result), encoding="utf-8")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1], sys.argv[2]))
