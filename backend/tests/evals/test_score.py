"""Scoring, intervals and gates, on small made-up results."""

import json
from pathlib import Path

import pytest

from evals.cases import Case, locate
from evals.report import breaches, make_report, summarize, write
from evals.score import FoundSite, Outcome, Score, score
from evals.stats import interval
from sma.contracts import Edit, EvalResponse, encode_replacement, sha256_hex

SOURCE = b'send({"old": 1})\r\nkeep({"old": 2})\r\nask(old)\r\nother()\r\n'
CONTENTS = {"a.py": SOURCE}
EDIT, FLAG = "POST /a /old", "GET /a /old"


def case(split: str = "A", kinds: str = "eif") -> Case:
    labels = {
        "e": {"label": "edit", "change": EDIT, "find": '{"old": 1}', "replace": '{"new": 1}'},
        "i": {"label": "ignore", "change": None, "find": '{"old": 2}', "why": "local"},
        "f": {"label": "flag", "change": FLAG, "find": "ask(old)", "why": "a choice"},
    }
    release = {"provider": "p", "from_version": "1", "to_version": "2", "old": "o", "new": "n"}
    return Case.model_validate(
        {
            "id": "one",
            "split": split,
            "repo": "r",
            "release": release,
            "source": "https://a.example",
            "tests": None,
            "labels": tuple({"path": "a.py", **labels[kind]} for kind in kinds),
        }
    )


def edit(old: bytes, new: bytes) -> Edit:
    start = SOURCE.index(old)
    return Edit(
        path="a.py",
        file_sha256=sha256_hex(SOURCE),
        start_byte=start,
        end_byte=start + len(old),
        replacement_b64=encode_replacement(new),
        site_id="site_" + "0" * 16,
        author="codemod",
    )


def site(text: bytes, change: str, *, certain: bool = True, because: str | None = None) -> FoundSite:
    start = SOURCE.index(text)
    line = SOURCE.count(b"\n", 0, start) + 1
    window = (start, start + len(text))
    return FoundSite("a.py", *window, line, window, change, certain, because)


RIGHT = edit(b'"old": 1', b"'new':  1")
SITES = (site(b'send({"old": 1})', EDIT), site(b"old)", FLAG, because="business_choice"))


def kinds(result: Score) -> list[str]:
    return [miss.kind for miss in result.misses]


def test_everything_right() -> None:
    result = score(case(), Outcome(edits=(RIGHT,), sites=SITES), CONTENTS)
    assert result.result == "solved" and not result.misses
    assert (result.right_edits, result.flagged, result.found_labels) == (1, 1, 2)


@pytest.mark.parametrize(
    ("bad", "kind"),
    [
        (edit(b'"old": 2', b'"new": 2'), "false_edit"),
        (edit(b"ask(old)", b"ask(new)"), "false_edit"),
        (edit(b"other", b"another"), "false_edit"),
    ],
)
def test_edits_outside_the_edit_labels(bad: Edit, kind: str) -> None:
    result = score(case(), Outcome(edits=(RIGHT, bad), sites=SITES), CONTENTS)
    assert result.result == "wrong_patch" and result.false_edits == 1 and kind in kinds(result)


def test_wrong_text_is_a_wrong_edit() -> None:
    result = score(case(), Outcome(edits=(edit(b'"old"', b'"nw"'),), sites=SITES), CONTENTS)
    assert (result.right_edits, result.wrong_edits, result.result) == (0, 1, "wrong_patch")


def test_a_wide_edit_is_judged_by_what_it_changes() -> None:
    wide = edit(b'send({"old": 1})', b'send({"new": 1})')
    assert score(case(), Outcome(edits=(wide,), sites=SITES), CONTENTS).right_edits == 1
    extra = edit(b'send({"old": 1})', b'send2({"new": 1})')
    assert score(case(), Outcome(edits=(extra,), sites=SITES), CONTENTS).wrong_edits == 1


def test_doing_nothing_is_not_a_success() -> None:
    result = score(case(), Outcome(), CONTENTS)
    assert result.result == "abstained" and kinds(result) == ["missed_site", "missed_site"]
    assert score(case("D", "i"), Outcome(), CONTENTS).result == "solved"
    assert score(case("E", "f"), Outcome(sites=SITES[1:]), CONTENTS).result == "abstained"


def test_failed_tests_and_rejected_patches_are_not_solved() -> None:
    assert score(case(), Outcome((RIGHT,), SITES, tests=False), CONTENTS).result == "wrong_patch"
    assert score(case(), Outcome((RIGHT,), SITES, rejected="no"), CONTENTS).result == "abstained"


def test_a_flag_needs_a_reported_reason() -> None:
    silent = (SITES[0], site(b"old)", FLAG))
    assert score(case(), Outcome((RIGHT,), silent), CONTENTS).flagged == 0


def test_sites_need_the_right_change_and_enough_certainty() -> None:
    other = score(case(), Outcome(sites=(site(b"ask(old)", EDIT),)), CONTENTS)
    assert (other.true_sites, other.all_sites) == (0, 1) and "false_site" in kinds(other)
    hint = score(case(), Outcome(sites=(site(b"ask(old)", FLAG, certain=False, because="x"),)), CONTENTS)
    assert (hint.found_labels, hint.all_sites, hint.flagged) == (0, 0, 1)


