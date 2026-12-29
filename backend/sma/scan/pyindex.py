"""The nodes of a Python file that can be a site, and who calls which local function."""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field

import libcst as cst

from sma.contracts import Span

from .pysource import PySource, dotted
from .values import Node, Tracker

_IMPORTS = (cst.Import, cst.ImportFrom)


@dataclass(frozen=True)
class Index:
    """In source order. Names and attributes inside import statements are left out."""

    names: list[cst.Name] = field(default_factory=list)
    attributes: list[cst.Attribute] = field(default_factory=list)
    calls: list[cst.Call] = field(default_factory=list)
    subscripts: list[cst.Subscript] = field(default_factory=list)
    comparisons: list[cst.Comparison] = field(default_factory=list)
    strings: list[cst.SimpleString] = field(default_factory=list)
    dicts: list[cst.Dict] = field(default_factory=list)
    tuples: list[cst.Tuple] = field(default_factory=list)
    aliases: list[tuple[cst.ImportFrom, cst.ImportAlias]] = field(default_factory=list)
    methods: list[cst.FunctionDef] = field(default_factory=list)


def build_index(source: PySource) -> Index:
    index = Index()
    lists: list[tuple[type[cst.CSTNode], list]] = [  # type: ignore[type-arg]
        (cst.Name, index.names),
        (cst.Attribute, index.attributes),
        (cst.Call, index.calls),
        (cst.Subscript, index.subscripts),
        (cst.Comparison, index.comparisons),
        (cst.SimpleString, index.strings),
        (cst.Dict, index.dicts),
        (cst.Tuple, index.tuples),
        (cst.FunctionDef, index.methods),
    ]
    for node in sorted(source.nodes(), key=source.span):
        for kind, items in lists:
            if isinstance(node, kind):
                items.append(node)
        if isinstance(node, cst.ImportFrom) and not isinstance(node.names, cst.ImportStar):
            index.aliases.extend((node, alias) for alias in node.names)
    inside = {id(node) for node in (*index.names, *index.attributes) if _in_import(source, node)}
    index.names[:] = [node for node in index.names if id(node) not in inside]
    index.attributes[:] = [node for node in index.attributes if id(node) not in inside]
    return index


def _in_import(source: PySource, node: cst.CSTNode) -> bool:
    return any(isinstance(item, _IMPORTS) for item in source.ancestors(node))


def imports_of(source: PySource, packages: set[str]) -> tuple[Span, ...]:
    spans = []
    for node in sorted(source.nodes(), key=source.span):
        if isinstance(node, cst.ImportFrom):
            roots = {(dotted(node.module) or "").split(".")[0]} if not node.relative else set()
        elif isinstance(node, cst.Import):
            roots = {alias.evaluated_name.split(".")[0] for alias in node.names}
        else:
            continue
        if roots & packages:
            start, end = source.span(node)
            spans.append(Span(start_byte=start, end_byte=end))
    return tuple(spans)


class CallGraph:
    def __init__(self, tracker: Tracker, indexes: Mapping[str, Index]) -> None:
        self._tracker = tracker
        self._indexes = indexes
        self._found: dict[int, list[Node]] | None = None

    def callers(self, function: cst.CSTNode) -> list[Node]:
        """The calls that run this local function, as far as they can be followed."""
        if self._found is None:
            self._found = {}
            for source, call in self._all_calls():
                target = self._tracker.value(source, call.func)
                if target is not None and target.kind == "function" and target.origin is not None:
                    self._found.setdefault(id(target.origin.node), []).append(Node(source, call))
        return self._found.get(id(function), [])

    def _all_calls(self) -> Iterator[tuple[PySource, cst.Call]]:
        for source in self._tracker.project.sources.values():
            for call in self._indexes[source.path].calls:
                yield source, call
