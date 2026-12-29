"""Run the benchmark. Exit code 1 means a gate was breached."""

import argparse
import sys
from collections.abc import Sequence

from evals.cases import load_cases
from evals.report import GATED, RESULTS, as_text, breaches, make_report, write
from evals.score import score
from evals.systems import SYSTEMS, open_bench, run_case
from sma.config import load_settings
from sma.verify.runner import FixtureRunner


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals", description=__doc__)
    parser.add_argument("--split", action="append", choices=["A", "B", "D", "E"], help="default: all")
    parser.add_argument("--system", action="append", choices=list(SYSTEMS), help="default: all")
    options = parser.parse_args(arguments)
    cases = load_cases(splits=frozenset(options.split) if options.split else None)
    runner = FixtureRunner() if load_settings().test_execution == "fixtures" else None
    scores = []
    with open_bench() as bench:
        for system in options.system or SYSTEMS:
            for case in cases:
                outcome, contents = run_case(bench, case, system, runner)
                scores.append((system, score(case, outcome, contents)))
    report = make_report(scores)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    print(as_text(report))
    if options.split or options.system:
        print("\nOnly a full run is saved")
    else:
        write(report)
        print(f"\nSaved to {RESULTS}")
    failed = breaches(report)
    if GATED in (options.system or SYSTEMS) and all(result.system != GATED for result in report.results):
        failed.append(f"{GATED} has no results, so nothing was measured")
    for line in failed:
        print(f"GATE FAILED: {line}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
