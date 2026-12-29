"""Raw HTTP calls in Python: method, URL, headers and body, folded as far as the code shows them."""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from os.path import commonprefix
from typing import NamedTuple
from urllib.parse import urljoin

import libcst as cst
from libcst.metadata import Assignment

from . import httplibs
from .pysource import PySource, dotted, string_value
from .urls import UNKNOWN
from .values import Node, Tracker, Value

_MAX_FOLD = 12
_PERCENT = re.compile(r"%(?:\((\w+)\))?[-+ #0-9.]*[sdrif]")
_FIELD = re.compile(r"\{(\w*)(?:![rsa])?(?::(?:[^{}]|\{[^{}]*\})*+)?\}")
# A URL is never longer. Constants that are made of each other would grow without end.
_MAX_TEXT = 8000
_MAX_STEPS = 5000
_KEEPS_TEXT = {"str", "builtins.str"}


class Folded(NamedTuple):
    text: str
    certain: bool = True  # false when a default value or one of several constants was used


@dataclass(frozen=True)
class HttpCall:
    source: PySource
    node: cst.Call
    method: str | None
    url: Folded
    url_node: cst.BaseExpression | None
    headers: tuple[Node, ...]
    params: Node | None
    body: Node | None
    body_kind: str  # "json", "data" or "" when there is none
    is_open: bool = False  # `*args` or `**kwargs` can add any argument that is not written


class BodyKeys(NamedTuple):
    keys: tuple[tuple[str, ...], ...]
    complete: bool


