"""Works out what a converted value is: a duration, a moment, or the value itself.

A field such as `expires_in` can become `expires_at`, and then the new value has to be computed. A list of
harmless functions is not enough for that: `now - duration`, a second duration, or the wrong unit are made of
the same words. So this follows the type and the unit through the expression, and refuses the rest.
"""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from fractions import Fraction

from sma.safety.outline import Chain, Entry, Group, Items, Part
from sma.safety.tokens import Token

SECOND, MILLISECOND = Fraction(1), Fraction(1, 1000)
_UNITS = {
    "seconds": SECOND,
    "milliseconds": MILLISECOND,
    "minutes": Fraction(60),
    "hours": Fraction(3600),
    "days": Fraction(86400),
    "weeks": Fraction(604800),
}
_CASTS = {
    True: frozenset({"int", "float", "str", "round", "decimal.Decimal"}),
    False: frozenset({"Number", "String", "parseInt", "parseFloat"}),
}
_ROUNDS = frozenset({"floor", "ceil", "round", "trunc"})
_NUMBERS = ("given", "time", "span")
_DATE_FORMAT = re.compile(r"%Y-%m-%dT%H:%M:%S(?:\.%f)?(?:Z|%z|\+00:00)")


class NotAConversion(Exception):
    """The reason, in words that follow "the edit"."""


@dataclass(frozen=True)
class Value:
    # given: the replaced value. other: a value that needs no reason here, such as one the change states.
    # number: a constant. time and span: a moment and a duration as a number. date and length: as an object.
    # local: a date without a time zone. text: a date as text. zone: a time zone.
    kind: str
    unit: Fraction = SECOND
    has_given: bool = False
    is_converted: bool = False


