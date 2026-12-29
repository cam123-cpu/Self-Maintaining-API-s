"""Guess which added field replaced a removed one. A guess needs a person's confirmation before any edit."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from difflib import SequenceMatcher

MIN_SCORE = 0.6
MIN_LEAD = 0.1  # the best candidate must beat the second by this much
MAX_CANDIDATES = 40


@dataclass(frozen=True)
class Named:
    type_text: str
    description: str = ""


def pair_renames(removed: Mapping[str, Named], added: Mapping[str, Named]) -> dict[str, str]:
    """Map removed names to added names. Both ends must be each other's clear best match."""
    if not removed or not added or max(len(removed), len(added)) > MAX_CANDIDATES:
        return {}
    forward = {old: _clear_best(removed[old], old, added) for old in removed}
    backward = {new: _clear_best(added[new], new, removed) for new in added}
    return {old: new for old, new in forward.items() if new is not None and backward[new] == old}


def _clear_best(item: Named, name: str, others: Mapping[str, Named]) -> str | None:
    ranked = sorted(((score(name, item, other, others[other]), other) for other in others), reverse=True)
    best, second = ranked[0], ranked[1] if len(ranked) > 1 else (0.0, "")
    return best[1] if best[0] >= MIN_SCORE and best[0] - second[0] >= MIN_LEAD else None


def score(old_name: str, old: Named, new_name: str, new: Named) -> float:
    """0 to 1. A different type is never a rename."""
    if old.type_text != new.type_text:
        return 0.0
    names = max(
        SequenceMatcher(None, _plain(old_name), _plain(new_name), autojunk=False).ratio(),
        _shared_words(old_name, new_name),
    )
    if not old.description or not new.description:
        return names
    texts = SequenceMatcher(None, old.description[:300], new.description[:300], autojunk=False).ratio()
    return 0.6 * names + 0.4 * texts


def _plain(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _words(name: str) -> set[str]:
    return {word.lower() for word in re.findall(r"[A-Z]?[a-z]+|[A-Z]+|\d+", name)}


def _shared_words(old_name: str, new_name: str) -> float:
    old, new = _words(old_name), _words(new_name)
    return len(old & new) / max(len(old), len(new), 1)
