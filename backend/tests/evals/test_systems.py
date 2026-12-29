"""The compared systems on real cases, without running any fixture's tests."""

from collections.abc import Iterator

import pytest

from evals import __main__ as command
from evals import cases, systems
from evals.cases import Case, load_cases
from evals.report import breaches, make_report, summarize
from evals.score import Outcome, score
from evals.systems import Bench, open_bench, run_case
from sma.contracts import Snapshot, SuiteResult
from sma.errors import RunnerRefused

CASES = {case.id: case for case in load_cases()}


class Runner:
    """Never starts a process. `codes` are the exit codes of the runs before and after the edits."""

    is_security_boundary = False

    def __init__(self, *codes: int) -> None:
        self.codes = list(codes)

    def run(self, snapshot: Snapshot, original: Snapshot, timeout_s: int = 600) -> SuiteResult:
        if not self.codes:
            raise RunnerRefused("not on the list")
        code = self.codes.pop(0)
        status = "failed" if code else "passed"
        return SuiteResult.model_validate(
            {
                "command": "x",
                "exit_code": code,
                "timed_out": False,
                "duration_ms": 1,
                "cases": ({"name": "t", "status": status},),
            }
        )


@pytest.fixture(scope="module")
def bench() -> Iterator[Bench]:
    with open_bench() as opened:
        yield opened


def result_of(bench: Bench, case: Case, system: str, runner: Runner) -> tuple[Outcome, str]:
    outcome, contents = run_case(bench, case, system, runner)
    return outcome, score(case, outcome, contents).result


def test_the_product_solves_a_labelled_repository(bench: Bench) -> None:
    outcome, result = result_of(bench, CASES["triage-bot-py"], "rules_only", Runner(0, 0))
    assert outcome.error is None and result == "solved" and outcome.tests is True


def test_failing_tests_after_the_edit_count_against_it(bench: Bench) -> None:
    outcome, result = result_of(bench, CASES["triage-bot-py"], "rules_only", Runner(0, 1))
    assert outcome.tests is False and result == "wrong_patch"


def test_tests_that_may_not_run_are_unknown_not_passed(bench: Bench) -> None:
    outcome, _ = result_of(bench, CASES["voice-menu-py"], "search_replace", Runner())
    assert outcome.error is None and outcome.tests is None


def test_a_broken_fixture_stops_the_benchmark(bench: Bench) -> None:
    with pytest.raises(ValueError, match="fail before any change"):
        run_case(bench, CASES["voice-menu-py"], "search_replace", Runner(1, 0))


def test_code_that_did_not_pass_the_gate_is_not_run(bench: Bench) -> None:
    """search_replace edits the tests of voice-menu-py too, which the product never does."""
    runner = Runner(0, 0)
    outcome, _ = result_of(bench, CASES["voice-menu-py"], "search_replace", runner)
    assert outcome.tests is None and "did not pass" in (outcome.not_tested or "")
    assert runner.codes == [0], "only the repository as it is may run"


def test_search_and_replace_falls_for_a_look_alike(bench: Bench) -> None:
    outcome, contents = run_case(bench, CASES["noop-other-host-py"], "search_replace", Runner())
    assert score(CASES["noop-other-host-py"], outcome, contents).false_edits == 3


def test_an_exception_is_a_tool_error(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_: object) -> Outcome:
        raise RuntimeError("worker died")

    monkeypatch.setitem(systems.SYSTEMS, "rules_only", fail)  # type: ignore[arg-type]
    outcome, result = result_of(bench, CASES["noop-unrelated-py"], "rules_only", Runner())
    assert result == "tool_error" and outcome.error == "RuntimeError: worker died"


def test_exit_code_and_partial_runs(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    saved: list[object] = []
    monkeypatch.setattr(command, "write", saved.append)
    monkeypatch.setattr(command, "load_cases", lambda splits=None: [CASES["noop-unrelated-py"]])
    monkeypatch.setattr(command, "run_case", lambda *_: (Outcome(error="X: y"), contents()))
    assert command.main(["--split", "D"]) == 1 and not saved
    assert "GATE FAILED: rules_only, split D" in capsys.readouterr().out
    monkeypatch.setattr(command, "run_case", lambda *_: (Outcome(), contents()))
    assert command.main([]) == 0 and len(saved) == 1


def contents() -> dict[str, bytes]:
    case = CASES["noop-unrelated-py"]
    root = systems.ROOT / case.repo
    return {label.path: (root / label.path).read_bytes() for label in case.labels}


def test_a_label_folder_that_lost_a_split_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(cases.MINIMUM, "E", 1000)
    with pytest.raises(ValueError, match="split E"):
        load_cases()


def test_a_gate_with_nothing_to_judge_is_a_breach() -> None:
    result = summarize("rules_only", "E", [])
    report = make_report([]).model_copy(update={"results": (result,)})
    assert [line.split(": ")[1].split(" is ")[0] for line in breaches(report)] == [
        "codemod_false_edits",
        "abstention_recall",
        "site_recall",
    ]
