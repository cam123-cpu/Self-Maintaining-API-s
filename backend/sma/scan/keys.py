"""Paths of keys in a JSON value, and how two of them compare."""

from typing import Literal

from sma.contracts import ChangeSpec, MoveResponseField, RenameRequestField

from .values import COMPUTED, ELEMENT

Confidence = Literal["exact", "probable", "possible"]
_ORDER: dict[str, int] = {"exact": 0, "probable": 1, "possible": 2}

Keys = tuple[str, ...]


def weaker(first: Confidence, second: Confidence) -> Confidence:
    return first if _ORDER[first] >= _ORDER[second] else second


def is_stronger(first: Confidence, second: Confidence) -> bool:
    return _ORDER[first] < _ORDER[second]


def fits(given: Keys, wanted: Keys) -> bool:
    """`wanted` comes from a change, where "*" is any array element or map value."""
    return len(given) == len(wanted) and all(
        key == other or other == ELEMENT for key, other in zip(given, wanted, strict=True)
    )


def holds(given: Keys, wanted: Keys) -> bool:
    """`given` is an object that has `wanted` somewhere below it."""
    return len(given) < len(wanted) and fits(given, wanted[: len(given)])


def overlaps(given: Keys, wanted: Keys) -> bool:
    """One of the two is, or may be, a part of the other."""
    pairs = zip(given, wanted, strict=False)
    return all(key == other or other == ELEMENT or key == COMPUTED for key, other in pairs)


def pointer_keys(pointer: str | None) -> Keys:
    if not pointer:
        return ()
    parts = pointer.removeprefix("/").split("/")
    return tuple(part.replace("~1", "/").replace("~0", "~") for part in parts)


def response_keys(change: ChangeSpec) -> Keys:
    transform = change.transform
    if isinstance(transform, MoveResponseField):
        return (*transform.container, *transform.from_path)
    return pointer_keys(change.location.pointer)


def request_keys(change: ChangeSpec) -> Keys | None:
    if isinstance(change.transform, RenameRequestField):
        return (*change.transform.container, change.transform.old_name)
    if change.location.direction == "request" and change.location.pointer:
        return pointer_keys(change.location.pointer)
    return None
