"""What an approved change says about the new code, in a form that code can be compared with.

Paths and parameter lists are kept whole. A single word of a change is never enough: `charges.fee` does not
allow `charges`, and `create(to, from)` does not allow `create(from, to)`.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from fractions import Fraction

from sma.contracts import (
    ChangeSpec,
    MoveResponseField,
    RenameRequestField,
    RenameSymbol,
    SetVersionPin,
)

Path = tuple[str, ...]  # names of members; "*" is an item of a list
Param = str | Path  # a tuple holds the keys of an object, such as `{ store_id }`
Signature = tuple[list[Param], list[Param]]  # the parameters of the old and the new function

_WORD = re.compile(r"[\w$]+")
_NAME = r"[\w$-]+(?:\[\])?"
# The new name comes first in the text: "charges.fee" and "expires_at, a time". "Leave it out" is no name.
_TARGET = re.compile(rf"\s*({_NAME}(?:\.{_NAME})*)\s*(?:$|[,;:(]|\.(?:\s|$))")
_TYPE_WORDS = frozenset("string integer number boolean array object of or".split())
_FIELD_KINDS = frozenset(
    {
        "request.field_removed",
        "request.field_renamed",
        "request.field_required",
        "request.type_changed",
        "response.field_removed",
        "response.field_renamed_or_moved",
    }
)
# Seconds in one unit. The name or the description of the old field may say which one it uses.
_UNIT_WORDS = {
    "ms": Fraction(1, 1000),
    "millis": Fraction(1, 1000),
    "millisecond": Fraction(1, 1000),
    "minute": Fraction(60),
    "hour": Fraction(3600),
    "day": Fraction(86400),
    "week": Fraction(604800),
}


@dataclass
class Stated:
    """One approved change. Only the part that fits its kind is filled."""

    change: ChangeSpec
    words: set[str] = field(default_factory=set)  # every word of the new side, for values
    # A field of a request or a response.
    parents: Path = ()  # the objects around it
    field_name: str = ""
    in_body: bool = True  # false for a parameter in the address
    shapes: set[Path] = field(default_factory=set)  # new fields next to the old one, and what is in them
    is_list: bool = False
    converts: bool = False  # the type changes, so the value may need a conversion
    unit: Fraction = Fraction(1)
    droppable: bool = False  # nothing takes the place of the field
    moves: list[tuple[Path, Path]] = field(default_factory=list)  # old and new path of a response field
    # A symbol of an SDK.
    calls: set[str] = field(default_factory=set)
    symbols: list[tuple[Path, Path]] = field(default_factory=list)
    signatures: list[Signature] = field(default_factory=list)
    # An API version and the one after it.
    versions: set[tuple[str, str]] = field(default_factory=set)

    @property
    def side(self) -> str | None:
        """`request`, `response` or `sdk`. None if the change is about something else."""
        if self.change.location.symbol is not None:
            return "sdk"
        return self.change.location.direction if self.change.kind in _FIELD_KINDS else None

    @property
    def is_new_field(self) -> bool:
        return self.change.kind == "request.field_required"

    @property
    def is_retyped(self) -> bool:
        return self.change.kind == "request.type_changed"

    @property
    def was_text(self) -> bool:
        return _type_of(self.change.before).startswith("string")


def read_change(change: ChangeSpec) -> Stated:
    found = Stated(change)
    after = change.after or ""
    target = change.replacement.target if change.replacement is not None else ""
    found.words = set(_WORD.findall(f"{after} {target}")) - _TYPE_WORDS
    if isinstance(change.transform, SetVersionPin):
        found.versions = {(value, change.transform.to_value) for value in change.transform.from_values}
    if found.side == "sdk":
        _read_symbol(found, after, target)
    elif found.side is not None:
        _read_field(found, after, target)
    return found


# --- Fields ---


def _read_field(found: Stated, after: str, target: str) -> None:
    change, transform = found.change, found.change.transform
    pointer = change.location.pointer or ""
    steps = tuple(step.replace("~1", "/").replace("~0", "~") for step in pointer.split("/") if step)
    if not steps:
        return
    found.in_body = pointer.startswith("/")
    found.parents = tuple(step for step in steps[:-1] if step != "*")
    found.field_name = steps[-1] if found.in_body else steps[-1].rsplit(":", 1)[-1]
    named = _TARGET.match(target)
    new_path = _steps(named[1]) if named is not None else ()

    if found.side == "response":
        if isinstance(transform, MoveResponseField):
            found.moves = [_without_common_start(transform.from_path, transform.to_path)]
        elif new_path:
            # The text may start at the root of the answer, or at the object that holds the old field.
            found.moves = [_without_common_start(steps, new_path), ((found.field_name,), new_path)]
        return

    before_type, after_type = _type_of(change.before), _type_of(after)
    if before_type and after_type:
        found.converts = before_type != after_type
    else:
        found.converts = change.kind != "request.field_renamed"
    words = {
        word.lower().removesuffix("s") for word in split_words(f"{found.field_name} {change.before or ''}")
    }
    found.unit = next(
        (size for word, size in _UNIT_WORDS.items() if word.removesuffix("s") in words), found.unit
    )
    found.is_list = re.search(r"\b(?:array|list)\b|\[\]", f"{after} {target}") is not None
    found.shapes = _shapes(after)
    if isinstance(transform, RenameRequestField):
        found.shapes.add((transform.new_name,))
        found.is_list |= transform.wrap == "list"
    elif new_path:
        plain = tuple(step for step in new_path if step != "*")
        found.shapes |= {plain[:size] for size in range(1, len(plain) + 1)}
    found.droppable = not after and named is None and not isinstance(transform, RenameRequestField)


def _steps(text: str) -> Path:
    """`items.data[].end` is `items`, `data`, `*`, `end`."""
    return tuple(step for step in text.replace("[]", ".*").split(".") if step)


def _type_of(text: str | None) -> str:
    """`integer (unix-time)` in "ends: integer (unix-time)"."""
    _, colon, kind = (text or "").partition(":")
    return kind.strip() if colon else ""


def _without_common_start(old: Path, new: Path) -> tuple[Path, Path]:
    size = 0
    while size < min(len(old), len(new)) - 1 and old[size] == new[size]:
        size += 1
    return old[size:], new[size:]


def _shapes(text: str) -> set[Path]:
    """Every key in "card: { number: string, owner: { name } }", each with the keys around it."""
    found: set[Path] = set()
    around: list[str] = []
    name, is_key = "", True
    for part in re.findall(r"[\w$-]+|[{},:]", text):
        if part == "{":
            around.append(name)
            is_key = True
        elif part == "}":
            around = around[:-1]
            is_key = False
        elif part == ",":
            is_key = bool(around)
        elif part != ":" and is_key:
            name, is_key = part, False
            found.add((*around, name))
    return found


# --- SDK symbols ---


def _read_symbol(found: Stated, after: str, target: str) -> None:
    change, transform = found.change, found.change.transform
    assert change.location.symbol is not None
    before = change.before or ""
    name = tuple(change.location.symbol.name.split("."))
    found.calls = {name[-1], *_callee(before)[-1:]}
    old, new = _callee(before), _callee(after) or _callee(target)
    if new and len(old) > 1:
        found.symbols.append(_without_common_start(old, new))
    # `Files.del` is a method of the class whose object the text calls `files`.
    for path in (_callee(after), _callee(target)):
        if path and [*map(plain_name, path[-len(name) : -1])] == [*map(plain_name, name[-len(path) : -1])]:
            found.symbols.append(((name[-1],), (path[-1],)))
    if isinstance(transform, RenameSymbol):
        found.symbols.append(((name[-1],), (transform.new_name,)))
    old_list = _parameters(before)
    if old_list is None:
        return
    for text in (after, target):
        new_list = _parameters(text)
        if new_list is not None:
            found.signatures.append((old_list, new_list))


def _callee(text: str) -> Path:
    """`files.delete` in "files.delete(id), only for ...". Empty for a sentence."""
    match = re.match(r"\s*([\w$]+(?:\.[\w$]+)*)\s*(?:$|[(,;])", text)
    return tuple(match[1].split(".")) if match is not None else ()


def _parameters(text: str) -> list[Param] | None:
    """The parameters of "delete(fileId, { store_id })", in order. None if the text has no such list."""
    match = re.match(r"\s*[\w$.]+\s*\(", text)
    if match is None:
        return None
    found: list[Param] = []
    for part in _parts(text[match.end() :]):
        part = part.strip()
        if part.startswith("{"):
            found.append(tuple(re.findall(r"(?:^|[{,])\s*([A-Za-z_$][\w$]*)", part)))
        elif part == "...":
            return None
        elif part not in ("", "/", "*", "self"):
            name = re.match(r"(?:\*{1,2}|\.{3})?\s*[A-Za-z_$][\w$]*", part)
            found.append(name[0] if name is not None else "?")
    return found


def _parts(text: str) -> Iterator[str]:
    """The text up to the closing bracket, split at the commas outside other brackets."""
    depth = start = 0
    for index, char in enumerate(text):
        if char in "([{":
            depth += 1
        elif char in ")]}" and depth:
            depth -= 1
        elif char in ",)" and not depth:
            yield text[start:index]
            start = index + 1
            if char == ")":
                return


def split_words(name: str) -> list[str]:
    """`stripeAccount_id` is `stripe`, `account` and `id`."""
    return [word.lower() for word in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", name)]


def plain_name(name: str) -> str:
    return re.sub(r"[_$-]", "", name).lower()
