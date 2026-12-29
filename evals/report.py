"""Add up the scores, judge the gates and write the report the dashboard shows."""

import hashlib
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from evals.cases import ROOT
from evals.score import Score
from evals.stats import interval
from sma import __version__
from sma.contracts import EvalMetric, EvalMiss, EvalReport, EvalResponse, EvalSystemResult

RESULTS = ROOT / "evals" / "results" / "latest.json"
GATED = "rules_only"
KINDS = ("false_edit", "wrong_edit", "missed_site", "tool_error")
NOTES = (
    "We wrote the cases of splits A, B, D and E ourselves, together with the change packs. They catch "
    "regressions. They do not measure accuracy on real customer code.",
    "One author wrote all labels from the change records before the first run. The second reading of 20% has "
    "not been done, so there is no agreement figure yet.",
    "The SDK archives of the cases are small stand-ins that hold only the changed calls.",
    "rules_only is the product without a model, with every usable change approved and confirmed.",
    "Zero wrong edits in n places does not mean a rate of zero: read the upper bound.",
    "A site counts as found when the scan is sure or fairly sure. A text-only hint does not count.",
    "search_replace edits every source file, tests included, and reports nothing it leaves alone.",
    "Solved means that every edit is right and none is extra. Whether tests passed is a separate figure.",
    "The model systems and split C were not run.",
    "In the first run, rules_only found 48 of 49 affected places in split A and made 33 of 34 needed edits. "
    "We read those two misses (openai-node-v5-del and github-api-2026-rate) and fixed the product, so these "
    "two cases are no longer independent evidence.",
)


def code_version() -> str:
    """A hash of the code under test, since a working copy may differ from any commit."""
    digest = hashlib.sha256()
    for folder in (ROOT / "backend" / "sma", ROOT / "tsworker"):
        for path in sorted(folder.rglob("*")):
            hidden = {"node_modules", "__pycache__", "test"} & set(path.relative_to(folder).parts)
            if path.suffix in (".py", ".json", ".mjs", ".js") and not hidden:
                digest.update(path.relative_to(ROOT).as_posix().encode() + b"\0" + path.read_bytes())
    return f"{__version__} (code {digest.hexdigest()[:12]})"


def summarize(system: str, split: str, scores: Sequence[Score]) -> EvalSystemResult:
    results = [score.result for score in scores]
    failed = "tool_error" in results
    gated = system == GATED

    def metric(name: str, count: int, total: int, gate: str | None = None, ok: bool = True) -> EvalMetric:
        bounds = interval(count, total)
        gate = gate if gated else None
        # A case that did not finish proves nothing, so it can never pass a gate.
        passed = None if gate is None or total == 0 else ok and not failed
        return EvalMetric.model_validate(
            {
                "name": name,
                "numerator": count,
                "denominator": total,
                "low": bounds and bounds[0],
                "high": bounds and bounds[1],
                "gate": gate,
                "gate_passed": passed,
            }
        )

    def total(name: str) -> int:
        return sum(getattr(score, name) for score in scores)

    false_edits, flags = total("false_edits"), total("to_flag")
    metrics = [metric("codemod_false_edits", false_edits, total("to_leave"), "0", false_edits == 0)]
    if split == "D":
        touched = sum(bool(score.outcome.edits) for score in scores)
        metrics.append(metric("no_op_edits", touched, len(scores), "0", touched == 0))
    else:
        told = total("flagged")
        only_e = "1.0" if split == "E" else None
        metrics.append(metric("abstention_recall", told, flags, only_e, told == flags))
    found, sites = total("true_sites"), total("all_sites")
    metrics.append(metric("site_precision", found, sites, ">= 0.95", found >= 0.95 * sites))
    if split != "D":
        labels, seen = total("to_edit") + flags, total("found_labels")
        metrics.append(metric("site_recall", seen, labels, ">= 0.90", seen >= 0.90 * labels))
    if split in ("A", "B"):
        metrics.append(metric("migration_coverage", total("right_edits"), total("to_edit")))
    tested = [score for score in scores if score.outcome.tests is not None]
    if split == "B":
        strict = sum(score.result == "solved" for score in tested)
        metrics.append(metric("strict_success", strict, len(tested)))
        metrics.append(metric("test_pass_rate", sum(s.outcome.tests is True for s in tested), len(tested)))
    return EvalSystemResult.model_validate(
        {
            "system": system,
            "split": split,
            **{name: results.count(name) for name in ("solved", "wrong_patch", "abstained", "tool_error")},
            "metrics": metrics,
            "duration_ms": sum(score.outcome.duration_ms for score in scores),
        }
    )


