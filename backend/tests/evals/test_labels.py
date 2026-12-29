"""The committed cases keep the promises of docs/ARCHITECTURE.md section 11."""

import ast
import importlib.util
from collections import Counter

import pytest

from evals.cases import LABELS, ROOT, SPECS, Case, load_cases, locate
from evals.systems import SOURCE_SUFFIXES

CASES = load_cases()
IDS = [case.id for case in CASES]


def test_the_splits_are_complete() -> None:
    assert Counter(case.split for case in CASES) == {"A": 10, "B": 10, "D": 6, "E": 5}
    assert [case.tests for case in CASES if case.split == "B"].count("pytest") == 5
    for folder, splits in (("evals/cases", "AE"), ("fixtures/repos", "BD")):
        on_disk = {path.name for path in (ROOT / folder).iterdir() if path.is_dir()}
        assert on_disk == {case.id for case in CASES if case.split in splits}
    assert {path.stem for path in LABELS.iterdir()} == set(IDS)


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_labels_fit_their_files(case: Case) -> None:
    root = ROOT / case.repo
    spots = []
    for label in case.labels:
        place = locate(label, (root / label.path).read_bytes())
        spots.append((label.path, place.start, place.end))
        assert label.replace != label.find
    spots.sort()
    for (path, _, end), (next_path, start, _) in zip(spots, spots[1:], strict=False):
        assert path != next_path or end <= start, f"labels overlap in {path}"
    assert (SPECS / case.release.old).is_file() and (SPECS / case.release.new).is_file()


@pytest.mark.parametrize("case", [case for case in CASES if case.split == "A"], ids=lambda case: case.id)
def test_rule_cases_have_enough_of_each_kind(case: Case) -> None:
    kinds = Counter(label.label for label in case.labels)
    assert kinds["edit"] >= 3 and kinds["ignore"] >= 5
    assert any("migrated" in label.path for label in case.labels)


def test_the_other_splits_have_the_right_labels() -> None:
    for case in CASES:
        kinds = {label.label for label in case.labels}
        if case.split == "D":
            assert kinds == {"ignore"}
        if case.split == "E":
            assert "flag" in kinds and "edit" not in kinds
        if case.split == "B":
            assert {"edit", "ignore"} <= kinds
            assert not [label for label in case.labels if label.label == "edit" and "test" in label.path]


def test_awkward_encodings_survived() -> None:
    repos = ROOT / "fixtures" / "repos"
    crlf = (repos / "triage-bot-py" / "bot" / "github.py").read_bytes()
    assert crlf.startswith(b"\xef\xbb\xbf") and crlf.count(b"\r\n") == crlf.count(b"\n")
    assert (repos / "ivr-js" / "src" / "calls.js").read_bytes().startswith(b"\xef\xbb\xbf")
    janitor = (repos / "file-janitor-ts" / "src" / "janitor.ts").read_bytes()
    assert b"\r\n" in janitor and not janitor.isascii()


def test_python_fixtures_parse() -> None:
    for case in CASES:
        for path in (ROOT / case.repo).rglob("*.py"):
            ast.parse(path.read_bytes())
        assert any(path.suffix in SOURCE_SUFFIXES for path in (ROOT / case.repo).rglob("*"))


def test_sdk_archives_match_their_sources() -> None:
    spec = importlib.util.spec_from_file_location("build_sdks", ROOT / "evals" / "tools" / "build_sdks.py")
    assert spec is not None and spec.loader is not None
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    built = tool.build_all()
    assert set(built) == {path.name for path in (SPECS / "sdk").iterdir()}
    assert [name for name, data in built.items() if (SPECS / "sdk" / name).read_bytes() != data] == []
