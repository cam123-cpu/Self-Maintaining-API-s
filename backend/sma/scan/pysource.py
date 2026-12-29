"""One parsed Python file with raw byte offsets.

`sma/fix/pysource.py` is an identical copy: `fix` may not import `scan`. A test keeps them equal.
"""

import ast
import re
from collections.abc import Iterator, Sequence
from typing import cast

import libcst as cst
from libcst.metadata import (
    Assignment,
    BaseAssignment,
    ByteSpanPositionProvider,
    MetadataWrapper,
    ParentNodeProvider,
    Scope,
    ScopeProvider,
)

from sma.contracts import SkipCode, Span

# LibCST overflows the native stack on very deep code, which would end the whole process.
MAX_DEPTH = 200
BOM = b"\xef\xbb\xbf"
_CODING = re.compile(rb"^[ \t\f]*#.*?coding[:=][ \t]*([-\w.]+)")
_LOOPS = (cst.For, cst.While)
FUNCTION_SCOPES = (cst.FunctionDef, cst.Lambda)


class Unreadable(Exception):
    def __init__(self, code: SkipCode, detail: str) -> None:
        super().__init__(detail)
        self.code: SkipCode = code
        self.detail = detail


class PySource:
    def __init__(self, path: str, data: bytes) -> None:
        self.path = path
        self.data = data
        self._shift = len(BOM) if data.startswith(BOM) else 0
        body = data[self._shift :]
        self.module = _parse(data, body)
        wrapper = MetadataWrapper(self.module, unsafe_skip_copy=True)
        try:
            self._spans = wrapper.resolve(ByteSpanPositionProvider)
            self._parents = wrapper.resolve(ParentNodeProvider)
            self._scopes = wrapper.resolve(ScopeProvider)
        except RecursionError:
            raise Unreadable("parse_error", "The code is nested too deeply") from None
        self.global_scope = cast(Scope, self._scopes[self.module])
        captures = [(node, _captured_name(node)) for node in self._spans]
        self._captures = {(id(self.scope(node)), name) for node, name in captures if name is not None}

    def span(self, node: cst.CSTNode) -> tuple[int, int]:
        span = self._spans[node]
        start = span.start + self._shift
        return start, start + span.length

    def text(self, node: cst.CSTNode) -> str:
        start, end = self.span(node)
        return self.data[start:end].decode()

    def line(self, offset: int) -> int:
        return self.data.count(b"\n", 0, offset) + 1

    def parent(self, node: cst.CSTNode) -> cst.CSTNode | None:
        return self._parents.get(node)

    def ancestors(self, node: cst.CSTNode) -> Iterator[cst.CSTNode]:
        current = self.parent(node)
        while current is not None:
            yield current
            current = self.parent(current)

    def scope(self, node: cst.CSTNode) -> Scope:
        for item in (node, *self.ancestors(node)):
            scope = self._scopes.get(item)
            if scope is not None:
                return scope
        return self.global_scope

    def scopes(self) -> set[Scope]:
        return {scope for scope in self._scopes.values() if scope is not None}

    def nodes(self) -> Iterator[cst.CSTNode]:
        """Every node with a position, in no particular order."""
        return iter(self._spans)

    def find(self, start: int, end: int, *types: type[cst.CSTNode]) -> cst.CSTNode | None:
        """The outermost node of one of `types` with exactly this span."""
        found = [node for node in self._spans if isinstance(node, types) and self.span(node) == (start, end)]
        for node in found:
            if not any(other in found for other in self.ancestors(node)):
                return node
        return None

    def enclosing_function(self, node: cst.CSTNode) -> cst.FunctionDef | None:
        return next((item for item in self.ancestors(node) if isinstance(item, cst.FunctionDef)), None)

    def enclosing_class(self, node: cst.CSTNode) -> cst.ClassDef | None:
        return next((item for item in self.ancestors(node) if isinstance(item, cst.ClassDef)), None)

    def window(self, node: cst.CSTNode) -> Span:
        """The innermost function, or else the outermost statement that is not a class."""
        chosen: cst.CSTNode | None = self.enclosing_function(node)
        if chosen is None:
            statements: list[cst.CSTNode] = [
                item
                for item in (node, *self.ancestors(node))
                if isinstance(item, cst.SimpleStatementLine | cst.BaseCompoundStatement)
            ]
            plain = [item for item in statements if not isinstance(item, cst.ClassDef)]
            chosen = (plain or statements or [node])[-1]
        start, end = self.span(chosen)
        own_start, own_end = self.span(node)
        return Span(start_byte=min(start, own_start), end_byte=max(end, own_end))

    def is_captured(self, node: cst.CSTNode, name: str) -> bool:
        """A `match` pattern binds `name` where `node` can see it. LibCST does not record that."""
        scope = self.scope(node)
        while (id(scope), name) not in self._captures:
            if scope is self.global_scope or any(item.scope is scope for item in scope[name]):
                return False
            scope = scope.parent
        return True

    def global_bindings(self, name: str) -> list[BaseAssignment]:
        return [] if (id(self.global_scope), name) in self._captures else list(self.global_scope[name])

    def bindings(self, name: cst.CSTNode, value: str) -> Sequence[BaseAssignment]:
        """Assignments that can reach this use of a name, in source order.

        One dominating assignment hides the others: it is unconditional, comes before the use in the same
        function, and nothing assigns the name between the two or later in a loop around the use.
        """
        if self.is_captured(name, value):
            return []
        found = list(self.scope(name)[value])
        plain = [item for item in found if isinstance(item, Assignment) and item.node in self._spans]
        plain.sort(key=lambda item: self.span(item.node))
        if len(plain) != len(found) or len(plain) < 2:
            return plain if len(plain) == len(found) else found
        use = self.span(name)[0]
        scope = self.scope(name)
        own_loops = [item for item in self.ancestors(name) if isinstance(item, _LOOPS)]
        for index in reversed(range(len(plain))):
            item = plain[index]
            if item.scope is not scope or not self._dominates(item.node, name):
                continue
            stop = self.span(self._statement(item.node))
            loops = [loop for loop in own_loops if not self._inside(item.node, loop)]
            clash = any(
                other is not item
                and (
                    stop[0] < self.span(other.node)[0] < use
                    and not self._inside(name, self._statement(other.node))
                    or any(self._inside(other.node, loop) for loop in loops)
                )
                for other in plain
            )
            return plain if clash else [item]
        return plain

    def _statement(self, node: cst.CSTNode) -> cst.CSTNode:
        for item in (node, *self.ancestors(node)):
            if isinstance(item, cst.SimpleStatementLine | cst.BaseCompoundStatement):
                return item
        return node

    def _inside(self, node: cst.CSTNode, outer: cst.CSTNode) -> bool:
        return any(item is outer for item in self.ancestors(node))

    def _dominates(self, binding: cst.CSTNode, use: cst.CSTNode) -> bool:
        statement = self._statement(binding)
        chain = [use, *self.ancestors(use)]
        if isinstance(statement, cst.With | cst.For):
            return statement in chain and statement.body in chain
        if statement in chain or not isinstance(statement, cst.SimpleStatementLine):
            return False
        if self._may_not_run(binding, statement):
            return False
        block = self.parent(statement)
        return block in chain and self.span(statement)[1] <= self.span(use)[0]

    def _may_not_run(self, node: cst.CSTNode, statement: cst.CSTNode) -> bool:
        """`c := x` in `flag and (c := x)` or in a comprehension."""
        inner = node
        for outer in self.ancestors(node):
            if outer is statement:
                return False
            if isinstance(outer, cst.BaseComp | cst.Lambda | cst.ComparisonTarget):
                return True
            if isinstance(outer, cst.BooleanOperation) and outer.right is inner:
                return True
            if isinstance(outer, cst.IfExp) and outer.test is not inner:
                return True
            inner = outer
        return False


