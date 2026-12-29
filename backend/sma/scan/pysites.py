"""Find the affected places in Python files."""

from collections.abc import Iterator
from dataclasses import dataclass

import libcst as cst
from libcst.metadata import ImportAssignment

from sma.contracts import ChangeSpec, Release, RenameSymbol, RewriteArgs, SetVersionPin, Span

from .keys import Confidence
from .operations import OperationMatcher
from .pycalls import match_call
from .pyfound import Found
from .pyhttp import HttpCall, HttpReader
from .pyindex import Index, build_index, imports_of
from .pyoperations import Operations
from .pypins import Pins
from .pysource import PySource, dotted, is_reference, string_value
from .values import Tracker, Value

# Uses of the symbol itself, not only calls, are affected by these changes.
_TOKEN_KINDS = ("class", "type", "namespace", "attribute")
_BY_NAME = ("getattr", "hasattr", "setattr", "delattr")


class PythonScanner:
    def __init__(self, tracker: Tracker, release: Release, matcher: OperationMatcher) -> None:
        self.tracker = tracker
        self.reader = HttpReader(tracker, release.base_urls)
        self.release = release
        self.matcher = matcher
        self.found = Found()
        self._sources = list(tracker.project.sources.values())
        self._index = {source.path: build_index(source) for source in self._sources}
        self._http = [call for source in self._sources for call in self._requests(source)]

    def run(self) -> Found:
        parts = (self.tracker, self.reader, self.matcher, self._index, self._http, self.found)
        pins, operations = Pins(*parts), Operations(*parts)
        for change in self.release.changes:
            if isinstance(change.transform, SetVersionPin):
                pins.run(change, change.transform)
            elif self.release.surface == "python_sdk":
                self._symbol(change)
            elif change.location.path is not None:
                operations.run(change)
        return self.found

    # --- SDK symbols ---

    def _symbol(self, change: ChangeSpec) -> None:
        symbol = change.location.symbol
        assert symbol is not None
        accesses = {item.replace(":", ".") for item in symbol.access}
        last = symbol.name.rsplit(".", 1)[-1]
        transform = change.transform
        removed = change.kind == "sdk.symbol_removed_or_renamed" or symbol.kind in _TOKEN_KINDS
        tokens = isinstance(transform, RenameSymbol) or (transform is None and removed)
        packages = {item.split(".")[0] for item in accesses}
        for source in self._sources:
            index = self._index[source.path]
            imports = imports_of(source, packages)
            sdk = _SdkFile(source, change, accesses, last, imports, tokens)
            if tokens:
                self._symbol_tokens(sdk, index)
            else:
                self._symbol_calls(sdk, index)
            self._dynamic_uses(sdk, index)

    def _symbol_tokens(self, sdk: "_SdkFile", index: Index) -> None:
        renames = sdk.change.transform is not None
        for node in index.attributes:
            if node.attr.value == sdk.last:
                value = self.tracker.value(sdk.source, node)
                given = self.tracker.given_by(sdk.source, node)
                if given == "class" and renames:
                    continue  # the attribute keeps its name; the place that fills it is the site
                target = f"{dotted(node) or sdk.last} of this repository" if given == "module" else None
                self._sdk_site(sdk, node.attr, value, node, target)
        for name in index.names:
            if name.value == sdk.last and is_reference(sdk.source, name):
                if renames and self._is_own_variable(sdk.source, name):
                    continue
                value = self.tracker.value(sdk.source, name)
                if value is not None or _star_import(sdk):
                    self._sdk_site(sdk, name, value, name)
        for _, alias in index.aliases:
            if isinstance(alias.name, cst.Name) and alias.name.value == sdk.last:
                self._sdk_site(sdk, alias.name, self._imported(sdk.source, alias), None)
        self._module_paths(sdk)
        for method in index.methods:
            owner = sdk.source.enclosing_class(method)
            if method.name.value == sdk.last and owner is not None:
                for base in owner.bases:
                    value = self.tracker.value(sdk.source, base.value)
                    if value is not None and f"{value.path}().{sdk.last}" in sdk.accesses:
                        self._add(sdk, method.name, "probable", "A subclass overrides the changed method")

    def _is_own_variable(self, source: PySource, name: cst.Name) -> bool:
        """`Old = acme.Old`: the variable keeps its name when the SDK renames the class."""
        bindings = source.bindings(name, name.value)
        return bool(bindings) and not any(isinstance(item, ImportAssignment) for item in bindings)

    def _module_paths(self, sdk: "_SdkFile") -> None:
        """`legacy` in `import acme.legacy` and in `from acme.legacy import run`."""
        for statement in sdk.source.nodes():
            paths: list[cst.BaseExpression | None] = []
            if isinstance(statement, cst.ImportFrom) and not statement.relative:
                paths = [statement.module]
            elif isinstance(statement, cst.Import):
                paths = [item.name for item in statement.names]
            for path in paths:
                while isinstance(path, cst.Attribute):
                    name = dotted(path) or ""
                    if name in sdk.accesses and self.tracker.project.module(name, sdk.source.path) is None:
                        self._add(sdk, path.attr, "exact", "The module is imported here", name)
                    path = path.value

    def _imported(self, source: PySource, alias: cst.ImportAlias) -> Value | None:
        bound = alias.evaluated_alias or alias.evaluated_name
        name = alias.asname.name if alias.asname is not None else alias.name
        return self.tracker.imported(source, name, bound)

    def _symbol_calls(self, sdk: "_SdkFile", index: Index) -> None:
        transform = sdk.change.transform
        called: set[int] = set()
        for call in index.calls:
            value = self.tracker.value(sdk.source, call.func)
            matches = value is not None and value.path in sdk.accesses
            named = isinstance(call.func, cst.Attribute) and call.func.attr.value == sdk.last
            if not matches and not named:
                continue
            called.add(id(call.func))
            if isinstance(transform, RewriteArgs) and match_call(call, transform).status == "other":
                continue
            self._sdk_site(sdk, call, value, call.func)
        references = [node for node in index.attributes if node.attr.value == sdk.last]
        for node in references:
            value = self.tracker.value(sdk.source, node)
            if id(node) not in called and value is not None and value.path in sdk.accesses:
                self._add(sdk, node, "probable", "The changed function is passed on without a call here")

    def _sdk_site(
        self,
        sdk: "_SdkFile",
        node: cst.CSTNode,
        value: Value | None,
        expression: cst.CSTNode | None,
        target: str | None = None,
    ) -> None:
        if value is not None and not _is_unfollowed(value, sdk):
            if value.path in sdk.accesses:
                sure = value.exact
                reason = (
                    "Resolved through imports" if sure else "Import evidence, but the value is not certain"
                )
                self._add(sdk, node, "exact" if sure else "probable", reason, target or value.path)
            return
        # The receiver is unknown: compare the names in front of the last one.
        written = (dotted(expression) or "").split(".")
        if isinstance(expression, cst.Attribute) and not written[0]:
            written = _tail(expression)
        near = any(_same_tail(written, access) for access in sdk.accesses)
        if sdk.imports and near:
            self._add(sdk, node, "probable", "The file imports the package, but the receiver is unknown")
        elif (
            near
            and len(written) > 1
            and any(access.rsplit("()", 1)[-1].count(".") > 1 for access in sdk.accesses)
        ):
            self._add(sdk, node, "possible", "Only the names match; the receiver is unknown")

    def _dynamic_uses(self, sdk: "_SdkFile", index: Index) -> None:
        for call in index.calls:
            if dotted(call.func) not in _BY_NAME or len(call.args) < 2:
                continue
            name = call.args[1].value
            owner = self.tracker.value(sdk.source, call.args[0].value)
            if owner is None or f"{owner.path}.{sdk.last}" not in sdk.accesses:
                continue
            if string_value(name) == sdk.last:
                sure: Confidence = "exact" if owner.exact else "probable"
                self._add(sdk, name, sure, f"The name is in {dotted(call.func)}()")
            elif string_value(name) is None:
                self._add(sdk, call, "possible", f"The name in {dotted(call.func)}() is computed")
        plain = {access for access in sdk.accesses if "()" not in access}
        for text in index.strings:
            value = string_value(text) or ""
            if value in plain and not isinstance(sdk.source.parent(text), cst.Expr):
                self._add(sdk, text, "possible", "The full name is in a string")

    # --- Shared ---

    def _requests(self, source: PySource) -> Iterator[HttpCall]:
        for call in self._index[source.path].calls:
            value = self.tracker.value(source, call)
            if value is not None and value.kind == "response" and value.origin and value.origin.node is call:
                yield self.reader.call(value.origin)

    def _add(
        self, sdk: "_SdkFile", node: cst.CSTNode, sure: Confidence, reason: str, target: str | None = None
    ) -> None:
        symbol = sdk.change.location.symbol
        assert symbol is not None
        target = target or f"{symbol.module}:{symbol.name}"
        self.found.add(sdk.change, sdk.source, node, sure, reason, target, sdk.imports)


