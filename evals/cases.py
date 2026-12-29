"""Load the labelled cases. A label names its place by text that occurs exactly once in the file."""

from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from sma.contracts import ChangeSpec, SetVersionPin

ROOT = Path(__file__).resolve().parents[1]
LABELS = ROOT / "evals" / "labels"
SPECS = ROOT / "fixtures" / "specs"

Split = Literal["A", "B", "D", "E"]
# How many cases each split has at least. A benchmark that lost some must not pass its gates.
MINIMUM = {"A": 10, "B": 10, "D": 6, "E": 5}
Text = Annotated[str, Field(min_length=1)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Label(Strict):
    path: Text
    label: Literal["edit", "flag", "ignore"]
    change: str | None  # see `change_key`; null for `ignore`
    find: Text
    replace: str | None = None
    why: str | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.label == "edit") != (self.replace is not None):
            raise ValueError("replace is for edit labels, and only for them")
        if (self.label == "ignore") != (self.change is None):
            raise ValueError("an ignore label has no change; any other names one")
        return self


class ReleaseFiles(Strict):
    provider: Text
    from_version: Text
    to_version: Text
    old: Text  # both relative to fixtures/specs
    new: Text


class Case(Strict):
    id: Text
    split: Split
    repo: Text  # relative to the project root
    release: ReleaseFiles
    source: Text  # the change record the labels were written from
    tests: Literal["pytest", "node"] | None
    labels: tuple[Label, ...] = Field(min_length=1)
    note: str | None = None


class Place(Strict):
    """A label with its bytes in the original file."""

    label: Label
    start: int
    end: int
    line: int
    expected: bytes


CASE: TypeAdapter[Case] = TypeAdapter(Case)


def load_cases(folder: Path = LABELS, splits: frozenset[str] | None = None) -> list[Case]:
    cases = [CASE.validate_json(path.read_bytes()) for path in sorted(folder.glob("*.json"))]
    for split, least in MINIMUM.items() if folder == LABELS else ():
        count = sum(case.split == split for case in cases)
        if count < least:
            raise ValueError(f"split {split} has {count} cases in {folder}, not {least} or more")
    return [case for case in cases if splits is None or case.split in splits]


def locate(label: Label, content: bytes) -> Place:
    ending = "\r\n" if b"\r\n" in content else "\n"

    def encode(text: str) -> bytes:
        return text.replace("\n", ending).encode()

    wanted = encode(label.find)
    if content.count(wanted) != 1:
        raise ValueError(f"{label.path}: {label.find!r} occurs {content.count(wanted)} times, not once")
    start = content.index(wanted)
    return Place(
        label=label,
        start=start,
        end=start + len(wanted),
        line=content.count(b"\n", 0, start) + 1,
        expected=wanted if label.replace is None else encode(label.replace),
    )


def change_key(change: ChangeSpec) -> str:
    """How labels name a change: `pin`, `module:symbol` or `METHOD /path /pointer`."""
    where = change.location
    if isinstance(change.transform, SetVersionPin):
        return "pin"
    if where.symbol is not None:
        return f"{where.symbol.module}:{where.symbol.name}"
    return f"{where.method} {where.path} {where.pointer}"
