"""What a differ found, in plain types that cross the child process border as JSON."""

from dataclasses import dataclass, field, replace
from typing import Any

from sma.errors import InputLimitExceeded

MAX_FINDINGS = 20_000
MAX_TEXT = 2_000
_EFFECT_ORDER = ("breaking", "conditional", "behavioral", "deprecation", "unknown")


@dataclass(frozen=True)
class Finding:
    """One difference. Names and effects are those of `contracts.ChangeBody`."""

    kind: str
    effect: str
    method: str | None = None
    path: str | None = None
    pointer: str | None = None
    direction: str | None = None
    symbol: dict[str, Any] | None = None
    before: str | None = None
    after: str | None = None
    old_at: str | None = None  # where the evidence is in the old file
    new_at: str | None = None
    renamed_to: str | None = None  # our own guess, never a statement by the provider
    works_on: str = "new_only"

    @property
    def key(self) -> tuple[str | None, ...]:
        """Findings with the same key would get the same change ID."""
        symbol = (self.symbol["module"], self.symbol["name"]) if self.symbol else (None, None)
        return (self.kind, self.method, self.path, self.pointer, self.direction, *symbol)


@dataclass
class Findings:
    items: dict[tuple[str | None, ...], Finding] = field(default_factory=dict)
    # Differences that cannot break a caller are counted, not listed.
    ignored: dict[str, int] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def add(self, finding: Finding) -> None:
        """Merge with a finding at the same place, such as one field in two response variants."""
        known = self.items.get(finding.key)
        if known is None:
            if len(self.items) >= MAX_FINDINGS:
                raise InputLimitExceeded(f"more than {MAX_FINDINGS} differences; compare closer versions")
            self.items[finding.key] = replace(
                finding, before=_clip(finding.before), after=_clip(finding.after)
            )
            return
        effect = min(known.effect, finding.effect, key=_EFFECT_ORDER.index)
        same_target = known.renamed_to == finding.renamed_to
        self.items[finding.key] = replace(
            known,
            effect=effect,
            before=_merge(known.before, finding.before),
            after=_merge(known.after, finding.after),
            renamed_to=known.renamed_to if same_target else None,
            works_on=known.works_on if known.works_on == finding.works_on else "new_only",
        )

    def ignore(self, what: str) -> None:
        self.ignored[what] = self.ignored.get(what, 0) + 1

    def note(self, text: str) -> None:
        if text not in self.notes:
            self.notes.append(text)


def _clip(text: str | None) -> str | None:
    return text if text is None or len(text) <= MAX_TEXT else f"{text[:MAX_TEXT]}..."


def _merge(first: str | None, second: str | None) -> str | None:
    if first is None or second is None:
        return first or second
    if second in first.split("\n"):
        return first
    return _clip(f"{first}\n{second}")