@dataclass
class Converter:
    python: bool
    unit: Fraction  # of the replaced value, if it is a duration or a moment
    is_moment: bool  # the replaced value keeps its meaning, so it is no duration
    was_text: bool
    known: Callable[[Items], Value | None]  # a whole expression that the caller knows
    leaf: Callable[[Chain], tuple[Value, int] | None]  # the same for the start of a chain, with its length
    resolve: Callable[[str], str | None]  # `timedelta` is "datetime.timedelta", and None if it is redefined

    def value(self, items: Items) -> Value:
        known = self.known(items)
        if known is not None:
            return known
        terms = _split(items, "+")
        if len(terms) == 1:
            return self._product(items)
        if len(terms) != 2:
            raise NotAConversion("adds up more than a moment and a duration")
        first, second = (self._product(term) for term in terms)
        given = first.has_given or second.has_given
        for one, other in ((first, second), (second, first)):
            moment, span = self._as("time", one), self._as("span", other)
            if (moment.kind, span.kind) == ("time", "span") and moment.unit == span.unit:
                return Value("time", moment.unit, given, True)
            if self.python and one.kind in ("date", "local") and other.kind == "length":
                return replace(one, has_given=given)
        raise NotAConversion("adds something that is not a duration in the same unit to a moment")

    def _as(self, kind: str, value: Value) -> Value:
        """The replaced value is a duration, or a moment if only its type changes."""
        if value.kind != "given" or (kind == "time") != self.is_moment:
            return value
        return Value(kind, self.unit, True, True)

    def _product(self, items: Items) -> Value:
        """`seconds * 1000` is the same duration in another unit."""
        result: Value | None = None
        sign, start = "", 0
        for index in range(len(items) + 1):
            item = items[index] if index < len(items) else None
            if item is not None and not (isinstance(item, Token) and item.text in ("*", "/", "//")):
                continue
            value = self._operand(items[start:index])
            result = value if result is None else self._scaled(result, sign, value)
            sign, start = item.text if isinstance(item, Token) else "", index + 1
        assert result is not None
        return result

    def _scaled(self, left: Value, sign: str, right: Value) -> Value:
        if sign == "*" and left.kind == "number":
            left, right = right, left
        if right.kind != "number" or not right.unit:
            raise NotAConversion("multiplies or divides by something that is not a fixed number")
        factor = 1 / right.unit if sign == "*" else right.unit
        if left.kind == "number":
            return Value("number", left.unit / factor)
        left = self._as("time" if self.is_moment else "span", left)
        if left.kind not in ("time", "span"):
            raise NotAConversion("calculates with a value that is no time")
        return replace(left, unit=left.unit * factor, is_converted=True)

    def _operand(self, items: Items) -> Value:
        is_new = (
            len(items) == 2 and isinstance(items[0], Token) and items[0].text == "new" and not self.python
        )
        chain = items[-1] if len(items) == 1 + is_new else None
        if not isinstance(chain, Chain):
            raise NotAConversion("computes the new value in a way that cannot be checked")
        if is_new:
            value, size = self._new_date(chain), 2
        else:
            value, size = self._start(chain)
        parts = chain.parts[size:]
        for index in range(0, len(parts), 2):
            name, call = parts[index], parts[index + 1] if index + 1 < len(parts) else None
            if not isinstance(name, Token) or not isinstance(call, Group) or call.open != "(":
                raise NotAConversion("reads a part of the value")
            value = self._method(value, name.text, call.entries)
        return value

    def _start(self, chain: Chain) -> tuple[Value, int]:
        known = self.leaf(chain)
        if known is not None:
            return known
        head, parts = chain.parts[0], chain.parts
        if isinstance(head, Group):
            if head.open != "(" or len(head.entries) != 1 or head.is_tuple:
                raise NotAConversion("computes the new value in a way that cannot be checked")
            return self.value(head.entries[0].items), 1
        if head.kind == "number":
            return Value("number", _number(head.text)), 1
        name = self.resolve(head.text) if head.kind == "name" else None
        if name is None:
            raise NotAConversion("uses a value that the approved change does not state")
        size = 1
        while size < len(parts):
            member = parts[size]
            if name in _CASTS[self.python] or not isinstance(member, Token):
                break
            name, size = f"{name}.{member.text}", size + 1
        if name in ("datetime.timezone.utc", "datetime.UTC"):
            return Value("zone"), size
        call = parts[size] if size < len(parts) else None
        if not isinstance(call, Group) or call.open != "(":
            raise NotAConversion("uses a function without calling it")
        return self._call(name, call.entries), size + 1

    def _call(self, name: str, entries: Sequence[Entry]) -> Value:
        if name in _CASTS[self.python] or (name.startswith("Math.") and name[5:] in _ROUNDS):
            return self._cast(self.value(_only(entries)))
        if name == "Date.now" and not entries:
            return Value("time", MILLISECOND, is_converted=True)
        if name == "datetime.datetime.now":
            return Value(
                "date" if entries and self._is_zone(entries[0], "tz") else "local", is_converted=True
            )
        if name == "datetime.datetime.fromtimestamp" and entries and entries[0].label is None:
            moment = self._as("time", self.value(entries[0].items))
            if (moment.kind, moment.unit) == ("time", SECOND) and len(entries) < 3:
                aware = len(entries) == 2 and self._is_zone(entries[1], "tz")
                return Value("date" if aware else "local", has_given=moment.has_given, is_converted=True)
        if name == "datetime.datetime.fromisoformat":
            return self._read_date(self.value(_only(entries)))
        if name == "datetime.timedelta" and len(entries) == 1 and entries[0].label in _UNITS:
            span = self._as("span", self.value(entries[0].items))
            if (span.kind, span.unit) == ("span", _UNITS[entries[0].label or ""]):
                return Value("length", has_given=span.has_given, is_converted=True)
            raise NotAConversion("uses a duration in another unit than the approved change")
        raise NotAConversion("uses a function that is not a known conversion")

    def _new_date(self, chain: Chain) -> Value:
        """`new Date()` is the current time, and `new Date(x)` takes milliseconds."""
        head, call = chain.parts[0], chain.parts[1] if len(chain.parts) > 1 else None
        is_date = isinstance(head, Token) and head.kind == "name" and self.resolve(head.text) == "Date"
        if not is_date or not isinstance(call, Group) or call.open != "(":
            raise NotAConversion("makes an object that is no date")
        if not call.entries:
            return Value("date", is_converted=True)
        value = self.value(_only(call.entries))
        if value.kind == "given" and self.was_text:
            return self._read_date(value)
        moment = self._as("time", value)
        if (moment.kind, moment.unit) != ("time", MILLISECOND):
            raise NotAConversion("makes a date from something that is no moment in milliseconds")
        return Value("date", has_given=moment.has_given, is_converted=True)

    def _read_date(self, value: Value) -> Value:
        if value.kind != "given" or not (self.was_text and self.is_moment):
            raise NotAConversion("reads a date from a value that is no text")
        return Value("date", has_given=True, is_converted=True)

    @staticmethod
    def _cast(value: Value) -> Value:
        if value.kind not in (*_NUMBERS, "other"):
            raise NotAConversion("turns a value into another type, and it is no plain number or text")
        return replace(value, is_converted=True)

    def _is_zone(self, entry: Entry, label: str) -> bool:
        if entry.label not in (None, label) or self.value(entry.items).kind != "zone":
            raise NotAConversion("uses an option of a date that is not a known conversion")
        return True

    def _method(self, value: Value, name: str, entries: Sequence[Entry]) -> Value:
        kind = value.kind
        text = _text(entries[0]) if len(entries) == 1 else None
        if not self.python:
            if name == "toString" and kind in _NUMBERS and not entries:
                return self._cast(value)
            if kind == "date" and not entries:
                if name == "getTime":
                    return replace(value, kind="time", unit=MILLISECOND)
                if name in ("toISOString", "toJSON"):
                    return replace(value, kind="text")
        elif kind in ("date", "local"):
            if name == "timestamp" and not entries:
                return replace(value, kind="time", unit=SECOND)
            if name == "astimezone" and len(entries) == 1 and self._is_zone(entries[0], "tz"):
                return replace(value, kind="date")
            if name == "replace" and len(entries) == 1 and entries[0].label == "microsecond":
                if self.value(entries[0].items) == Value("number", Fraction(0)):
                    return value
            if kind == "date" and name == "isoformat":
                if not entries or (entries[0].label == "timespec" and text in ("seconds", "milliseconds")):
                    return replace(value, kind="text")
            if kind == "date" and name == "strftime" and text and _DATE_FORMAT.fullmatch(text):
                return replace(value, kind="text")
        elif kind == "text" and name == "replace" and [*map(_text, entries)] == ["+00:00", "Z"]:
            return value
        raise NotAConversion("uses a method that is not a known conversion")


def _split(items: Items, sign: str) -> list[Items]:
    found: list[Items] = []
    start = 0
    for index, item in enumerate(items):
        if isinstance(item, Token) and item.kind == "op" and item.text == sign:
            found.append(items[start:index])
            start = index + 1
    return [*found, items[start:]]


def _only(entries: Sequence[Entry]) -> Items:
    if len(entries) != 1 or entries[0].label is not None:
        raise NotAConversion("gives a conversion more than the value")
    return entries[0].items


def _text(entry: Entry) -> str | None:
    chain = entry.items[0] if len(entry.items) == 1 else None
    part: Part | None = chain.parts[0] if isinstance(chain, Chain) and len(chain.parts) == 1 else None
    return part.text if isinstance(part, Token) and part.kind == "string" else None


def _number(text: str) -> Fraction:
    plain = text.replace("_", "")
    if not re.fullmatch(r"\d{1,9}(?:\.\d{1,9})?", plain):
        raise NotAConversion("uses a number that is not written in a plain way")
    return Fraction(plain)