def _captured_name(node: cst.CSTNode) -> str | None:
    if isinstance(node, cst.MatchAs | cst.MatchStar):
        return node.name.value if node.name is not None else None
    return node.rest.value if isinstance(node, cst.MatchMapping) and node.rest is not None else None


def is_reference(source: PySource, node: cst.Name) -> bool:
    """A name that is read, not an attribute, a keyword, or a name that is defined here."""
    parent = source.parent(node)
    if isinstance(parent, cst.Attribute | cst.Arg):
        return parent.value is node
    if isinstance(parent, cst.AssignTarget | cst.AnnAssign | cst.NamedExpr | cst.For | cst.CompFor):
        return parent.target is not node
    if isinstance(parent, cst.MatchKeywordElement):
        return parent.key is not node
    if isinstance(parent, cst.MatchMapping):
        return parent.rest is not node
    # Functions, classes, parameters, `as` names, `global` names and `match` captures.
    return getattr(parent, "name", None) is not node


def is_written(source: PySource, node: cst.CSTNode) -> bool:
    """The node is the target of a write or a delete, also inside a tuple."""
    current = node
    parent = source.parent(node)
    while isinstance(parent, cst.Tuple | cst.List | cst.BaseElement):
        current, parent = parent, source.parent(parent)
    if isinstance(parent, cst.AssignTarget | cst.AugAssign | cst.AnnAssign | cst.For | cst.CompFor):
        return parent.target is current
    return isinstance(parent, cst.Del) or (isinstance(parent, cst.AsName) and parent.name is current)


