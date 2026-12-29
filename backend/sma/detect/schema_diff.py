"""Compare two JSON Schemas from the caller's side: what may break code that already works?"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from typing import Any

from sma.detect.findings import Finding, Findings
from sma.detect.load import Document, look_up
from sma.detect.renames import Named, pair_renames
from sma.detect.schema_view import Placed, View, describe, view
from sma.errors import InputLimitExceeded

MAX_POINTER_PARTS = 40
MAX_STEPS = 1_000_000
_UPPER = ("maximum", "exclusiveMaximum", "maxLength", "maxItems", "maxProperties")
_LOWER = ("minimum", "exclusiveMinimum", "minLength", "minItems", "minProperties")


@dataclass(frozen=True)
class Place:
    method: str
    path: str
    direction: str  # request or response
    pointer: str = ""

    def child(self, name: str) -> "Place":
        return replace(self, pointer=f"{self.pointer}/{name.replace('~', '~0').replace('/', '~1')}")

    @property
    def label(self) -> str:
        return self.pointer.rsplit("/", 1)[-1].replace("~1", "/").replace("~0", "~") or "body"


class SchemaDiff:
    def __init__(self, old: Document, new: Document, findings: Findings) -> None:
        self._old, self._new, self._findings = old, new, findings
        self._changed_refs = _changed_references(old, new)
        self._stack: list[tuple[str | None, str | None]] = []
        self._steps = 0

    def same(self, old: Any, new: Any) -> bool:
        """Equal text, and every reference inside leads to equal text."""
        return bool(old == new) and self._changed_refs.isdisjoint(references(old))

    def compare(self, old: Placed, new: Placed, place: Place) -> None:
        if self.same(old.node, new.node):
            return
        self._steps += 1
        if self._steps > MAX_STEPS:
            raise InputLimitExceeded("the comparison needs too many steps")
        if place.pointer.count("/") > MAX_POINTER_PARTS:
            self._unknown(place, old, new, "nested too deeply to compare")
            return
        pair = (_reference(old.node), _reference(new.node))
        if pair != (None, None):
            if pair in self._stack:
                self._findings.note(
                    "Recursive schemas are compared once; deeper levels repeat the same changes"
                )
                return
            self._stack.append(pair)
        try:
            self._views(old, new, place)
        finally:
            if pair != (None, None):
                self._stack.pop()

    def _views(self, old: Placed, new: Placed, place: Place) -> None:
        before, after = view(self._old, old), view(self._new, new)
        where = _Where(self._findings, place, old.at, new.at, before, after)
        for key in sorted(before.opaque.keys() | after.opaque.keys()):
            if not self.same(before.opaque.get(key), after.opaque.get(key)):
                self._unknown(place, old, new, f"`{key}` changed")
        if not _compare_types(where):
            return
        _compare_enum(where)
        _compare_limits(where)
        _compare_default(where)
        self._compare_props(where)
        if before.items is not None and after.items is not None:
            self.compare(before.items, after.items, place.child("*"))
        self._compare_extra(where)
        if before.variants or after.variants:
            self._compare_variants(where, old, new)

    def _unknown(self, place: Place, old: Placed, new: Placed, what: str) -> None:
        self._findings.add(
            Finding(
                "unknown", "unknown", place.method, place.path, place.pointer, place.direction,
                before=f"{place.label}: {what}", old_at=old.at, new_at=new.at,
            )
        )  # fmt: skip

    # --- Object fields ---

    def _compare_props(self, where: "_Where") -> None:
        old, new = where.old, where.new
        hidden = "readOnly" if where.is_request else "writeOnly"
        old_props = {k: v for k, v in old.props.items() if not self._flag(self._old, v, hidden)}
        new_props = {k: v for k, v in new.props.items() if not self._flag(self._new, v, hidden)}
        removed = {name: placed for name, placed in old_props.items() if name not in new_props}
        added = {name: placed for name, placed in new_props.items() if name not in old_props}
        renamed = self._pair(removed, added)
        for name, placed in removed.items():
            self._removed_field(where, name, placed, added.get(renamed.get(name, "")), renamed.get(name))
        for name, placed in added.items():
            if name in renamed.values():
                continue
            if where.is_request and name in new.required:
                where.at(name).add(
                    "request.field_required", "breaking",
                    None, f"{name}: {describe(view(self._new, placed))}", new_at=placed.at,
                )  # fmt: skip
            else:
                where.findings.ignore("added fields")
        for name in [name for name in old_props if name in new_props]:
            self._common_field(where, name, old_props[name], new_props[name])

    def _pair(self, removed: dict[str, Placed], added: dict[str, Placed]) -> dict[str, str]:
        if not removed or not added:
            return {}
        return pair_renames(
            {name: _named(self._old, placed) for name, placed in removed.items()},
            {name: _named(self._new, placed) for name, placed in added.items()},
        )

    def _removed_field(
        self, where: "_Where", name: str, old: Placed, new: Placed | None, new_name: str | None
    ) -> None:
        before = f"{name}: {describe(view(self._old, old))}"
        if new is None:
            kind = f"{where.place.direction}.field_removed"
            where.at(name).add(
                kind, "conditional", before, None, old_at=old.at,
                works_on="both" if where.is_request else "new_only",
            )  # fmt: skip
            return
        kind = "request.field_renamed" if where.is_request else "response.field_renamed_or_moved"
        after = f"{new_name}: {describe(view(self._new, new))}"
        where.at(name).add(kind, "breaking", before, after, old_at=old.at, new_at=new.at, renamed_to=new_name)

    def _common_field(self, where: "_Where", name: str, old: Placed, new: Placed) -> None:
        was_required, is_required = name in where.old.required, name in where.new.required
        child = where.at(name)
        if where.is_request and is_required and not was_required:
            text = describe(view(self._new, new))
            child.add(
                "request.field_required", "breaking", f"{name}?: {text}", f"{name}: {text}",
                old_at=old.at, new_at=new.at, works_on="both",
            )  # fmt: skip
        elif not where.is_request and was_required and not is_required:
            child.add(
                "response.type_changed", "conditional", f"{name}: always present", f"{name}: may be absent",
                old_at=old.at, new_at=new.at, works_on="both",
            )  # fmt: skip
        if self._flag(self._new, new, "deprecated") and not self._flag(self._old, old, "deprecated"):
            child.add("lifecycle.deprecated", "deprecation", name, f"{name} (deprecated)", old_at=old.at,
                      new_at=new.at)  # fmt: skip
        self.compare(old, new, child.place)

    def _flag(self, document: Document, placed: Placed, key: str) -> bool:
        node = placed.node
        if isinstance(node, dict) and node.get(key) is True:
            return True
        reference = _reference(node)
        target = look_up(document.root, reference) if reference else None
        return isinstance(target, dict) and target.get(key) is True

    def _compare_extra(self, where: "_Where") -> None:
        old, new = where.old.extra, where.new.extra
        if isinstance(old, Placed) and isinstance(new, Placed):
            self.compare(old, new, where.place.child("*"))
        elif where.is_request and new is False and old is not False:
            where.add("request.constraint_tightened", "breaking", "other fields allowed", "no other fields")
        elif isinstance(new, Placed) and where.is_request:
            where.add("unknown", "unknown", "`additionalProperties` changed", None)
        elif isinstance(old, Placed) and not where.is_request:
            where.add("unknown", "unknown", "`additionalProperties` changed", None)

    # --- oneOf and anyOf ---

    def _compare_variants(self, where: "_Where", old: Placed, new: Placed) -> None:
        before, after = where.old.variants or [old], where.new.variants or [new]
        if not (where.old.variants and where.new.variants) and (where.old.is_open or where.new.is_open):
            where.add("unknown", "unknown", describe(where.old), describe(where.new))
            return
        pairs, gone, extra = self._match_variants(list(before), list(after))
        for left, right in pairs:
            if (left.node, right.node) != (old.node, new.node):
                self.compare(left, right, where.place)
        texts = (describe(where.old), describe(where.new))
        if where.is_request and gone:
            where.add("request.type_changed", "breaking", f"{texts[0]}: {len(before)} forms",
                      f"{texts[1]}: {len(gone)} form(s) no longer accepted")  # fmt: skip
        elif not where.is_request and extra:
            where.add("response.type_changed", "conditional", f"{texts[0]}: {len(before)} form(s)",
                      f"{texts[1]}: {len(extra)} new form(s)")  # fmt: skip
        elif gone or extra:
            where.findings.ignore("union forms that cannot break a caller")

    def _match_variants(
        self, old: list[Placed], new: list[Placed]
    ) -> tuple[list[tuple[Placed, Placed]], list[Placed], list[Placed]]:
        """Pair by equality, then by schema name, title or type. What is left really came or went."""
        pairs: list[tuple[Placed, Placed]] = []
        tests: list[Callable[[Placed, Placed], bool]] = [
            lambda a, b: self.same(a.node, b.node),
            lambda a, b: self._variant_name(self._old, a) == self._variant_name(self._new, b),
        ]
        for matches in tests:
            for left in list(old):
                right = next((item for item in new if matches(left, item)), None)
                if right is not None:
                    pairs.append((left, right))
                    old.remove(left)
                    new.remove(right)
        return pairs, old, new

    def _variant_name(self, document: Document, placed: Placed) -> str:
        reference = _reference(placed.node)
        title = document.titles.get(id(placed.node))
        shape = view(document, placed)
        return reference or title or " ".join(sorted(shape.types)) or "any"


@dataclass(frozen=True)
class _Where:
    """The place of a comparison and both views there."""

    findings: Findings
    place: Place
    old_at: str
    new_at: str
    old: View
    new: View

    @property
    def is_request(self) -> bool:
        return self.place.direction == "request"

    def at(self, name: str) -> "_Where":
        return replace(self, place=self.place.child(name))

    def add(
        self,
        kind: str,
        effect: str,
        before: str | None,
        after: str | None,
        old_at: str | None = None,
        new_at: str | None = None,
        renamed_to: str | None = None,
        works_on: str = "new_only",
    ) -> None:
        place = self.place
        self.findings.add(
            Finding(
                kind, effect, place.method, place.path, place.pointer, place.direction, None,
                before, after, old_at or self.old_at, new_at or self.new_at, renamed_to, works_on,
            )
        )  # fmt: skip


def _compare_types(where: _Where) -> bool:
    """Report type, format and null changes. False when going deeper makes no sense."""
    old, new, label = where.old, where.new, where.place.label
    kind = f"{where.place.direction}.type_changed"
    texts = (f"{label}: {describe(old)}", f"{label}: {describe(new)}")
    wide, narrow = (new, old) if where.is_request else (old, new)
    if old.is_open or new.is_open:
        if old.is_open != new.is_open and not wide.is_open:
            where.add(kind, "conditional", *texts)
        return False
    fits = not wide.types or bool(narrow.types) and all(_accepts(wide.types, name) for name in narrow.types)
    if not fits:
        where.add(kind, "breaking" if narrow.types else "conditional", *texts)
        if not old.types & new.types:
            return False
    if narrow.nullable and not wide.nullable:
        where.add(kind, "breaking", *texts)
    if old.format != new.format and wide.format is not None:
        where.add(kind, "conditional", *texts)
    return True


def _accepts(types: frozenset[str], name: str) -> bool:
    return name in types or (name == "integer" and "number" in types)


def _compare_enum(where: _Where) -> None:
    old, new, label = where.old.enum, where.new.enum, where.place.label
    wide, narrow = (new, old) if where.is_request else (old, new)
    if wide is None:
        if narrow is not None:
            where.findings.ignore("allowed values that cannot break a caller")
        return
    extra = None if narrow is None else [value for value in narrow if value not in wide]
    if extra == []:
        if old != new:
            where.findings.ignore("allowed values that cannot break a caller")
        return
    listed = ", ".join(extra[:20]) if extra else "any value"
    if where.is_request:
        where.add("request.constraint_tightened", "breaking", f"{label}: {listed}",
                  f"{label}: only {describe(where.new)}")  # fmt: skip
    else:
        where.add("response.enum_added", "conditional", f"{label}: {describe(where.old)}",
                  f"{label}: also {listed}", works_on="both")  # fmt: skip


def _compare_limits(where: _Where) -> None:
    old, new = where.old.limits, where.new.limits
    changed = [key for key in sorted(old.keys() | new.keys()) if old.get(key) != new.get(key)]
    if not where.is_request:
        if changed:
            where.findings.ignore("limits on response values")
        return
    tighter = [key for key in changed if _is_tighter(key, old.get(key), new.get(key))]
    if tighter:
        label = where.place.label
        effect = "conditional" if set(tighter) <= {"pattern", "multipleOf"} else "breaking"
        where.add(
            "request.constraint_tightened", effect,
            f"{label}: {_limit_text(tighter, old)}", f"{label}: {_limit_text(tighter, new)}", works_on="both",
        )  # fmt: skip
    elif changed:
        where.findings.ignore("looser request limits")


def _is_tighter(key: str, old: Any, new: Any) -> bool:
    if new is None or new is False:
        return False
    if old is None or not isinstance(old, int | float) or not isinstance(new, int | float):
        return True
    if key in _UPPER:
        return new < old
    return new > old if key in _LOWER else True


def _limit_text(keys: list[str], limits: dict[str, Any]) -> str:
    return ", ".join(f"{key} {limits[key]}" if key in limits else f"no {key}" for key in keys)


def _compare_default(where: _Where) -> None:
    old, new, label = where.old.default, where.new.default, where.place.label
    if old == new:
        return
    if not where.is_request:
        where.findings.ignore("default values in responses")
        return
    where.add(
        "request.default_changed", "behavioral",
        f"{label}: default {old or 'not stated'}", f"{label}: default {new or 'not stated'}", works_on="both",
    )  # fmt: skip


def _named(document: Document, placed: Placed) -> Named:
    return Named(
        type_text=describe(view(document, placed)),
        description=document.descriptions.get(id(placed.node), ""),
    )


# --- References ---


def _reference(node: Any) -> str | None:
    value = node.get("$ref") if isinstance(node, dict) else None
    return value if isinstance(value, str) else None


def references(node: Any) -> Iterator[str]:
    pending = [node]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            reference = item.get("$ref")
            if isinstance(reference, str):
                yield reference
            pending.extend(value for value in item.values() if isinstance(value, dict | list))
        elif isinstance(item, list):
            pending.extend(value for value in item if isinstance(value, dict | list))


def _changed_references(old: Document, new: Document) -> set[str]:
    """References whose target differs, directly or through other references."""
    users: dict[str, set[str]] = {}
    changed: list[str] = []
    for reference in old.references | new.references:
        left, right = look_up(old.root, reference), look_up(new.root, reference)
        if left is None or left != right:
            changed.append(reference)
            continue
        for inner in references(left):
            users.setdefault(inner, set()).add(reference)
    result = set(changed)
    while changed:
        for user in users.get(changed.pop(), ()):
            if user not in result:
                result.add(user)
                changed.append(user)
    return result
