"""Requests that belong to a changed HTTP operation, sent directly or through a wrapper."""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass

import libcst as cst

from sma.contracts import ChangeSpec

from . import httplibs, urls
from .keys import Confidence, fits, request_keys, response_keys, weaker
from .operations import OperationMatcher
from .pyfound import Found
from .pyhttp import HttpCall, HttpReader, bind_arguments
from .pyindex import CallGraph, Index
from .pyreads import LOG_METHODS, ResponseReads
from .pysource import PySource, string_value
from .values import Tracker, Value

_METHODS = tuple(name.upper() for name in httplibs.METHODS)
_NOT_A_BODY = ("headers", "timeout", "params", "auth", "cookies", "url", "method", "path")
# These get a URL as text and send nothing.
_NO_REQUEST = (
    "builtins.",
    "json.",
    "logging.",
    "os.",
    "pytest.",
    "re.",
    "requests_mock.",
    "respx.",
    "responses.",
    "unittest.",
    "urllib.",
    "yarl.",
)


@dataclass(frozen=True)
class _Wrapped:
    """A call that is not followed and gets an address."""

    source: PySource
    call: cst.Call
    methods: set[str]
    texts: list[str]


class Operations:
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
        self._wrapped: list[_Wrapped] | None = None
        self._graph = CallGraph(tracker, indexes)
        self._reads = ResponseReads(tracker, reader, indexes, self._graph, found.add_http)
        self._sources = list(tracker.project.sources.values())

    def run(self, change: ChangeSpec) -> None:
        matched: list[tuple[HttpCall, Confidence]] = []
        for call in self._calls:
            sure = self.matcher.match(change, call.method, call.url.text, call.url.certain)
            if sure is not None:
                matched.append((call, sure))
            else:
                self._unresolved(change, call)
        keys = response_keys(change)
        if change.location.direction == "response" and keys:
            self._reads.run(change, keys, {id(call.node): sure for call, sure in matched})
        else:
            for call, sure in matched:
                self._request_site(change, call, sure)
        self._wrappers(change)

    def _request_site(self, change: ChangeSpec, call: HttpCall, sure: Confidence) -> None:
        reason = "Method and URL resolve to one operation" if sure == "exact" else "The URL is not certain"
        place, _, name = (change.location.pointer or "").partition(":")
        if place == "cookie":
            self.found.add_http(change, call.source, call.node, "possible", "Cookies are not followed", call)
            return
        sent = self._sent(change, call, place, name)
        if sent is not None:
            present, complete = sent
            if not _is_affected(change, present, complete):
                return
            if not present and not complete:
                sure = weaker(sure, "probable")
                reason = "The operation matches, but not every request field is literal"
        self.found.add_http(change, call.source, call.node, sure, reason, call)

    def _sent(self, change: ChangeSpec, call: HttpCall, place: str, name: str) -> tuple[bool, bool] | None:
        """Whether the call sends the changed field, and whether all it sends there can be seen.
        None when the change is about the whole request."""
        if place == "query":
            query, complete = self._query(call)
            return name in query or f"{name}[]" in query, complete
        if place == "header":
            headers, complete = self.reader.header_names(call)
            return name.lower() in headers, complete
        wanted = request_keys(change)
        if wanted is None:
            return None
        body = self.reader.body_keys(call)
        query, query_complete = self._query(call)
        present = any(fits(key, wanted) for key in body.keys) or (len(wanted) == 1 and wanted[0] in query)
        return present, body.complete and query_complete

    def _query(self, call: HttpCall) -> tuple[list[str], bool]:
        names, complete = urls.query_keys(call.url.text)
        params = self.reader.query_names(call)
        return [*names, *(params or ())], complete and params is not None

    # --- Requests whose URL is not known where they are sent ---

    def _unresolved(self, change: ChangeSpec, call: HttpCall) -> None:
        """Look at the callers of the function that sends it. What stays unknown is `possible`."""
        where = change.location
        if where.path is None or call.method not in (None, where.method):
            return
        text = call.url.text
        if not text.startswith(urls.UNKNOWN) and not self.matcher.may_match(change, call.method, text):
            return
        place, _, name = (change.location.pointer or "").partition(":")
        sent = self._sent(change, call, place, name)
        if sent is not None and not _is_affected(change, *sent):
            return
        if self._follow_callers(change, call):
            return
        names_the_field = sent is not None and sent[0] and change.location.pointer is not None
        if self.matcher.may_match(change, call.method, text) or (
            self.matcher.host_mentioned
            and text == urls.UNKNOWN
            and (names_the_field or (call.url_node is None and call.is_open))
        ):
            reason = "The URL cannot be read, and the request can go to this operation"
            self.found.add_http(change, call.source, call.node, "possible", reason, call)

    def _follow_callers(self, change: ChangeSpec, call: HttpCall) -> bool:
        """Report the callers that give this operation's path. True if every caller could be read."""
        function = call.source.enclosing_function(call.node)
        callers = self._graph.callers(function) if function is not None else []
        if not callers or call.url_node is None or not isinstance(function, cst.FunctionDef):
            return False
        every = True
        for caller in callers:
            assert isinstance(caller.node, cst.Call)
            arguments = bind_arguments(caller.source, caller.node, function)
            if arguments is None:
                every = False
                continue
            text = self.reader.fold_for_caller(call.source, call.url_node, arguments).text
            if self.matcher.match(change, call.method, text, False):
                if not self._lacks_field(change, caller.source, caller.node):
                    reason = "The path is given to a function that sends the request"
                    self.found.add_http(change, caller.source, caller.node, "probable", reason, None)
            elif text.startswith(urls.UNKNOWN) or self.matcher.may_match(change, call.method, text):
                every = False
        return every

    # --- Wrappers and clients that are not followed ---

    def _wrappers(self, change: ChangeSpec) -> None:
        """A path or URL given to `self._send("POST", "/payments")` or to an untyped `session.post(url)`."""
        if self._wrapped is None:
            self._wrapped = [item for source in self._sources for item in self._wrapped_calls(source)]
        for item in self._wrapped:
            if item.methods and change.location.method not in item.methods:
                continue
            sure = self._wrapper_match(change, item)
            if sure is not None and not self._lacks_field(change, item.source, item.call):
                reason = "The path is passed to a function that is not followed"
                self.found.add_http(change, item.source, item.call, sure, reason, None)

    def _wrapped_calls(self, source: PySource) -> Iterator[_Wrapped]:
        for call in self._indexes[source.path].calls:
            target = self.tracker.value(source, call.func)
            if isinstance(source.parent(call), cst.Decorator) or not _may_send(call, target):
                continue
            methods = _methods_of(call)
            texts = [
                text
                for arg in call.args
                if not arg.star and (text := self._address(source, arg.value, target, bool(methods)))
            ]
            # A URL helper that was followed is no wrapper.
            if texts and not self.matcher.reaches(self.reader.fold(source, call).text):
                yield _Wrapped(source, call, methods, texts)

    def _address(
        self, source: PySource, node: cst.BaseExpression, target: Value | None, has_method: bool
    ) -> str | None:
        """The URL or path that an argument gives, or None."""
        text = self.reader.fold(source, node).text
        if self.matcher.reaches(text):
            return text
        if not isinstance(node, cst.BaseString) or (target is not None and target.kind == "path"):
            return None
        # "payments" alone is only a path next to a method.
        path = text if text.startswith("/") or not has_method or "://" in text else f"/{text}"
        return path if path.startswith("/") else None

    def _wrapper_match(self, change: ChangeSpec, item: _Wrapped) -> Confidence | None:
        for text in item.texts:
            if self.matcher.match(change, change.location.method, text, True):
                return "probable" if item.methods and self.matcher.reaches(text) else "possible"
            if self.matcher.may_match(change, change.location.method, text):
                return "possible"
        return None

    def _lacks_field(self, change: ChangeSpec, source: PySource, call: cst.Call) -> bool:
        """The call has one literal body, and the change does not concern it."""
        wanted = request_keys(change) if ":" not in (change.location.pointer or "") else None
        if wanted is None:
            return False
        bodies: list[cst.Dict] = []
        for arg in call.args:
            if arg.keyword is not None and arg.keyword.value in _NOT_A_BODY:
                continue
            if isinstance(arg.value, cst.Dict) and arg.value.elements and not arg.star:
                bodies.append(arg.value)
            elif arg.star or not (
                isinstance(arg.value, cst.BaseString | cst.BaseNumber)
                or self.matcher.reaches(self.reader.fold(source, arg.value).text)
            ):
                return False  # any other argument could be the body
        if len(bodies) != 1:
            return False
        body = self.reader.display_keys(source, bodies[0])
        return not _is_affected(change, any(fits(key, wanted) for key in body.keys), body.complete)


def _is_affected(change: ChangeSpec, present: bool, complete: bool) -> bool:
    if change.kind == "request.field_required":
        return not present
    return present or not complete


def _may_send(call: cst.Call, target: Value | None) -> bool:
    if isinstance(call.func, cst.Attribute) and call.func.attr.value in LOG_METHODS:
        return False
    if target is None or target.kind == "function":
        return True
    followed = httplibs.request_kind(target.path) is not None or target.path in httplibs.SENDS
    return target.kind == "path" and not followed and not target.path.startswith(_NO_REQUEST)


def _methods_of(call: cst.Call) -> set[str]:
    """HTTP methods in the arguments, or in the name of the called method."""
    given = {(string_value(arg.value) or "").upper() for arg in call.args} & set(_METHODS)
    name = call.func.attr.value.upper() if isinstance(call.func, cst.Attribute) else ""
    return given or ({name} & set(_METHODS))