class HttpReader:
    def __init__(self, tracker: Tracker, base_urls: Iterable[str]) -> None:
        self.tracker = tracker
        self._bases = tuple(url.rstrip("/") for url in base_urls)
        self._calls: dict[int, HttpCall] = {}
        self._arguments: list[dict[str, Node]] = []
        self._folded: dict[int, Folded] = {}
        self._cuts = 0  # results that depend on how deep the folding was, and are not kept
        self._steps = 0
        self._dicts: dict[int, list[Node] | None] = {}

    def call(self, origin: Node) -> HttpCall:
        """Describe the call behind a `response` or `json` value."""
        key = id(origin.node)
        if key not in self._calls:
            self._calls[key] = self._describe(origin.source, origin.node)
        return self._calls[key]

    def _describe(self, source: PySource, node: cst.CSTNode) -> HttpCall:
        assert isinstance(node, cst.Call)
        target = self.tracker.value(source, node.func)
        kind = httplibs.request_kind(target.path) if target else None
        assert target is not None and kind is not None
        if kind.is_urllib:
            return self._describe_urllib(source, node)
        positional = _before_star(node)
        named = {arg.keyword.value: arg.value for arg in node.args if arg.keyword}
        method: str | None = kind.method
        if method is None:
            given = named.get("method") or (positional[0] if positional else None)
            folded = self.fold(source, given) if given is not None else None
            method = _method(folded)
        url_node = named.get("url") or (
            positional[kind.url_index] if len(positional) > kind.url_index else None
        )
        url = self.fold(source, url_node) if url_node is not None else Folded(UNKNOWN, False)
        headers = [Node(source, named["headers"])] if "headers" in named else []
        base = self._client_arguments(target)
        if "base_url" in base and not re.match(r"https?://", url.text):
            prefix = self.fold(base["base_url"].source, base["base_url"].node)
            joined = f"{prefix.text.rstrip('/')}/{url.text.lstrip('/')}"
            url = Folded(joined, prefix.certain and url.certain)
        if "headers" in base:
            headers.append(base["headers"])
        body_name = next((name for name in ("json", "data", "content") if name in named), "")
        is_post = kind.method in ("POST", "PUT", "PATCH") and target.path.startswith("requests")
        body_node = named.get(body_name) or (positional[1] if is_post and len(positional) > 1 else None)
        return HttpCall(
            source=source,
            node=node,
            method=method,
            url=url,
            url_node=url_node,
            headers=tuple(headers),
            params=Node(source, named["params"]) if "params" in named else None,
            body=Node(source, body_node) if body_node is not None else None,
            body_kind=("json" if body_name == "json" else "data") if body_node is not None else "",
            is_open=any(arg.star for arg in node.args),
        )

    def _client_arguments(self, target: Value) -> dict[str, Node]:
        """Keyword arguments of the constructor of the client that sends the request."""
        if target.origin is None or not isinstance(target.origin.node, cst.Call):
            return {}
        made, call = target.origin, target.origin.node
        given = {arg.keyword.value: Node(made.source, arg.value) for arg in call.args if arg.keyword}
        if target.path.startswith("aiohttp.") and _before_star(call):
            given["base_url"] = Node(made.source, _before_star(call)[0])
        return given

    def _describe_urllib(self, source: PySource, node: cst.Call) -> HttpCall:
        """`urlopen(url, data)` or `urlopen(Request(url, data, headers, method=...))`."""
        request = node
        first = _argument(node, 0, "url")
        made = self.tracker.value(source, first) if first is not None else None
        if made is not None and made.path == "urllib.request.Request()" and made.origin is not None:
            source_of_request, request_node = made.origin.source, made.origin.node
            assert isinstance(request_node, cst.Call)
            request = request_node
        else:
            source_of_request = source
        url_node = _argument(request, 0, "url")
        data = _argument(request, 1, "data")
        if data is None and request is not node:
            data = _argument(node, 1, "data")
        headers = _argument(request, 2, "headers") if request is not node else None
        given = _argument(request, 5, "method") if request is not node else None
        if given is not None:
            method = _method(self.fold(source_of_request, given))
        else:
            method = "POST" if data is not None and dotted(data) != "None" else "GET"
        url = self.fold(source_of_request, url_node) if url_node is not None else Folded(UNKNOWN, False)
        return HttpCall(
            source=source,
            node=node,
            method=method,
            url=url,
            url_node=url_node,
            headers=(Node(source_of_request, headers),) if headers is not None else (),
            params=None,
            body=Node(source_of_request, data) if data is not None else None,
            body_kind="data" if data is not None else "",
            is_open=any(arg.star for arg in (*node.args, *request.args)),
        )

    # --- Folding strings ---

    def fold(self, source: PySource, node: cst.CSTNode, depth: int = 0) -> Folded:
        """The text of an expression. Every part that is not known is one `UNKNOWN`."""
        if depth == 0:
            self._steps = 0
        kept = self._folded.get(id(node)) if not self._arguments else None
        if kept is not None:
            return kept
        self._steps += 1
        if depth > _MAX_FOLD or self._steps > _MAX_STEPS:
            self._cuts += 1
            return Folded(UNKNOWN, self._steps <= _MAX_STEPS)
        cuts = self._cuts
        result = self._fold(source, node, depth)
        if len(result.text) > _MAX_TEXT:
            result = Folded(UNKNOWN, False)
        if not self._arguments and cuts == self._cuts:
            self._folded[id(node)] = result
        return result

    def _fold(self, source: PySource, node: cst.CSTNode, depth: int) -> Folded:
        text = string_value(node)
        if text is not None:
            return Folded(text)
        if isinstance(node, cst.FormattedString | cst.ConcatenatedString):
            parts = node.parts if isinstance(node, cst.FormattedString) else (node.left, node.right)
            return _join([self._part(source, part, depth) for part in parts])
        if isinstance(node, cst.Name | cst.Attribute):
            return self._constant(source, node, depth)
        if isinstance(node, cst.BinaryOperation):
            if isinstance(node.operator, cst.Add):
                return _join([self.fold(source, side, depth + 1) for side in (node.left, node.right)])
            if isinstance(node.operator, cst.Modulo):
                left = self.fold(source, node.left, depth + 1)
                return Folded(_PERCENT.sub(UNKNOWN, left.text), left.certain)
        if isinstance(node, cst.BooleanOperation):
            right = self.fold(source, node.right, depth + 1)
            return Folded(right.text, False)
        if isinstance(node, cst.Call):
            return self._fold_call(source, node, depth)
        return Folded(UNKNOWN)

    def _part(self, source: PySource, part: cst.CSTNode, depth: int) -> Folded:
        if isinstance(part, cst.FormattedStringText):
            return Folded(part.value.replace("{{", "{").replace("}}", "}"))
        if isinstance(part, cst.FormattedStringExpression):
            return self.fold(source, part.expression, depth + 1)
        return self.fold(source, part, depth + 1)

    def _constant(self, source: PySource, node: cst.CSTNode, depth: int) -> Folded:
        found = self.tracker.definitions(source, node)
        if not found and isinstance(node, cst.Name):
            extended = self._extended(source, node, depth)
            if extended is not None:
                return extended
        if not found:
            return self._bound_parameter(source, node, depth)
        values = {self.fold(item.source, item.node, depth + 1) for item in found}
        if len(values) == 1:
            return values.pop()
        # Of several values, those that lead to the API are the ones to report.
        ours = sorted({value.text for value in values if value.text.startswith(self._bases)})
        same = commonprefix(ours) if self._bases else ""
        return Folded(same if len(ours) == 1 else same + UNKNOWN, False)

    def _extended(self, source: PySource, node: cst.Name, depth: int) -> Folded | None:
        """`url = BASE` and later `url += "/payments"`. Not certain: the second line may not run."""
        plain = [item for item in source.scope(node)[node.value] if isinstance(item, Assignment)]
        parents = [source.parent(item.node) for item in plain]
        added = [item for item in parents if isinstance(item, cst.AugAssign)]
        first = [item for item in parents if not isinstance(item, cst.AugAssign)]
        if not added or len(first) != 1 or not all(isinstance(i.operator, cst.AddAssign) for i in added):
            return None
        start = source.parent(first[0]) if isinstance(first[0], cst.AssignTarget) else None
        if any(source.span(item)[0] > source.span(node)[0] for item in added):
            return None
        pieces = [start.value] if isinstance(start, cst.Assign) else []
        pieces += [item.value for item in sorted(added, key=source.span)]
        text = "".join(self.fold(source, item, depth + 1).text for item in pieces)
        return Folded(text if isinstance(start, cst.Assign) else UNKNOWN + text, False)

    def fold_for_caller(self, source: PySource, node: cst.CSTNode, arguments: dict[str, Node]) -> Folded:
        """The text of `node` inside a local function that is called with these arguments."""
        self._arguments.append(arguments)
        try:
            return self.fold(source, node)
        finally:
            self._arguments.pop()

    def _bound_parameter(self, source: PySource, node: cst.CSTNode, depth: int) -> Folded:
        """A parameter of the URL helper being folded has the value of the argument passed to it."""
        if self._arguments and isinstance(node, cst.Name):
            argument = self._arguments[-1].get(node.value)
            if argument is not None and any(isinstance(b.node, cst.Param) for b in _plain(source, node)):
                outer = self._arguments.pop()
                try:
                    return self.fold(argument.source, argument.node, depth + 1)
                finally:
                    self._arguments.append(outer)
        return Folded(UNKNOWN)

    def _fold_helper(self, source: PySource, node: cst.Call, target: Value, depth: int) -> Folded:
        """`self._url("/payments")`, where the helper is one local function with one return."""
        assert target.origin is not None and isinstance(target.origin.node, cst.FunctionDef)
        returned = self.tracker.returned(target.origin)
        arguments = bind_arguments(source, node, target.origin.node)
        if returned is None or len(returned) != 1 or arguments is None:
            return Folded(UNKNOWN)
        self._arguments.append(arguments)
        try:
            return self.fold(returned[0].source, returned[0].node, depth + 1)
        finally:
            self._arguments.pop()

    def _fold_call(self, source: PySource, node: cst.Call, depth: int) -> Folded:
        func = node.func
        if isinstance(func, cst.Attribute) and func.attr.value in ("rstrip", "strip", "format"):
            base = self.fold(source, func.value, depth + 1)
            if func.attr.value == "format":
                return self._fold_format(source, node, base, depth)
            chars = string_value(node.args[0].value) if node.args else None
            text = base.text.rstrip(chars) if func.attr.value == "rstrip" else base.text.strip(chars)
            return Folded(text, base.certain)
        target = self.tracker.value(source, func)
        if target is not None and target.kind == "function" and target.origin is not None:
            return self._fold_helper(source, node, target, depth)
        path = target.path if target is not None else ""
        if path in _KEEPS_TEXT and len(node.args) == 1:
            return self.fold(source, node.args[0].value, depth + 1)
        if path == "urllib.parse.urljoin" and len(node.args) == 2:
            base, rest = (self.fold(source, arg.value, depth + 1) for arg in node.args)
            if UNKNOWN not in base.text:
                return Folded(urljoin(base.text, rest.text), base.certain and rest.certain)
        if path in ("os.getenv", "os.environ.get") and len(node.args) == 2:
            return Folded(self.fold(source, node.args[1].value, depth + 1).text, False)
        return Folded(UNKNOWN)

    def _fold_format(self, source: PySource, node: cst.Call, base: Folded, depth: int) -> Folded:
        if any(arg.star for arg in node.args):
            return Folded(_FIELD.sub(UNKNOWN, base.text), base.certain)
        named = {arg.keyword.value: arg.value for arg in node.args if arg.keyword}
        positional = [arg.value for arg in node.args if arg.keyword is None]
        count = 0

        def fill(match: re.Match[str]) -> str:
            nonlocal count
            name = match[1]
            index = int(name) if name.isdigit() else count
            count += not name
            value = named.get(name) if name and not name.isdigit() else None
            if value is None and (not name or name.isdigit()) and index < len(positional):
                value = positional[index]
            return self.fold(source, value, depth + 1).text if value is not None else UNKNOWN

        return Folded(_FIELD.sub(fill, base.text), base.certain)

    # --- Dictionaries ---

    def dicts(self, source: PySource, node: cst.CSTNode, depth: int = 0) -> list[Node] | None:
        """The dict displays that an expression can be. None if one of them cannot be seen."""
        if isinstance(node, cst.Dict):
            return [Node(source, node)]
        if depth > _MAX_FOLD:
            self._cuts += 1
            return None
        if id(node) in self._dicts:
            return self._dicts[id(node)]
        cuts = self._cuts
        found = self._find_dicts(source, node, depth)
        if cuts == self._cuts:
            self._dicts[id(node)] = found
        return found

    def _find_dicts(self, source: PySource, node: cst.CSTNode, depth: int) -> list[Node] | None:
        if isinstance(node, cst.Name | cst.Attribute):
            found = self.tracker.definitions(source, node)
        elif isinstance(node, cst.Call):
            found = self._returned_nodes(source, node)
        else:
            return None
        if found is None:
            return None
        result: list[Node] = []
        for item in found:
            inner = self.dicts(item.source, item.node, depth + 1)
            if inner is None:
                return None
            result += inner
        return list(dict.fromkeys(result))

    def _returned_nodes(self, source: PySource, node: cst.Call) -> list[Node] | None:
        target = self.tracker.value(source, node.func)
        if target is None or target.kind != "function" or target.origin is None:
            return None
        return self.tracker.returned(target.origin)

    def query_names(self, call: HttpCall) -> list[str] | None:
        """Names in `params=`, or None if some of them cannot be seen."""
        if call.params is None:
            return None if call.is_open else []
        node = call.params.node
        if not isinstance(node, cst.Dict):
            return None
        names = [
            string_value(item.key) if isinstance(item, cst.DictElement) else None for item in node.elements
        ]
        known = [name for name in names if name is not None]
        return known if len(known) == len(names) else None

    def header_names(self, call: HttpCall) -> tuple[set[str], bool]:
        """Names in lower case, and whether they are all known. A session can hold headers set elsewhere."""
        target = self.tracker.value(call.source, call.node.func)
        names: set[str] = set()
        complete = target is not None and target.origin is None and (bool(call.headers) or not call.is_open)
        seen: dict[int, bool] = {}
        for headers in call.headers:
            complete = self._collect_headers(headers, names, seen) and complete
        return names, complete

    def _collect_headers(self, headers: Node, names: set[str], seen: dict[int, bool], depth: int = 0) -> bool:
        """`seen` holds the displays that were read, and the answer for each."""
        found = self.dicts(headers.source, headers.node) if depth <= _MAX_FOLD else None
        if found is None:
            return False
        complete = True
        for item in found:
            assert isinstance(item.node, cst.Dict)
            if id(item.node) in seen:
                complete = complete and seen[id(item.node)]
                continue
            seen[id(item.node)] = False  # also the answer for a display that holds itself
            for element in item.node.elements:
                if isinstance(element, cst.StarredDictElement):
                    inner = Node(item.source, element.value)
                    complete = self._collect_headers(inner, names, seen, depth + 1) and complete
                elif isinstance(element, cst.DictElement):
                    name = self.fold(item.source, element.key)
                    names.add(name.text.lower())
                    complete = complete and name.certain and UNKNOWN not in name.text
            seen[id(item.node)] = complete
        return complete

    def body_keys(self, call: HttpCall) -> BodyKeys:
        """Full paths to every literal key of the request body."""
        if call.body is None:
            return BodyKeys((), not call.is_open)
        body = json_argument(self.tracker, call.body)
        found = self.dicts(body.source, body.node)
        if found is None or len(found) != 1:
            return BodyKeys((), False)
        keys, complete = self.display_keys(found[0].source, found[0].node)
        return BodyKeys(keys, complete and not self._is_changed_later(body))

    def display_keys(self, source: PySource, node: cst.CSTNode) -> BodyKeys:
        keys: list[tuple[str, ...]] = []
        complete = self._collect(source, node, (), keys)
        return BodyKeys(tuple(keys), complete)

    def _is_changed_later(self, body: Node) -> bool:
        """A body held in a variable may get more keys after it was made."""
        if not isinstance(body.node, cst.Name):
            return not isinstance(body.node, cst.Dict)
        name = body.node.value
        for binding in body.source.bindings(body.node, name):
            for access in getattr(binding, "references", ()):
                if access.node is body.node:
                    continue
                parent = body.source.parent(access.node)
                if not isinstance(parent, cst.Subscript):
                    return True
                if isinstance(body.source.parent(parent), cst.AssignTarget | cst.AugAssign | cst.Del):
                    return True
        return False

    def _collect(
        self, source: PySource, node: cst.CSTNode, prefix: tuple[str, ...], keys: list[tuple[str, ...]]
    ) -> bool:
        if isinstance(node, cst.List):
            items = [element.value for element in node.elements if isinstance(element, cst.Element)]
            results = [self._collect(source, item, (*prefix, "*"), keys) for item in items]
            return all(results) and len(items) == len(node.elements)
        if not isinstance(node, cst.Dict):
            return True
        complete = True
        for element in node.elements:
            if not isinstance(element, cst.DictElement):
                complete = False
                continue
            name = self.fold(source, element.key)
            if UNKNOWN in name.text or not name.certain:
                complete = False
                continue
            path = (*prefix, name.text)
            if path not in keys:
                keys.append(path)
            complete = self._collect(source, element.value, path, keys) and complete
        return complete


