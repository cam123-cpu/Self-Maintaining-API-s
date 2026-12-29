"""Version pins: a header, an option of the client, or an attribute of the SDK module."""

from collections.abc import Iterable, Mapping

import libcst as cst

from sma.contracts import ChangeSpec, SetVersionPin

from . import urls
from .keys import Confidence
from .operations import OperationMatcher
from .pyfound import Found, Pin
from .pyhttp import HttpCall, HttpReader
from .pyindex import Index
from .pyreads import LOG_METHODS
from .pysource import PySource, dotted, string_value
from .values import Node, Tracker

_READS = ("get", "pop", "getenv", "getattr", "getheader")
_MAX_DEPTH = 5
_REASONS: dict[Confidence, str] = {
    "exact": "The version literal reaches the API",
    "probable": "No request to the API was found that uses it",
}
_SHARED = "The same value is also sent to another host"


class Pins:
    def __init__(
        self,
        tracker: Tracker,
        reader: HttpReader,
        matcher: OperationMatcher,
        indexes: Mapping[str, Index],
        calls: list[HttpCall],
        found: Found,
    ) -> None:
        self.tracker = tracker
        self.reader = reader
        self.matcher = matcher
        self.found = found
        self._indexes = indexes
        self._calls = calls
        self._sources = list(tracker.project.sources.values())

    def run(self, change: ChangeSpec, transform: SetVersionPin) -> None:
        if transform.pin == "http_header":
            self._header_pins(change, transform)
            return
        symbol = change.location.symbol
        assert symbol is not None
        accesses = {item.replace(":", ".") for item in symbol.access}
        for source in self._sources:
            index = self._indexes[source.path]
            if transform.pin == "client_option":
                for call in index.calls:
                    value = self.tracker.value(source, call.func)
                    if value is None or value.path not in accesses:
                        continue
                    for arg in call.args:
                        if arg.keyword is not None and arg.keyword.value == transform.name:
                            self._pin(change, transform, source, arg.value)
            else:
                for node in index.attributes:
                    target = source.parent(node)
                    statement = source.parent(target) if isinstance(target, cst.AssignTarget) else None
                    if isinstance(statement, cst.Assign) and node.attr.value == transform.name:
                        value = self.tracker.value(source, node)
                        if value is not None and value.path in accesses:
                            self._pin(change, transform, source, statement.value)

    def _header_pins(self, change: ChangeSpec, transform: SetVersionPin) -> None:
        ours = self._sent_headers(True)
        others = self._sent_headers(False)
        uses: list[tuple[PySource, cst.BaseExpression, int]] = []
        for source in self._sources:
            index = self._indexes[source.path]
            for display in index.dicts:
                for element in display.elements:
                    if isinstance(element, cst.DictElement) and self._is_header(
                        source, element.key, transform
                    ):
                        uses.append((source, element.value, id(display)))
            for node in index.subscripts:
                target = source.parent(node)
                statement = source.parent(target) if isinstance(target, cst.AssignTarget) else None
                key = node.slice[0].slice
                if isinstance(statement, cst.Assign) and isinstance(key, cst.Index):
                    if self._is_header(source, key.value, transform):
                        uses.append((source, statement.value, id(node.value)))
        shared = {id(self._literal(source, value)[0]) for source, value, place in uses if place in others}
        for source, value, place in uses:
            sure: Confidence = "exact" if place in ours else "probable"
            if id(self._literal(source, value)[0]) in shared:
                self._pin(change, transform, source, value, "probable", _SHARED)
            else:
                self._pin(change, transform, source, value, sure, _REASONS[sure])
        for source in self._sources:
            for value in self._neighbours(source, transform):
                reason = "The header is set in a way that is not followed"
                self._pin(change, transform, source, value, "probable", reason)

    def _neighbours(self, source: PySource, transform: SetVersionPin) -> Iterable[cst.BaseExpression]:
        """The value after the header's name in `h.setdefault(name, value)` or in a pair `(name, value)`."""
        index = self._indexes[source.path]
        for call in index.calls:
            name = (dotted(call.func) or "").rsplit(".", 1)[-1]
            if isinstance(call.func, cst.Attribute):
                name = call.func.attr.value
            if name not in (*_READS, *LOG_METHODS):
                yield from self._after_name(source, [arg.value for arg in call.args], transform)
        for pair in index.tuples:
            if len(pair.elements) == 2:
                yield from self._after_name(source, [item.value for item in pair.elements], transform)

    def _after_name(
        self, source: PySource, values: list[cst.BaseExpression], transform: SetVersionPin
    ) -> Iterable[cst.BaseExpression]:
        for name, value in zip(values, values[1:], strict=False):
            if self._is_header(source, name, transform):
                yield value

    def _is_header(self, source: PySource, key: cst.BaseExpression, transform: SetVersionPin) -> bool:
        return self.reader.fold(source, key).text.lower() == transform.name.lower()

    def _sent_headers(self, ours: bool) -> set[int]:
        """Dict displays and `session.headers` nodes that are sent to the API, or to any other host."""
        reached: set[int] = set()
        clients: set[int] = set()
        for call in self._calls:
            if self.matcher.reaches(call.url.text) != ours:
                continue
            for headers in call.headers:
                self._reach(headers, reached)
            target = self.tracker.value(call.source, call.node.func)
            if target is not None and target.origin is not None:
                clients.add(id(target.origin.node))
        for source in self._sources:
            for node in self._indexes[source.path].attributes:
                if node.attr.value != "headers":
                    continue
                owner = self.tracker.value(source, node.value)
                if owner is None or owner.origin is None or id(owner.origin.node) not in clients:
                    continue
                reached.add(id(node))
                parent = source.parent(node)
                if isinstance(parent, cst.AssignTarget):
                    statement = source.parent(parent)
                    if isinstance(statement, cst.Assign):
                        self._reach(Node(source, statement.value), reached)
                update = source.parent(parent) if isinstance(parent, cst.Attribute) else None
                if isinstance(update, cst.Call) and dotted(update.func) == f"{dotted(node)}.update":
                    for arg in update.args:
                        self._reach(Node(source, arg.value), reached)
        return reached

    def _reach(self, headers: Node, reached: set[int], depth: int = 0) -> None:
        if depth > _MAX_DEPTH:
            return
        node = headers.node
        if isinstance(node, cst.BinaryOperation) and isinstance(node.operator, cst.BitOr):
            self._reach(Node(headers.source, node.left), reached, depth + 1)
            self._reach(Node(headers.source, node.right), reached, depth + 1)
            return
        for display in self.reader.dicts(headers.source, node) or []:
            reached.add(id(display.node))
            assert isinstance(display.node, cst.Dict)
            for element in display.node.elements:
                if isinstance(element, cst.StarredDictElement):
                    self._reach(Node(display.source, element.value), reached, depth + 1)

    def _literal(self, source: PySource, value: cst.BaseExpression) -> tuple[cst.CSTNode, str | None]:
        """The string that gives the version, also when it is a constant of this file."""
        text = string_value(value)
        if text is None:
            found = self.tracker.definitions(source, value)
            if found is not None and len(found) == 1 and found[0].source is source:
                literal = string_value(found[0].node)
                if literal is not None:
                    return found[0].node, literal
        return value, text

    def _pin(
        self,
        change: ChangeSpec,
        transform: SetVersionPin,
        source: PySource,
        value: cst.BaseExpression,
        sure: Confidence = "exact",
        reason: str = _REASONS["exact"],
    ) -> None:
        """Report the literal, or the expression when the version is not a literal in this file."""
        node, text = self._literal(source, value)
        certain = True
        if text is None:
            folded = self.reader.fold(source, value)
            readable = urls.UNKNOWN not in folded.text
            text, certain = (folded.text if readable else None), folded.certain and readable
        name = f"Header {transform.name}" if transform.pin == "http_header" else transform.name
        if text is not None and certain:
            pin = Pin(source.path, source.line(source.span(node)[0]), transform.pin, text)
            if pin not in self.found.pins:
                self.found.pins.append(pin)
            if text not in transform.from_values:
                return
        else:
            sure, reason = "probable", "The version is not a literal"
        self.found.add(change, source, node, sure, reason, name)