def _parse(data: bytes, body: bytes) -> cst.Module:
    for line in body.split(b"\n", 2)[:2]:
        coding = _CODING.match(line)
        if coding and coding[1].lower().replace(b"_", b"-") not in (
            b"utf-8",
            b"utf8",
            b"utf-8-sig",
            b"ascii",
        ):
            raise Unreadable("not_utf8", "The file declares an encoding other than UTF-8")
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError as error:
        raise Unreadable("not_utf8", f"Invalid UTF-8 at byte {error.start}") from None
    if _depth(body) > MAX_DEPTH:
        raise Unreadable("parse_error", "The code is nested too deeply")
    try:
        module = cst.parse_module(text)
        same = module.code == text
    except cst.ParserSyntaxError as error:
        raise Unreadable("parse_error", f"Syntax error at line {error.raw_line}") from None
    except (RecursionError, ValueError):
        raise Unreadable("parse_error", "The file could not be parsed") from None
    if not same:
        raise Unreadable("parse_error", "The parser cannot reproduce the file exactly")
    return module


def _depth(body: bytes) -> int:
    """Levels of nesting in LibCST. CPython's own parser stops cleanly at its limit."""
    try:
        waiting: list[tuple[ast.AST, int]] = [(ast.parse(body), 1)]
    except SyntaxError as error:
        raise Unreadable("parse_error", f"Syntax error at line {error.lineno}") from None
    except (RecursionError, MemoryError, ValueError):
        raise Unreadable("parse_error", "The file could not be parsed") from None
    deepest = 0
    while waiting and deepest <= MAX_DEPTH:
        node, depth = waiting.pop()
        depth += _hidden_levels(node)
        deepest = max(deepest, depth)
        waiting += [(child, depth + 1) for child in ast.iter_child_nodes(node)]
    return deepest


def _hidden_levels(node: ast.AST) -> int:
    """`a and b and c`, `import a.b.c` and `for ... for ...` are flat in `ast` and nested in LibCST."""
    if isinstance(node, ast.BoolOp):
        return len(node.values)
    if isinstance(node, ast.alias):
        return node.name.count(".")
    if isinstance(node, ast.ImportFrom):
        return (node.module or "").count(".")
    return len(getattr(node, "generators", ()))


def string_value(node: cst.CSTNode | None) -> str | None:
    """The value of a plain string literal, never of an f-string or bytes."""
    if isinstance(node, cst.SimpleString):
        value = node.evaluated_value
        return value if isinstance(value, str) else None
    if isinstance(node, cst.ConcatenatedString):
        left, right = string_value(node.left), string_value(node.right)
        return left + right if left is not None and right is not None else None
    return None


def dotted(node: cst.CSTNode | None) -> str | None:
    if isinstance(node, cst.Name):
        return node.value
    if isinstance(node, cst.Attribute):
        base = dotted(node.value)
        return f"{base}.{node.attr.value}" if base else None
    return None


def import_module(node: cst.ImportFrom, path: str) -> str:
    """Absolute dotted module of `from <module> import ...` in the file at `path`."""
    name = dotted(node.module) or ""
    level = len(node.relative)
    if level == 0:
        return name
    folders = path.split("/")[:-1]
    base = folders[: len(folders) - level + 1]
    return ".".join([*base, *([name] if name else [])])
