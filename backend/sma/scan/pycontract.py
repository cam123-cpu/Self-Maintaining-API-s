"""Compare edited Python sites with the new SDK or OpenAPI file."""

import zipfile

import libcst as cst

from sma.contracts import (
    CallSite,
    ChangeSpec,
    Release,
    RenameSymbol,
    SetVersionPin,
)

from . import urls
from .openapi import HttpFacts, Spec, Verdict
from .pyhttp import HttpReader
from .pysdk import WheelIndex, bind
from .pysource import PySource, string_value
from .values import COMPUTED, Tracker, Value


class PythonContract:
    def __init__(self, tracker: Tracker, release: Release, artifact: bytes, spec: Spec | None) -> None:
        self.tracker = tracker
        self.release = release
        self._reader = HttpReader(tracker, release.base_urls)
        self._spec = spec
        self._wheel: WheelIndex | None = None
        if release.surface == "python_sdk":
            try:
                self._wheel = WheelIndex(artifact)
            except zipfile.BadZipFile:
                self._wheel = None

    def check(self, site: CallSite, change: ChangeSpec) -> Verdict:
        source = self.tracker.project.sources.get(site.path)
        if source is None:
            return "inconclusive", "The file cannot be parsed"
        node = source.find(site.start_byte, site.end_byte, cst.BaseExpression)  # type: ignore[type-abstract]
        if node is None:
            return "inconclusive", "The code at the site was not found"
        if isinstance(change.transform, SetVersionPin):
            return _check_pin(node, change.transform)
        if self.release.surface == "openapi":
            return self._check_http(source, node, change)
        return self._check_symbol(source, node, change)

    # --- HTTP ---

    def _check_http(self, source: PySource, node: cst.CSTNode, change: ChangeSpec) -> Verdict:
        if self._spec is None:
            return "inconclusive", "The new API file could not be read"
        facts = self._facts(source, node)
        if facts is None:
            return "inconclusive", "The request at the site cannot be read"
        return self._spec.check(facts, change.location.direction)

    def _facts(self, source: PySource, node: cst.CSTNode) -> HttpFacts | None:
        value = self.tracker.value(source, node)
        if value is None or value.kind not in ("json", "response") or value.origin is None:
            return None
        call = self._reader.call(value.origin)
        split = urls.split_base(call.url.text, self.release.base_urls) if call.url.certain else None
        body = self._reader.body_keys(call)
        query, query_complete = urls.query_keys(call.url.text)
        params = self._reader.query_names(call)
        reads = (value.keys,) if value.keys and COMPUTED not in value.keys and value.exact else ()
        return HttpFacts(
            method=call.method,
            path=split.path if split is not None and split.host_known else None,
            query=(*query, *(params or ())),
            query_complete=query_complete and params is not None,
            body=body.keys,
            body_complete=body.complete,
            has_body=call.body is not None or call.is_open,
            response_reads=reads,
        )

    # --- SDK ---

    def _check_symbol(self, source: PySource, node: cst.CSTNode, change: ChangeSpec) -> Verdict:
        symbol = change.location.symbol
        assert symbol is not None
        if self._wheel is None:
            return "inconclusive", "The new package is not a readable wheel"
        old = symbol.name.rsplit(".", 1)[-1]
        new = change.transform.new_name if isinstance(change.transform, RenameSymbol) else old
        call, written = self._call_at(source, node)
        if written is None:
            return "inconclusive", "The changed name was not found at the site"
        if written != new:
            return "failed" if written == old else "inconclusive", f"The code uses {written}, not {new}"
        prefix = symbol.name.rpartition(".")[0]
        name = f"{prefix}.{new}" if prefix else new
        found = self._wheel.find(symbol.module, name)
        if not found:
            # The new name may be declared in another module; then the way customers reach it decides.
            for access in symbol.access:
                if "()" not in access:
                    path = access.replace(":", ".").rpartition(".")[0] + f".{new}"
                    found = self._wheel.find_path(path) or found
        if found is None:
            return "inconclusive", f"{name} could not be resolved in the new package"
        if not found:
            return "failed", f"{name} does not exist in the new package"
        if call is None:
            return "passed", f"{name} exists"
        if any(arg.star for arg in call.args):
            return "inconclusive", "The call uses *args or **kwargs"
        keywords = [arg.keyword.value for arg in call.args if arg.keyword]
        results = [bind(item, len(call.args) - len(keywords), keywords) for item in found]
        if any(results):
            return "passed", f"{name} exists and {len(call.args)} arguments bind to its signature"
        if None in results:
            return "inconclusive", f"{name} exists, but its signature does not decide the arguments"
        return "failed", f"The arguments do not bind to {name}"

    def _call_at(self, source: PySource, node: cst.CSTNode) -> tuple[cst.Call | None, str | None]:
        """The call that the site is about, if any, and the name that it uses."""
        if isinstance(node, cst.Call):
            func = node.func
            name = func.attr.value if isinstance(func, cst.Attribute) else getattr(func, "value", None)
            return node, name if isinstance(name, str) else None
        if not isinstance(node, cst.Name):
            return None, None
        parent = source.parent(node)
        callee: cst.CSTNode = parent if isinstance(parent, cst.Attribute) and parent.attr is node else node
        call = source.parent(callee)
        is_class = _is_class_call(self.tracker.value(source, callee))
        if isinstance(call, cst.Call) and call.func is callee and not is_class:
            return call, node.value
        return None, node.value


def _is_class_call(value: Value | None) -> bool:
    """Constructor arguments are not looked up: `__init__` may be generated or inherited."""
    return value is not None and value.path.rsplit(".", 1)[-1][:1].isupper()


def _check_pin(node: cst.CSTNode, transform: SetVersionPin) -> Verdict:
    text = string_value(node)
    if text is None:
        return "inconclusive", "The version is not a literal"
    if text != transform.to_value:
        return "failed", "The version was not moved"
    return "passed", f"The version is {transform.to_value}"