def json_argument(tracker: Tracker, body: Node) -> Node:
    """Look inside `json.dumps(x)` and `json.dumps(x).encode()`."""
    node = body.node
    if (
        isinstance(node, cst.Call)
        and isinstance(node.func, cst.Attribute)
        and node.func.attr.value == "encode"
    ):
        node = node.func.value
    if isinstance(node, cst.Call) and node.args:
        target = tracker.value(body.source, node.func)
        if target is not None and target.path == "json.dumps":
            return Node(body.source, node.args[0].value)
    return body


def _plain(source: PySource, node: cst.Name) -> list[Assignment]:
    return [item for item in source.bindings(node, node.value) if isinstance(item, Assignment)]


def _before_star(call: cst.Call) -> list[cst.BaseExpression]:
    """Positional arguments whose place is known."""
    found: list[cst.BaseExpression] = []
    for arg in call.args:
        if arg.star == "*":
            break
        if arg.keyword is None and not arg.star:
            found.append(arg.value)
    return found


def bind_arguments(source: PySource, call: cst.Call, function: cst.FunctionDef) -> dict[str, Node] | None:
    """The argument that each parameter of a local function gets. None with `*args` or `**kwargs`."""
    if any(arg.star for arg in call.args):
        return None
    names = [param.name.value for param in (*function.params.posonly_params, *function.params.params)]
    if isinstance(call.func, cst.Attribute) and names[:1] in (["self"], ["cls"]):
        names = names[1:]
    positional = [arg.value for arg in call.args if arg.keyword is None]
    arguments = {name: Node(source, value) for name, value in zip(names, positional, strict=False)}
    return arguments | {arg.keyword.value: Node(source, arg.value) for arg in call.args if arg.keyword}


def _argument(call: cst.Call, index: int, name: str) -> cst.BaseExpression | None:
    for arg in call.args:
        if arg.keyword is not None and arg.keyword.value == name:
            return arg.value
    positional = _before_star(call)
    return positional[index] if index < len(positional) else None


def _method(folded: Folded | None) -> str | None:
    if folded is None or UNKNOWN in folded.text or not folded.certain:
        return None
    return folded.text.upper()


def _join(parts: list[Folded]) -> Folded:
    return Folded("".join(part.text for part in parts), all(part.certain for part in parts))
