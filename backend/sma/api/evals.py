"""The latest benchmark report, written by `evals/`."""

from pathlib import Path

from pydantic import ValidationError

from sma.contracts import EvalReport, EvalResponse


class DamagedReport(Exception):
    """The file exists but is not a valid report. Never shown as "not run yet"."""


def latest_report(root: Path) -> EvalReport | None:
    try:
        text = (root / "evals" / "results" / "latest.json").read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    try:
        return EvalResponse.model_validate_json(text).latest
    except ValidationError as error:
        raise DamagedReport(f"evals/results/latest.json has {error.error_count()} problems") from None