@dataclass(frozen=True)
class _SdkFile:
    source: PySource
    change: ChangeSpec
    accesses: set[str]
    last: str
    imports: tuple[Span, ...]
    tokens: bool


def _is_unfollowed(value: Value, sdk: _SdkFile) -> bool:
    """The result of an SDK function whose type is not known, as in `client.with_options().files`."""
    root = value.path.split(".")[0]
    if (
        value.kind != "path"
        or value.path in sdk.accesses
        or root not in {a.split(".")[0] for a in sdk.accesses}
    ):
        return False
    parts = value.path.split(".")
    for count, part in enumerate(parts[:-1]):
        before = "".join(f"{item}." for item in parts[:count])
        siblings = {a[len(before) :].split(".")[0] for a in sdk.accesses if a.startswith(before)}
        if part.endswith("()") and part[0].islower() and part not in siblings:
            # `call.play("x").stop()` is another object when the change is about `call.say().stop`.
            return not any(item.endswith("()") and item[0].islower() for item in siblings)
    return False


def _star_import(sdk: _SdkFile) -> bool:
    modules = {access.rpartition(".")[0] for access in sdk.accesses}
    return any(
        isinstance(node, cst.ImportFrom)
        and isinstance(node.names, cst.ImportStar)
        and dotted(node.module) in modules
        for node in sdk.source.nodes()
    )


def _tail(node: cst.BaseExpression) -> list[str]:
    """The names after the last call or subscript: `make().files.delete` gives files, delete."""
    names: list[str] = []
    while isinstance(node, cst.Attribute):
        names.insert(0, node.attr.value)
        node = node.value
    return names


def _same_tail(written: list[str], access: str) -> bool:
    """Compare the names after the last call of the access path, at most two of them."""
    wanted = [name for name in access.rsplit("()", 1)[-1].split(".") if name][-2:]
    count = min(len(wanted), len(written))
    return bool(count) and written[-count:] == wanted[-count:]
