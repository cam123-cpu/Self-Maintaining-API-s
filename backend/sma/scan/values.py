"""Binding tracker: what does a Python expression hold?

It follows names, `self.x`, `with ... as`, loops and local functions back to an import. Every value carries
the number of assignments on the way (`hops`); the scanner calls a site exact only up to `MAX_HOPS`.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import Any, Literal

import libcst as cst
from libcst.metadata import Assignment, BuiltinAssignment, ImportAssignment

from . import httplibs
from .project import Project
from .pysource import FUNCTION_SCOPES, PySource, dotted, import_module, is_written, string_value

MAX_HOPS = 2
_MAX_DEPTH = 40
_MAX_CALLS = 2
ELEMENT = "*"
COMPUTED = "?"

Kind = Literal[
    "path", "response", "raw", "json", "class", "instance", "function", "module", "display", "other"
]


@dataclass(frozen=True)
class Node:
    """A syntax node and the file it is in. Compared by identity."""

    source: PySource
    node: cst.CSTNode

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Node) and self.node is other.node

    def __hash__(self) -> int:
        return id(self.node)


@dataclass(frozen=True)
class Value:
    kind: Kind
    # Dotted path from an import, such as "openai.OpenAI().files".
    path: str = ""
    # The call that made this client, response or JSON value; or the local class, function or module;
    # or the list or dict display that holds known values.
    origin: Node | None = None
    keys: tuple[str, ...] = ()
    hops: int = field(default=0, compare=False)
    certain: bool = field(default=True, compare=False)

    @property
    def exact(self) -> bool:
        return self.certain and self.hops <= MAX_HOPS


OTHER = Value("other")
_SAME_ELEMENTS = tuple(
    f"builtins.{name}" for name in ("list", "tuple", "sorted", "reversed", "iter", "filter", "dict")
)


class Tracker:
    def __init__(self, project: Project, packages: Iterable[str] = ()) -> None:
        self.project = project
        # When a name can hold different things, one that comes from these packages is the one to report.
        self.packages = frozenset(packages)
        self._cache: dict[int, Value | None] = {}
        self._active: set[int] = set()
        self._calls = 0
        self._cuts = 0
        self._writes: dict[str, list[tuple[PySource, cst.Attribute]]] | None = None
        self._subclasses: dict[Node, list[Node]] | None = None
        self._open: set[tuple[str, int, str]] = set()

    def value(self, source: PySource, node: cst.CSTNode) -> Value | None:
        """None means unknown, for example an untyped parameter. `OTHER` means known to be unrelated."""
        key = id(node)
        if key in self._cache:
            return self._cache[key]
        if key in self._active or len(self._active) > _MAX_DEPTH:
            self._cuts += 1
            return None
        cuts = self._cuts
        self._active.add(key)
        try:
            result = self._evaluate(source, node)
        finally:
            self._active.discard(key)
        # A result that was cut short depends on where the evaluation started.
        if not self._active or cuts == self._cuts:
            self._cache[key] = result
        return result

    def definitions(self, source: PySource, node: cst.CSTNode) -> list[Node] | None:
        """The expressions that a name or attribute can hold. None if one of them cannot be seen."""
        if isinstance(node, cst.Name):
            return self._name_definitions(source, node)
        if isinstance(node, cst.Attribute):
            base = self.value(source, node.value)
            if base is None or base.origin is None:
                return None
            if base.kind == "module":
                return self._global_definitions(base.origin.source, node.attr.value)
            if base.kind in ("class", "instance"):
                return self._member_definitions(base.origin, node.attr.value)
        return None

    def _merge(self, values: list[Value | None]) -> Value | None:
        """All agree: that value. Some differ: the first useful one, no longer certain."""
        known = [value for value in values if value is not None and value.kind not in ("other", "display")]
        if not known:
            if any(value is not None and value.kind == "display" for value in values):
                return values[0] if len(values) == 1 else None
            return OTHER if values and all(value is not None for value in values) else None
        ours = [value for value in known if value.path.split(".")[0].removesuffix("()") in self.packages]
        first = (ours or known)[0]
        same = len(known) == len(values) and all(_agree(value, first) for value in known)
        if any(value.origin != first.origin for value in known):
            first = replace(first, origin=None)
        hops = max(value.hops for value in known)
        return replace(first, hops=hops, certain=same and all(value.certain for value in known))

    @contextmanager
    def _enter(self, step: str, place: object, name: str) -> Iterator[bool]:
        """False when this look-up is already going on: modules can import each other in a circle."""
        key = (step, id(place), name)
        if key in self._open:
            self._cuts += 1
            yield False
            return
        self._open.add(key)
        try:
            yield True
        finally:
            self._open.discard(key)

    # --- Expressions ---

    def _evaluate(self, source: PySource, node: cst.CSTNode) -> Value | None:
        if isinstance(node, cst.Name):
            return self._name(source, node)
        if isinstance(node, cst.Attribute):
            return self._attribute(source, node)
        if isinstance(node, cst.Call):
            return self._call(source, node)
        if isinstance(node, cst.Subscript):
            return self._subscript(source, node)
        if isinstance(node, cst.Await):
            return self.value(source, node.expression)
        if isinstance(node, cst.NamedExpr):
            return self.value(source, node.value)
        if isinstance(node, cst.IfExp):
            return self._merge([self.value(source, node.body), self.value(source, node.orelse)])
        if isinstance(node, cst.BooleanOperation):
            return self._merge([self.value(source, node.left), self.value(source, node.right)])
        if isinstance(node, cst.BaseComp):
            return self._comprehension(source, node)
        if isinstance(node, cst.Dict | cst.List | cst.Set | cst.Tuple):
            return self._display(source, node)
        literals = (cst.BaseString, cst.BaseNumber, cst.Comparison, cst.UnaryOperation, cst.Lambda)
        if isinstance(node, literals):
            return OTHER
        return None

    def _comprehension(self, source: PySource, node: cst.BaseComp) -> Value | None:
        """`[row for row in rows if ...]` holds the same elements as `rows`."""
        item = node.value if isinstance(node, cst.DictComp) else node.elt  # type: ignore[attr-defined]
        value = self.value(source, item)
        if value is None or value.kind == "other":
            return value
        same = value.kind == "json" and value.keys[-1:] == (ELEMENT,)
        return replace(value, keys=value.keys[:-1]) if same and not isinstance(node, cst.DictComp) else None

    def _display(self, source: PySource, node: cst.BaseExpression) -> Value | None:
        items = display_items(node)
        values = [self.value(source, item.value) for item in items]
        if len(items) == 1 and isinstance(items[0], cst.StarredElement):
            return values[0]
        if any(isinstance(item, cst.StarredElement | cst.StarredDictElement) for item in items):
            return OTHER if all(value == OTHER for value in values) else None
        if any(value is not None and value.kind != "other" for value in values):
            return Value("display", origin=Node(source, node))
        return None if None in values else OTHER

    def _element(self, source: PySource, items: Value | None) -> Value | None:
        """One element of a JSON array, or of a display with known values."""
        if items is None:
            return None
        if items.kind == "json":
            return replace(items, keys=(*items.keys, ELEMENT))
        if items.kind != "display" or items.origin is None:
            return None
        origin = items.origin
        value = self._merge([self.value(origin.source, item.value) for item in display_items(origin.node)])
        return replace(value, certain=False) if value is not None else None

    def _name(self, source: PySource, node: cst.Name) -> Value | None:
        bindings = source.bindings(node, node.value)
        if not bindings:
            return None
        if any(isinstance(item, BuiltinAssignment) for item in bindings):
            return Value("path", path=f"builtins.{node.value}")
        usable = [item for item in bindings if not self._is_none(source, item)]
        return self._merge([self._binding(source, item, node.value) for item in usable or bindings])

    def _is_none(self, source: PySource, binding: object) -> bool:
        if not isinstance(binding, Assignment):
            return False
        value = _assigned_value(source, binding.node)
        return isinstance(value, cst.Name) and value.value == "None"

    def _binding(self, source: PySource, binding: object, name: str) -> Value | None:
        if not isinstance(binding, Assignment):
            return None
        if isinstance(binding, ImportAssignment):
            return self._import(source, binding.node, name)
        node = binding.node
        if isinstance(node, cst.ClassDef):
            return Value("class", origin=Node(source, node))
        if isinstance(node, cst.FunctionDef):
            return Value("function", origin=Node(source, node))
        if isinstance(node, cst.Param):
            return self._parameter(source, node)
        parent = source.parent(node)
        if isinstance(parent, cst.Param):
            return self._parameter(source, parent)
        value = _assigned_value(source, node)
        if value is not None:
            return _hop(self.value(source, value))
        if isinstance(parent, cst.AsName):
            item = source.parent(parent)
            if isinstance(item, cst.WithItem):
                return _hop(self._entered(source, item.item))
        if isinstance(parent, cst.For | cst.CompFor) and parent.target is node:
            return _hop(self._element(source, self.value(source, parent.iter)))
        pair = source.parent(parent) if isinstance(parent, cst.Element) else None
        loop = source.parent(pair) if isinstance(pair, cst.Tuple) else None
        if isinstance(loop, cst.For | cst.CompFor) and isinstance(pair, cst.Tuple) and loop.target is pair:
            place = next(i for i, item in enumerate(pair.elements) if item is parent)
            return self._paired(source, loop.iter, place)
        return None

    def _paired(self, source: PySource, items: cst.BaseExpression, place: int) -> Value | None:
        """`for i, row in enumerate(rows)` and `for a, b in zip(rows, others)`."""
        if not isinstance(items, cst.Call) or any(arg.star for arg in items.args):
            return None
        path = getattr(self.value(source, items.func), "path", "")
        given = [arg.value for arg in items.args if arg.keyword is None]
        if path == "builtins.enumerate":
            place -= 1
            if place < 0:
                return OTHER
        elif path != "builtins.zip":
            return None
        return _hop(self._element(source, self.value(source, given[place]))) if place < len(given) else None

    def _entered(self, source: PySource, node: cst.BaseExpression) -> Value | None:
        """`with X() as x`: clients and responses return themselves; anything else is unknown."""
        value = self.value(source, node)
        if value is None or value.kind in ("response", "instance"):
            return value
        name = value.path.rsplit(".", 1)[-1]
        return value if value.kind == "path" and name.endswith("()") and name[0].isupper() else None

    def _import(self, source: PySource, node: cst.CSTNode, name: str) -> Value | None:
        if isinstance(node, cst.ImportFrom) and not isinstance(node.names, cst.ImportStar):
            module = import_module(node, source.path)
            for alias in node.names:
                bound = alias.evaluated_alias or alias.evaluated_name
                if bound == name:
                    return self._module_member(source, module, alias.evaluated_name)
        if isinstance(node, cst.Import):
            for alias in node.names:
                full = alias.evaluated_name
                if alias.evaluated_alias == name:
                    return self._module(source, full)
                if alias.evaluated_alias is None and full.split(".")[0] == name:
                    return self._module(source, name)
        return None

    def _module(self, source: PySource, name: str) -> Value:
        local = self.project.module(name, source.path)
        if local is None:
            return Value("path", path=name)
        return Value("module", path=name, origin=Node(local, local.module))

    def _module_member(self, source: PySource, module: str, name: str) -> Value | None:
        local = self.project.module(module, source.path)
        if local is None:
            inner = self.project.module(f"{module}.{name}", source.path)
            return (
                self._module(source, f"{module}.{name}") if inner else Value("path", path=f"{module}.{name}")
            )
        if _is_defined(local, name):
            return self._global(local, name)
        return (
            self._module(source, f"{module}.{name}")
            if self._is_module(source, f"{module}.{name}")
            else (self._starred(local, name))
        )

    def _is_module(self, source: PySource, name: str) -> bool:
        return self.project.module(name, source.path) is not None

    def _starred(self, source: PySource, name: str) -> Value | None:
        """`from sdk import *` may give the name. That is never certain."""
        with self._enter("star", source, name) as is_new:
            for node in source.nodes() if is_new else ():
                if isinstance(node, cst.ImportFrom) and isinstance(node.names, cst.ImportStar):
                    value = self._module_member(source, import_module(node, source.path), name)
                    if value is not None:
                        return replace(value, certain=False)
        return None

    def _global(self, source: PySource, name: str) -> Value | None:
        bindings = [item for item in source.global_bindings(name) if isinstance(item, Assignment)]
        usable = [item for item in bindings if not self._is_none(source, item)]
        with self._enter("global", source, name) as is_new:
            if is_new:
                return self._merge([self._binding(source, item, name) for item in usable or bindings])
        return None

    def _parameter(self, source: PySource, param: cst.Param) -> Value | None:
        function = next((item for item in source.ancestors(param) if isinstance(item, FUNCTION_SCOPES)), None)
        if isinstance(function, cst.FunctionDef):
            owner = source.parent(source.parent(function) or function)
            first = [*function.params.posonly_params, *function.params.params][:1]
            if isinstance(owner, cst.ClassDef) and first == [param]:
                names = {dotted(item.decorator) for item in function.decorators}
                if "staticmethod" not in names:
                    kind: Kind = "class" if "classmethod" in names else "instance"
                    return Value(kind, origin=Node(source, owner))
        if isinstance(function, cst.Lambda):
            return self._lambda_parameter(source, function)
        if param.annotation is None:
            return None
        return self._annotated(source, param.annotation.annotation)

    def _lambda_parameter(self, source: PySource, function: cst.Lambda) -> Value | None:
        """`sorted(rows, key=lambda row: ...)` calls the lambda with each element."""
        arg = source.parent(function)
        call = source.parent(arg) if isinstance(arg, cst.Arg) else None
        if not isinstance(call, cst.Call) or len(function.params.params) != 1:
            return None
        given = [item.value for item in call.args if item.keyword is None and not item.star]
        path = getattr(self.value(source, call.func), "path", "")
        if path in ("builtins.sorted", "builtins.min", "builtins.max") and len(given) == 1:
            return _hop(self._element(source, self.value(source, given[0])))
        if path in ("builtins.filter", "builtins.map") and len(given) == 2:
            return _hop(self._element(source, self.value(source, given[1])))
        if isinstance(call.func, cst.Attribute) and call.func.attr.value == "sort":
            return _hop(self._element(source, self.value(source, call.func.value)))
        return None

    def _annotated(self, source: PySource, node: cst.BaseExpression) -> Value | None:
        """An instance of the annotated class. Only a class, `X | None` and `Optional[X]` are read."""
        if isinstance(node, cst.BinaryOperation) and isinstance(node.operator, cst.BitOr):
            sides = [side for side in (node.left, node.right) if dotted(side) != "None"]
            return self._annotated(source, sides[0]) if len(sides) == 1 else None
        if isinstance(node, cst.Subscript):
            element = node.slice[0].slice
            if (dotted(node.value) or "").split(".")[-1] == "Optional" and isinstance(element, cst.Index):
                return self._annotated(source, element.value)
            return None
        if isinstance(node, cst.SimpleString):
            name = string_value(node) or ""
            bindings = source.global_bindings(name) if name.isidentifier() else []
            return _instance(self._merge([self._binding(source, item, name) for item in bindings]))
        return _instance(self.value(source, node)) if dotted(node) else None

    def _attribute(self, source: PySource, node: cst.Attribute) -> Value | None:
        base = self.value(source, node.value)
        if base is None:
            return None
        name = node.attr.value
        if base.kind == "path":
            return replace(base, path=f"{base.path}.{name}")
        if base.kind == "response":
            return replace(base, kind="raw") if name in httplibs.RAW_BODY_ATTRIBUTES else OTHER
        if base.origin is not None and base.kind == "module":
            origin = base.origin
            if _is_defined(origin.source, name):
                return self._global(origin.source, name)
            if self._is_module(source, f"{base.path}.{name}"):
                return self._module(source, f"{base.path}.{name}")
            return self._starred(origin.source, name)
        if base.origin is not None and base.kind in ("class", "instance"):
            return self._member(base, name)
        return OTHER

    def _call(self, source: PySource, node: cst.Call) -> Value | None:
        func = node.func
        if isinstance(func, cst.Attribute):
            owner = self.value(source, func.value)
            if owner is not None and owner.kind == "response" and func.attr.value == "json":
                return replace(owner, kind="json")
            if owner is not None and owner.kind == "response" and func.attr.value == "prepare":
                return owner  # a request that is built first and sent later
            if owner is not None and owner.kind in ("response", "raw"):
                known = func.attr.value in ("read", "decode", "aread", "text")
                return replace(owner, kind="raw") if known else OTHER
            if owner is not None and owner.kind == "json":
                if func.attr.value in ("get", "pop", "setdefault") and node.args:
                    return _child(owner, node.args[0].value)
                return owner if func.attr.value == "copy" else None
        target = self.value(source, func)
        if target is None:
            return None
        if target.path == "builtins.super" and not node.args:
            return self._super(source, node)
        if target.kind == "path":
            return self._path_call(source, node, target)
        if target.kind == "class" and target.origin is not None:
            return replace(target, kind="instance")
        if target.kind == "function" and target.origin is not None:
            return self._returned(target.origin, target)
        return None

    def _super(self, source: PySource, node: cst.Call) -> Value | None:
        owner = source.enclosing_class(node)
        if owner is None:
            return None
        bases = [base for base in self._bases(Node(source, owner)) if base != OTHER]
        value = _instance(bases[0]) if bases else None
        return replace(value, certain=value.certain and len(bases) == 1) if value is not None else None

    def _path_call(self, source: PySource, node: cst.Call, target: Value) -> Value | None:
        path = target.path
        if path in ("json.load", "json.loads") and node.args:
            body = self.value(source, node.args[0].value)
            if body is not None and body.kind in ("raw", "response"):
                return replace(body, kind="json")
            return OTHER if body is not None else None
        if path in _SAME_ELEMENTS and node.args:
            # `filter(test, rows)` has the rows in second place.
            place = 1 if path == "builtins.filter" and len(node.args) > 1 else 0
            value = self.value(source, node.args[place].value)
            more = path == "builtins.dict" and len(node.args) > 1
            return value if value is not None and value.kind != "path" and not more else None
        if path in ("copy.copy", "copy.deepcopy") and node.args:
            return self.value(source, node.args[0].value)
        if path in ("builtins.min", "builtins.max", "builtins.next") and node.args:
            return self._element(source, self.value(source, node.args[0].value))
        if path in httplibs.SENDS and node.args:
            request = self.value(source, node.args[0].value)
            return request if request is not None and request.kind == "response" else None
        if path == "typing.cast" and len(node.args) == 2:
            return self.value(source, node.args[1].value)
        origin = Node(source, node)
        if httplibs.request_kind(path) is not None:
            return Value("response", path=path, origin=origin, certain=target.exact)
        return replace(target, path=f"{path}()", origin=origin)

    def imported(self, source: PySource, node: cst.CSTNode, name: str) -> Value | None:
        """The value that an import binds to `name` at this import statement."""
        for item in source.scope(node)[name]:
            if isinstance(item, ImportAssignment) and any(p is item.node for p in source.ancestors(node)):
                return self._import(source, item.node, name)
        return None

    def child(self, owner: Value, key: cst.BaseExpression) -> Value:
        return _child(owner, key)

    def returned(self, function: Node) -> list[Node] | None:
        """The expressions a local function returns, or None if they cannot be seen."""
        if not isinstance(function.node, cst.FunctionDef):
            return None
        found = _returns(function.node)
        return [Node(function.source, item) for item in found] if found else None

    def _returned(self, function: Node, target: Value) -> Value | None:
        """What a local function returns, at most `_MAX_CALLS` functions deep."""
        node = function.node
        if self._calls >= _MAX_CALLS or not isinstance(node, cst.FunctionDef):
            self._cuts += 1
            return None
        returned = _returns(node)
        if returned is None:
            return None
        self._calls += 1
        try:
            results = [self.value(function.source, item) for item in returned]
        finally:
            self._calls -= 1
        value = _hop(self._merge(results)) if results else OTHER
        if value is None:
            return None
        return replace(value, certain=value.certain and target.certain)

    def _subscript(self, source: PySource, node: cst.Subscript) -> Value | None:
        base = self.value(source, node.value)
        if base is None:
            return None
        if base.kind == "display":
            return self._element(source, base)
        if base.kind != "json":
            return None if base.kind == "path" else OTHER
        if len(node.slice) == 1 and isinstance(node.slice[0].slice, cst.Index):
            return _child(base, node.slice[0].slice.value)
        return base if len(node.slice) == 1 else None

    # --- Classes ---

    def _member(self, owner: Value, name: str) -> Value | None:
        assert owner.origin is not None
        origin = owner.origin
        found: list[Value | None] = []
        for item in self._members(origin, name):
            if item is None:
                found.append(None)
            elif isinstance(item.node, cst.FunctionDef):
                value = Value("function", origin=item)
                names = {dotted(entry.decorator) for entry in item.node.decorators}
                if names & {"property", "cached_property", "functools.cached_property"}:
                    found.append(self._returned(item, value))
                else:
                    found.append(value)
            else:
                found.append(_hop(self.value(item.source, item.node)))
        if found:
            return self._merge(found)
        for base in self._bases(origin):
            if base is None:
                return None
            if base.kind == "path":
                suffix = "()" if owner.kind == "instance" else ""
                return Value("path", path=f"{base.path}{suffix}.{name}", hops=base.hops)
            if base.kind == "class" and base.origin is not None and base.origin != origin:
                with self._enter("member", base.origin.node, name) as is_new:
                    return self._member(replace(base, kind=owner.kind), name) if is_new else None
        return None

    def _bases(self, owner: Node) -> list[Value | None]:
        assert isinstance(owner.node, cst.ClassDef)
        return [self.value(owner.source, base.value) for base in owner.node.bases]

    def _members(self, owner: Node, name: str) -> list[Node | None]:
        """What the attribute can be: functions, and values assigned to it. None for one that is not seen."""
        found = _class_members(owner, name)
        if not any(item is None or isinstance(item.node, cst.FunctionDef) for item in found):
            found += self._written_elsewhere(owner, name) if found else []
        plain = [item for item in found if item is None or dotted(item.node) != "None"]
        return plain or found

    def given_by(self, source: PySource, node: cst.Attribute) -> Literal["module", "class"] | None:
        """Does code of the repository give this attribute its name, as in `compat.Old`?"""
        owner = self.value(source, node.value)
        if owner is None or owner.origin is None:
            return None
        if owner.kind == "module":
            return "module" if _is_defined(owner.origin.source, node.attr.value) else None
        if owner.kind in ("class", "instance") and isinstance(owner.origin.node, cst.ClassDef):
            return "class" if self._members(owner.origin, node.attr.value) else None
        return None

    def _written_elsewhere(self, owner: Node, name: str) -> list[Node | None]:
        """Values given to the attribute from outside the class, or by a class below it.

        A receiver that is not known may be an instance of this class. Fakes in tests do not count.
        """
        if self._writes is None:
            self._writes = {}
            for source in self.project.sources.values():
                if not is_test_file(source.path):
                    for node in source.nodes():
                        if isinstance(node, cst.Attribute) and is_written(source, node):
                            self._writes.setdefault(node.attr.value, []).append((source, node))
        found: list[Node | None] = []
        for source, node in self._writes.get(name, ()):
            if source is owner.source and owner.node in source.ancestors(node):
                continue
            value = _assigned_value(source, node)
            receiver = self.value(source, node.value)
            if receiver is None or (receiver.kind in ("class", "instance") and receiver.origin == owner):
                if not isinstance(source.parent(source.parent(node) or node), cst.Del):
                    found.append(None if value is None else Node(source, value))
        for below in self._classes_below(owner):
            own = _class_members(below, name)
            found += [item for item in own if item is None or not isinstance(item.node, cst.FunctionDef)]
        return found

    def _classes_below(self, owner: Node) -> list[Node]:
        if self._subclasses is None:
            self._subclasses = {}
            for source in self.project.sources.values():
                if is_test_file(source.path):
                    continue
                for node in source.nodes():
                    for base in self._bases(Node(source, node)) if isinstance(node, cst.ClassDef) else ():
                        if base is not None and base.kind == "class" and base.origin is not None:
                            self._subclasses.setdefault(base.origin, []).append(Node(source, node))
        found: list[Node] = []
        waiting = list(self._subclasses.get(owner, ()))
        while waiting:
            item = waiting.pop()
            if item not in found and item != owner:
                found.append(item)
                waiting += self._subclasses.get(item, ())
        return found

    # --- Definitions, for folding constants ---

    def _name_definitions(self, source: PySource, node: cst.Name) -> list[Node] | None:
        bindings = source.bindings(node, node.value)
        return self._expressions(source, bindings, node.value)

    def _global_definitions(self, source: PySource, name: str) -> list[Node] | None:
        with self._enter("definitions", source, name) as is_new:
            return self._expressions(source, source.global_bindings(name), name) if is_new else None

    def _expressions(self, source: PySource, bindings: Sequence[Any], name: str) -> list[Node] | None:
        found: list[Node] = []
        for item in bindings:
            if isinstance(item, ImportAssignment):
                node = item.node
                if not isinstance(node, cst.ImportFrom) or isinstance(node.names, cst.ImportStar):
                    return None
                local = self.project.module(import_module(node, source.path), source.path)
                original = next(
                    (
                        alias.evaluated_name
                        for alias in node.names
                        if (alias.evaluated_alias or alias.evaluated_name) == name
                    ),
                    None,
                )
                if local is None or original is None or local is source:
                    return None
                inner = self._global_definitions(local, original)
                if inner is None:
                    return None
                found += inner
                continue
            value = _assigned_value(source, item.node) if isinstance(item, Assignment) else None
            if value is None:
                return None
            found.append(Node(source, value))
        return found or None

    def _member_definitions(self, owner: Node, name: str) -> list[Node] | None:
        members = self._members(owner, name)
        if not members:
            for base in self._bases(owner):
                if base is not None and base.kind == "class" and base.origin not in (None, owner):
                    assert base.origin is not None
                    with self._enter("definitions", base.origin.node, name) as is_new:
                        return self._member_definitions(base.origin, name) if is_new else None
        known = [item for item in members if item is not None and not isinstance(item.node, cst.FunctionDef)]
        return known if known and len(known) == len(members) else None


def _agree(value: Value, other: Value) -> bool:
    """Two clients made by different calls have the same type; two responses are not the same data."""
    if value.kind == other.kind == "path":
        return value.path == other.path
    return value == other


def _hop(value: Value | None) -> Value | None:
    return None if value is None else replace(value, hops=value.hops + 1)


def _instance(value: Value | None) -> Value | None:
    if value is None:
        return None
    if value.kind == "class":
        return replace(value, kind="instance")
    return replace(value, path=f"{value.path}()") if value.kind == "path" else None


def _child(owner: Value, key: cst.BaseExpression) -> Value:
    text = string_value(key)
    if text is None:
        number = key.expression if isinstance(key, cst.UnaryOperation) else key
        text = ELEMENT if isinstance(number, cst.Integer) else COMPUTED
    return replace(owner, keys=(*owner.keys, text))


def _assigned_value(source: PySource, node: cst.CSTNode) -> cst.BaseExpression | None:
    """The right side when `node` is a plain target of an assignment."""
    parent = source.parent(node)
    if isinstance(parent, cst.AssignTarget):
        statement = source.parent(parent)
        return statement.value if isinstance(statement, cst.Assign) else None
    if isinstance(parent, cst.AnnAssign | cst.NamedExpr) and parent.target is node:
        return parent.value
    return None


def display_items(node: cst.CSTNode) -> Sequence[Any]:
    return node.elements if isinstance(node, cst.Dict | cst.List | cst.Set | cst.Tuple) else ()


def _is_defined(source: PySource, name: str) -> bool:
    return bool(source.global_scope[name]) or source.is_captured(source.module, name)


def is_test_file(path: str) -> bool:
    *folders, name = path.split("/")
    return bool({"test", "tests"} & set(folders)) or name.startswith("test_") or name == "conftest.py"


def _class_members(owner: Node, name: str) -> list[Node | None]:
    """Functions named `name`, and values assigned to it in the class body or through `self`."""
    assert isinstance(owner.node, cst.ClassDef)
    source = owner.source
    found: list[Node | None] = []

    def visit(node: cst.CSTNode, receiver: str | None) -> None:
        if isinstance(node, cst.FunctionDef):
            if receiver is None:
                if node.name.value == name:
                    found.append(Node(source, node))
                first = [*node.params.posonly_params, *node.params.params][:1]
                receiver = first[0].name.value if first else ""
            visit(node.body, receiver)
            return
        if isinstance(node, cst.ClassDef):
            return
        wanted = name if receiver is None else f"{receiver}.{name}"
        if isinstance(node, cst.Name | cst.Attribute) and dotted(node) == wanted and is_written(source, node):
            value = _assigned_value(source, node)
            # `c: Client` without a value says nothing yet.
            if value is not None or not isinstance(source.parent(node), cst.AnnAssign):
                found.append(None if value is None else Node(source, value))
        elif isinstance(node, cst.Call) and dotted(node.func) == "setattr" and len(node.args) == 3:
            if dotted(node.args[0].value) == receiver and string_value(node.args[1].value) == name:
                found.append(None)
        for child in node.children:
            visit(child, receiver)

    visit(owner.node.body, None)
    return found


def _returns(function: cst.FunctionDef) -> list[cst.BaseExpression] | None:
    """The returned expressions, or None for a generator."""
    found: list[cst.BaseExpression] = []
    unclear = False

    def visit(node: cst.CSTNode) -> None:
        nonlocal unclear
        if isinstance(node, cst.Yield):
            unclear = True
        if isinstance(node, cst.Return) and node.value is not None and dotted(node.value) != "None":
            found.append(node.value)

    walk(function.body, visit)
    return None if unclear else found


def walk(node: cst.CSTNode, visit: Callable[[cst.CSTNode], None]) -> None:
    """Visit a function body without entering nested functions and classes."""
    visit(node)
    for child in node.children:
        if not isinstance(child, cst.FunctionDef | cst.ClassDef | cst.Lambda):
            walk(child, visit)
