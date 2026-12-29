"""Where the data of a response goes: reads of one field, and places where it is no longer followed."""

from collections.abc import Callable, Iterator, Mapping

import libcst as cst

from sma.contracts import ChangeSpec, MoveResponseField

from .keys import Confidence, Keys, fits, holds, overlaps, weaker
from .pyhttp import HttpCall, HttpReader, bind_arguments
from .pyindex import CallGraph, Index
from .pysource import PySource, dotted, is_reference, is_written, string_value
from .values import COMPUTED, ELEMENT, Node, Tracker, Value

Report = Callable[[ChangeSpec, PySource, cst.CSTNode, Confidence, str, HttpCall | None], None]

LOG_METHODS = ("debug", "info", "warning", "warn", "error", "exception", "critical", "log")
_JSON_METHODS = ("get", "pop", "setdefault")
_CHANGING = ("update", "clear", "popitem", "append", "extend", "insert", "remove")
# These read the data and keep nothing of it.
_ONLY_READ = ("builtins.", "json.load", "logging.", "pprint.", "copy.", "warnings.")
_KEYS_OF = ("list", "set", "tuple", "sorted", "iter", "frozenset", "enumerate")
_MAX_FUNCTIONS = 2


class ResponseReads:
    def __init__(
        self,
        tracker: Tracker,
        reader: HttpReader,
        indexes: Mapping[str, Index],
        graph: CallGraph,
        report: Report,
    ) -> None:
        self.tracker = tracker
        self.reader = reader
        self._indexes = indexes
        self._graph = graph
        self._report = report
        self._sources = list(tracker.project.sources.values())

    def run(self, change: ChangeSpec, keys: Keys, calls: dict[int, Confidence]) -> None:
        """`calls` holds the requests of the operation, by the `id` of their node."""
        if not calls:
            return
        moves = isinstance(change.transform, MoveResponseField)
        disturbed = self._disturbed(change.transform, keys, calls) if moves else set()  # type: ignore[arg-type]
        for source in self._sources:
            for node, value in self._json_accesses(source):
                if value.kind != "json" or not fits(value.keys[:-1], keys[:-1]):
                    continue
                if value.origin is None:
                    if fits(value.keys, keys):
                        self._report(change, source, node, "possible", "One of several responses", None)
                    continue
                sure = calls.get(id(value.origin.node))
                if sure is None:
                    continue
                call = self.reader.call(value.origin)
                if fits(value.keys, keys):
                    reason = "Method and URL resolve to one operation"
                    if not value.exact:
                        sure, reason = weaker(sure, "probable"), "The value may come from another response"
                    elif id(value.origin.node) in disturbed:
                        sure = weaker(sure, "probable")
                        reason = "The same response is changed or tested in another place"
                    self._report(change, source, node, sure, reason, call)
                elif value.keys[-1] == COMPUTED:
                    self._report(change, source, node, "probable", "The key is computed", call)
        escapes = list(self._escapes(calls, keys))
        if escapes and not self._unresolved_reads(change, keys):
            for item in escapes:
                reason = "The response is passed to code that is not followed"
                self._report(change, item.source, item.node, "possible", reason, None)

    def _json_accesses(self, source: PySource) -> Iterator[tuple[cst.CSTNode, Value]]:
        index = self._indexes[source.path]
        for node in index.subscripts:
            value = self.tracker.value(source, node)
            if value is not None and value.keys and isinstance(node.slice[0].slice, cst.Index):
                yield node, value
        for call in index.calls:
            if isinstance(call.func, cst.Attribute) and call.func.attr.value in _JSON_METHODS and call.args:
                owner = self.tracker.value(source, call.func.value)
                if owner is not None and owner.kind == "json":
                    yield call, self.tracker.child(owner, call.args[0].value)
        for comparison in index.comparisons:
            if len(comparison.comparisons) == 1 and string_value(comparison.left) is not None:
                target = comparison.comparisons[0]
                owner = self.tracker.value(source, target.comparator)
                if isinstance(target.operator, cst.In | cst.NotIn) and owner is not None:
                    if owner.kind == "json":
                        yield comparison, self.tracker.child(owner, comparison.left)

    def _objects(
        self, calls: Mapping[int, Confidence], keys: Keys
    ) -> Iterator[tuple[PySource, cst.BaseExpression, Value]]:
        """Every expression that is a response, or a part of one that still holds `keys`."""
        for source in self._sources:
            index = self._indexes[source.path]
            for node in (*index.names, *index.calls, *index.subscripts, *index.attributes):
                value = self.tracker.value(source, node)
                if value is None or value.origin is None or id(value.origin.node) not in calls:
                    continue
                if value.kind in ("json", "response") and holds(value.keys, keys):
                    yield source, node, value

    # --- Writes and tests, which make a moved field mean something else ---

    def _disturbed(
        self, transform: MoveResponseField, keys: Keys, calls: Mapping[int, Confidence]
    ) -> set[int]:
        """The requests whose response is changed, or tested for the field, anywhere in the repository."""
        places = (keys, (*transform.container, transform.to_path[0]))
        found: set[int] = set()
        for source in self._sources:
            for node, value in self._json_accesses(source):
                if value.origin is None or not any(overlaps(value.keys, place) for place in places):
                    continue
                removes = isinstance(node, cst.Call) and _method_of(node) in ("pop", "setdefault")
                if removes or isinstance(node, cst.Comparison) or is_written(source, node):
                    found.add(id(value.origin.node))
        for source, node, value in self._objects(calls, keys):
            if value.kind == "json" and value.origin is not None:
                rest = tuple(place[len(value.keys) :] for place in places if len(place) > len(value.keys))
                if self._changes(source, node, rest, 0):
                    found.add(id(value.origin.node))
        return found

    def _changes(self, source: PySource, node: cst.CSTNode, places: tuple[Keys, ...], depth: int) -> bool:
        """May the expression around `node` change the object, or ask which fields it has?"""
        parent = source.parent(node)
        has_fields = places[0][0] != ELEMENT
        if isinstance(parent, cst.AugAssign):
            return parent.target is node
        if isinstance(parent, cst.Attribute) and isinstance(source.parent(parent), cst.Call):
            return parent.attr.value in _CHANGING or (parent.attr.value == "keys" and has_fields)
        if isinstance(parent, cst.For | cst.CompFor):
            return parent.iter is node and has_fields
        call = source.parent(parent) if isinstance(parent, cst.Arg) and not parent.star else None
        if not isinstance(call, cst.Call) or not isinstance(parent, cst.Arg):
            return False
        name = self._reader_name(source, call)
        if name is not None:
            return name.removeprefix("builtins.") in _KEYS_OF and has_fields
        uses = self._uses_of_argument(source, call, parent)
        return (
            uses is None
            or depth >= _MAX_FUNCTIONS
            or any(self._parameter_changes(use.source, use.node, places, depth + 1) for use in uses)
        )

    def _parameter_changes(
        self, source: PySource, use: cst.CSTNode, places: tuple[Keys, ...], depth: int
    ) -> bool:
        node = use
        given: Keys = ()
        parent = source.parent(node)
        while isinstance(parent, cst.Subscript) and parent.value is node:
            index = parent.slice[0].slice
            key = string_value(index.value) if isinstance(index, cst.Index) else None
            node, given = parent, (*given, key if key is not None else COMPUTED)
            parent = source.parent(node)
        relevant = any(overlaps(given, place) for place in places)
        if is_written(source, node):
            return relevant
        if given:
            return False
        if isinstance(parent, cst.Attribute):
            call = source.parent(parent)
            if not isinstance(call, cst.Call):
                return False
            if parent.attr.value in ("pop", "setdefault"):
                key = string_value(call.args[0].value) if call.args else None
                return key is None or any(overlaps((key,), place) for place in places)
            return parent.attr.value not in ("get", "items", "values", "copy")
        if isinstance(parent, cst.ComparisonTarget):
            test = source.parent(parent)
            left = string_value(test.left) if isinstance(test, cst.Comparison) else None
            return left is None or any(overlaps((left,), place) for place in places)
        if isinstance(parent, cst.Arg):
            return self._changes(source, node, places, depth)
        return not isinstance(parent, cst.FormattedStringExpression | cst.If | cst.UnaryOperation)

    def _reader_name(self, source: PySource, call: cst.Call) -> str | None:
        """The name of a function that only reads what it gets, or None."""
        target = self.tracker.value(source, call.func)
        if target is not None and target.kind == "path" and target.path.startswith(_ONLY_READ):
            return target.path
        if target is not None and target.path == "json.dumps":
            return target.path
        method = call.func.attr.value if isinstance(call.func, cst.Attribute) else ""
        return method if target is None and method in LOG_METHODS else None

    def _uses_of_argument(self, source: PySource, call: cst.Call, arg: cst.Arg) -> list[Node] | None:
        """Every use of the parameter that gets this argument. None if the function is not followed."""
        target = self.tracker.value(source, call.func)
        if target is None or target.kind != "function" or target.origin is None:
            return None
        function, inside = target.origin.node, target.origin.source
        arguments = bind_arguments(source, call, function) if isinstance(function, cst.FunctionDef) else None
        name = next((key for key, item in (arguments or {}).items() if item.node is arg.value), None)
        if name is None:
            return None
        names = self._indexes[inside.path].names
        return [
            Node(inside, item)
            for item in names
            if item.value == name and function in inside.ancestors(item) and is_reference(inside, item)
        ]

    # --- Escapes ---

    def _escapes(self, calls: Mapping[int, Confidence], keys: Keys) -> Iterator[Node]:
        """Expressions that take a part of a response with `keys` to a place the tracker cannot follow."""
        for source, node, value in self._objects(calls, keys):
            if self._leaves(source, node, value):
                yield Node(source, node)
        for source in self._sources:
            for call in self._indexes[source.path].calls:
                if _method_of(call) not in ("items", "values") or not isinstance(call.func, cst.Attribute):
                    continue
                owner = self.tracker.value(source, call.func.value)
                if owner is None or owner.origin is None or id(owner.origin.node) not in calls:
                    continue
                # The values of a map are not followed through a loop.
                if owner.kind == "json" and fits((*owner.keys, ELEMENT), keys[: len(owner.keys) + 1]):
                    yield Node(source, call)

    def _leaves(self, source: PySource, node: cst.CSTNode, value: Value) -> bool:
        parent = source.parent(node)
        while isinstance(parent, cst.Await | cst.IfExp | cst.BooleanOperation):
            node, parent = parent, source.parent(parent)
        if isinstance(parent, cst.Return):
            return not self._is_followed(source, parent, value)
        if isinstance(parent, cst.Arg):
            return not self._stays(source, parent)
        if isinstance(parent, cst.Assign):
            targets = [item.target for item in parent.targets]
            return parent.value is node and any(
                isinstance(item, cst.Subscript)
                or (isinstance(item, cst.Attribute) and self.tracker.value(source, item.value) is None)
                for item in targets
            )
        if isinstance(parent, cst.Match):
            return parent.subject is node
        if isinstance(parent, cst.ListComp | cst.GeneratorExp | cst.SetComp | cst.DictComp):
            return self.tracker.value(source, parent) is None
        kinds = (cst.Yield, cst.Element, cst.DictElement, cst.StarredElement, cst.StarredDictElement)
        return isinstance(parent, (*kinds, cst.BinaryOperation, cst.Lambda))

    def _is_followed(self, source: PySource, statement: cst.CSTNode, value: Value) -> bool:
        """Every caller of the function that returns the data was found and holds this response."""
        function = source.enclosing_function(statement)
        callers = self._graph.callers(function) if function is not None else []
        results = [self.tracker.value(item.source, item.node) for item in callers]
        return bool(results) and all(item is not None and item.origin == value.origin for item in results)

    def _stays(self, source: PySource, arg: cst.Arg, depth: int = 0) -> bool:
        call = source.parent(arg)
        if not isinstance(call, cst.Call):
            return False
        name = self._reader_name(source, call)
        if name is not None:
            return name not in ("json.dumps", "builtins.map") or isinstance(call.args[0].value, cst.Lambda)
        target = self.tracker.value(source, call.func)
        value = self.tracker.value(source, call)
        if target is not None and target.kind == "path" and value is not None and value.kind == "response":
            return True  # sent on as a request, for example `session.send(request)`
        uses = self._uses_of_argument(source, call, arg)
        if uses is None or arg.star or depth >= _MAX_FUNCTIONS:
            return False
        for use in uses:
            parent = use.source.parent(use.node)
            if isinstance(parent, cst.Arg) and not self._stays(use.source, parent, depth + 1):
                return False
            leaving = (cst.Return, cst.Yield, cst.Element, cst.DictElement, cst.Match, cst.BinaryOperation)
            if isinstance(parent, (*leaving, cst.StarredElement, cst.StarredDictElement, cst.Assign)):
                return False
        return True

    def _unresolved_reads(self, change: ChangeSpec, keys: Keys) -> bool:
        """Reads of the same key from values nobody knows. True if there is one."""
        reason = "The key matches, and the response is passed to code that is not followed"
        found = False
        for source in self._sources:
            index = self._indexes[source.path]
            accesses: list[tuple[cst.CSTNode, cst.BaseExpression, cst.BaseExpression]] = [
                (node, node.value, node.slice[0].slice.value)
                for node in index.subscripts
                if isinstance(node.slice[0].slice, cst.Index)
            ]
            accesses += [
                (call, call.func.value, call.args[0].value)
                for call in index.calls
                if isinstance(call.func, cst.Attribute) and call.func.attr.value == "get" and call.args
            ]
            for node, owner, key in accesses:
                if string_value(key) != keys[-1] or self.tracker.value(source, owner) is not None:
                    continue
                outer = _outer_key(owner)
                if outer is None or (len(keys) > 1 and keys[-2] == outer):
                    self._report(change, source, node, "possible", reason, None)
                    found = True
        return found


def _method_of(call: cst.Call) -> str | None:
    return call.func.attr.value if isinstance(call.func, cst.Attribute) else dotted(call.func)


def _outer_key(node: cst.BaseExpression) -> str | None:
    if isinstance(node, cst.Subscript) and isinstance(node.slice[0].slice, cst.Index):
        return string_value(node.slice[0].slice.value) or COMPUTED
    return None