BODY = b'body = {"old": 1}\nother = {"old": 2}\nsend(body)\nsend(other)\nlog(body)\n'


def body_case() -> Case:
    base = case()
    labels = tuple(
        base.labels[0].model_copy(update={"find": f'"old": {number}', "replace": f'"new": {number}'})
        for number in (1, 2)
    )
    return base.model_copy(update={"labels": labels})


def body_site(text: bytes, *, of_body: bool = True) -> FoundSite:
    start = BODY.index(text)
    line = BODY.count(b"\n", 0, start) + 1
    return FoundSite("a.py", start, start + len(text), line, (0, len(BODY)), EDIT, True, None, of_body)


def test_a_request_finds_the_body_built_above_it() -> None:
    sites = (body_site(b"send(body)"), body_site(b"send(other)"))
    result = score(body_case(), Outcome(sites=sites), {"a.py": BODY})
    assert (result.found_labels, result.found_nearby, result.true_sites) == (2, 2, 2)
    report = make_report([("rules_only", result)])
    assert any("2 of the 2 places" in note for note in report.notes)


def test_one_request_finds_one_label() -> None:
    result = score(body_case(), Outcome(sites=(body_site(b"send(body)"),)), {"a.py": BODY})
    assert (result.found_labels, result.true_sites) == (1, 1) and kinds(result) == ["missed_site"]
    three = tuple(body_site(text) for text in (b"send(body)", b"send(other)", b"log(body)"))
    extra = score(body_case(), Outcome(sites=three), {"a.py": BODY})
    assert (extra.found_labels, extra.true_sites, extra.all_sites) == (2, 2, 3)
    assert kinds(extra) == ["false_site"]


def test_a_label_with_a_site_of_its_own_is_not_given_away() -> None:
    sites = (body_site(b'"old": 2'), body_site(b"send(body)"), body_site(b"send(other)"))
    result = score(body_case(), Outcome(sites=sites), {"a.py": BODY})
    assert (result.found_labels, result.found_nearby, result.true_sites) == (2, 1, 2)


def test_a_wrong_place_in_the_right_function_is_a_miss() -> None:
    result = score(body_case(), Outcome(sites=(body_site(b"log(body)", of_body=False),)), {"a.py": BODY})
    assert (result.found_labels, result.true_sites, result.all_sites) == (0, 0, 1)
    assert kinds(result) == ["false_site", "missed_site", "missed_site"]


def test_labels_are_matched_in_files_with_crlf() -> None:
    label = case().labels[0].model_copy(update={"find": ")\nkeep(", "replace": ")\nk("})
    assert locate(label, SOURCE).expected == b")\r\nk(" and locate(label, SOURCE).line == 1
    with pytest.raises(ValueError, match="occurs 3 times"):
        locate(label.model_copy(update={"find": "old"}), SOURCE)


def test_exact_intervals() -> None:
    assert interval(0, 0) is None
    assert interval(0, 60) == (0.0, pytest.approx(0.0596, abs=1e-4))
    assert interval(10, 10) == (pytest.approx(0.6915, abs=1e-4), 1.0)
    assert interval(5, 10) == (pytest.approx(0.1871, abs=1e-4), pytest.approx(0.8129, abs=1e-4))


def gates(split: str, *results: Score, system: str = "rules_only") -> dict[str, bool | None]:
    return {metric.name: metric.gate_passed for metric in summarize(system, split, results).metrics}


def test_gates() -> None:
    good = score(case(), Outcome((RIGHT,), SITES), CONTENTS)
    assert gates("A", good) == {
        "codemod_false_edits": True,
        "abstention_recall": None,
        "site_precision": True,
        "site_recall": True,
        "migration_coverage": None,
    }
    bad = score(case(), Outcome((RIGHT, edit(b'"old": 2', b"3")), SITES[:1]), CONTENTS)
    assert gates("A", bad)["codemod_false_edits"] is False and gates("A", bad)["site_recall"] is False
    assert set(gates("A", bad, system="search_replace").values()) == {None}
    silent = score(case("E", "f"), Outcome(), CONTENTS)
    assert gates("E", silent)["abstention_recall"] is False
    noisy = score(case("D", "i"), Outcome((edit(b'"old": 2', b"3"),)), CONTENTS)
    assert gates("D", noisy)["no_op_edits"] is False


def test_a_crash_never_passes_a_gate() -> None:
    crashed = score(case("D", "i"), Outcome(error="ScanError: no"), CONTENTS)
    found = gates("D", crashed)
    assert crashed.result == "tool_error"
    assert found["no_op_edits"] is False and found["codemod_false_edits"] is False


def test_report_file(tmp_path: Path) -> None:
    bad = score(case(), Outcome((RIGHT, edit(b'"old": 2', b"3")), SITES), CONTENTS)
    report = make_report([("rules_only", bad)])
    write(report, tmp_path / "out" / "latest.json")
    text = (tmp_path / "out" / "latest.json").read_text(encoding="utf-8")
    assert EvalResponse.model_validate(json.loads(text)).latest == report
    assert [miss.kind for miss in report.misses] == ["false_edit"]
    assert breaches(report) == ["rules_only, split A: codemod_false_edits is 1/2, the gate is 0"]