def make_report(scores: Sequence[tuple[str, Score]]) -> EvalReport:
    groups: dict[tuple[str, str], list[Score]] = {}
    for system, score in scores:
        groups.setdefault((system, score.case.split), []).append(score)
    misses = [
        EvalMiss.model_validate(
            {
                "case_id": score.case.id,
                "split": score.case.split,
                "system": system,
                "kind": miss.kind,
                "path": miss.path,
                "line": miss.line,
                "detail": miss.detail,
            }
        )
        for system, score in scores
        for miss in score.misses
        if miss.kind in KINDS
    ]
    return EvalReport(
        generated_at=datetime.now(UTC),
        code_version=code_version(),
        results=tuple(summarize(system, split, group) for (system, split), group in groups.items()),
        misses=tuple(misses),
        notes=(*NOTES, *_extra_notes(scores)),
    )


def _extra_notes(scores: Sequence[tuple[str, Score]]) -> list[str]:
    notes = []
    mine = [score for system, score in scores if system == GATED]
    nearby, found = sum(score.found_nearby for score in mine), sum(score.found_labels for score in mine)
    if nearby:
        notes.append(
            f"{nearby} of the {found} places {GATED} found are bodies built above their request: the site is "
            "the request, and the label is the nearest one in the same function that no other site has."
        )
    for system, score in scores:
        extra = [f"{m.path}:{m.line} {m.detail}" for m in score.misses if m.kind == "false_site"]
        if extra and system == GATED:
            notes.append(f"{score.case.id}: reported without need: {'; '.join(extra)}"[:8000])
        if score.outcome.rejected is not None:
            notes.append(f"{score.case.id}: the patch was rejected by the product: {score.outcome.rejected}")
    untested: dict[tuple[str, str], list[str]] = {}
    for system, score in scores:
        if score.outcome.not_tested is not None:
            untested.setdefault((system, score.outcome.not_tested), []).append(score.case.id)
    for (system, reason), names in untested.items():
        notes.append(
            f"{system}: the tests of {len(names)} repositories were not run, and they are left out of "
            f"strict_success and test_pass_rate. Reason: {reason}. Repositories: {', '.join(sorted(names))}"
        )
    return notes


def breaches(report: EvalReport) -> list[str]:
    """Gates that failed, and gates with nothing to judge. Only site_precision may be empty: a system that
    reports no site has no wrong one, and site_recall is there to catch it."""
    return [
        f"{result.system}, split {result.split}: {metric.name} is {metric.numerator}/{metric.denominator}, "
        f"the gate is {metric.gate}"
        for result in report.results
        for metric in result.metrics
        if metric.gate_passed is False
        or (metric.gate is not None and metric.denominator == 0 and metric.name != "site_precision")
    ]


def write(report: EvalReport, path: Path = RESULTS) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = EvalResponse(latest=report).model_dump_json(indent=2)
    path.write_text(text + "\n", encoding="utf-8", newline="\n")


def as_text(report: EvalReport) -> str:
    lines = [f"code {report.code_version}"]
    for result in report.results:
        lines.append(
            f"\n{result.system}, split {result.split}: {result.solved} solved, {result.wrong_patch} wrong, "
            f"{result.abstained} abstained, {result.tool_error} tool errors, {result.duration_ms} ms"
        )
        for metric in result.metrics:
            bounds = "" if metric.low is None else f"  95% interval {metric.low:.3f} to {metric.high:.3f}"
            gate = {True: "  gate passed", False: "  GATE FAILED", None: ""}[metric.gate_passed]
            count = f"{metric.numerator}/{metric.denominator}"
            lines.append(f"  {metric.name:20} {count:>8}{bounds}{gate}")
    lines += ["", *(f"note: {note}" for note in report.notes)]
    mine = [miss for miss in report.misses if miss.system == GATED]
    lines += ["", f"{len(mine)} misses of {GATED}:"]
    lines += [f"  {m.case_id} {m.path}:{m.line} {m.kind}: {m.detail}" for m in mine]
    return "\n".join(lines)
