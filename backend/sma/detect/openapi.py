"""Our own OpenAPI 3.0 and 3.1 diff, seen from the caller's side. Pure Python; runs in the child process.

Pointers: "/a/*/b" is a place in a JSON body, where "*" is any array element or map value. "query:limit" is a
parameter. "#/servers" is a place in the document itself.

Not compared: descriptions, examples, `x-` extensions. Webhooks, callbacks, links, response headers, error
bodies and rare schema keywords are compared only for equality, and a difference is reported as `unknown`.
"""

import re
from collections.abc import Mapping, Sequence
from typing import Any

from sma.detect.findings import Finding, Findings
from sma.detect.load import Document
from sma.detect.schema_diff import Place, SchemaDiff
from sma.detect.schema_view import Placed, describe, resolve, view
from sma.errors import InvalidSpec

METHODS = ("get", "post", "put", "patch", "delete", "head", "options")
Operation = dict[str, Any]
OpKey = tuple[str, str]  # method, path without parameter names


def diff_documents(old: Document, new: Document) -> Findings:
    for clash in (*old.clashes, *new.clashes):  # only one of the two was kept, so a change could be missed
        raise InvalidSpec(f"two keys in one object both read as {ascii(clash[:80])}")
    return _OpenApiDiff(old, new).run()


def server_urls(document: Document) -> list[str]:
    servers = document.root.get("servers")
    listed = servers if isinstance(servers, list) else []
    urls = [server.get("url") for server in listed if isinstance(server, dict)]
    return [url.rstrip("/") for url in urls if isinstance(url, str) and _plain_https(url)]


def has_pointer(document: Document, method: str, path: str, direction: str, pointer: str) -> bool:
    """Is there a field at this place in any success or request body?"""
    found = _operations(document).get((method.lower(), _plain_path(path)))
    if found is None:
        return False
    operation = found[1]
    if ":" in pointer and not pointer.startswith("/"):
        return pointer in _parameters(document, operation)
    bodies = (
        list(_request_media(document, operation)[0].values())
        if direction == "request"
        else [
            schema
            for status, response in _responses(document, operation).items()
            if status.startswith("2")
            for schema in _media(document, response).values()
        ]
    )
    parts = [part.replace("~1", "/").replace("~0", "~") for part in pointer.split("/")[1:]]
    return any(_has_parts(document, body, parts) for body in bodies)


def _has_parts(document: Document, placed: Placed, parts: Sequence[str]) -> bool:
    if not parts:
        return True
    shape = view(document, placed)
    name, rest = parts[0], parts[1:]
    nexts = list(shape.variants)
    if name in shape.props:
        return _has_parts(document, shape.props[name], rest)
    if name == "*":
        inner = [shape.items, shape.extra]
        if any(isinstance(item, Placed) and _has_parts(document, item, rest) for item in inner):
            return True
    return any(_has_parts(document, variant, parts) for variant in nexts)


class _OpenApiDiff:
    def __init__(self, old: Document, new: Document) -> None:
        self._old, self._new = old, new
        self._found = Findings()
        self._schemas = SchemaDiff(old, new, self._found)

    def run(self) -> Findings:
        self._servers()
        self._security_schemes()
        global_changed = self._global_security()
        old_ops, new_ops = _operations(self._old), _operations(self._new)
        for key, (path, operation) in old_ops.items():
            if key in new_ops:
                self._operation(key[0].upper(), path, operation, new_ops[key][1], global_changed)
        self._gone_operations(old_ops, new_ops)
        for _ in new_ops.keys() - old_ops.keys():
            self._found.ignore("added operations")
        self._trace_operations()
        if not self._schemas.same(self._old.root.get("webhooks"), self._new.root.get("webhooks")):
            self._document_change("unknown", "unknown", "#/webhooks", "webhooks changed", None)
        return self._found

    # --- Whole document ---

    def _document_change(
        self, kind: str, effect: str, pointer: str, before: str | None, after: str | None
    ) -> None:
        self._found.add(
            Finding(kind, effect, pointer=pointer, before=before, after=after, old_at=pointer, new_at=pointer)
        )

    def _servers(self) -> None:
        old, new = server_urls(self._old), server_urls(self._new)
        gone = [url for url in old if url not in new]
        if gone and new:
            self._document_change(
                "server.changed", "conditional", "#/servers", ", ".join(gone), ", ".join(new)
            )

    def _security_schemes(self) -> None:
        old, new = _schemes(self._old), _schemes(self._new)
        for name in sorted(old):
            if old[name] != new.get(name):
                pointer = f"#/components/securitySchemes/{name}"
                after = None if name not in new else f"{name}: {_scheme_text(new[name])}"
                self._document_change(
                    "auth.changed", "breaking", pointer, f"{name}: {_scheme_text(old[name])}", after
                )

    def _global_security(self) -> bool:
        lost = _lost_security(self._old.root.get("security"), self._new.root.get("security"))
        if lost:
            after = _security_text(self._new.root.get("security"))
            self._document_change("auth.changed", "breaking", "#/security", lost, after)
        return bool(lost)

    def _trace_operations(self) -> None:
        old_paths, new_paths = _path_items(self._old), _path_items(self._new)
        for path, item in old_paths.items():
            other = new_paths.get(path)
            if (
                other is not None
                and "trace" in item
                and not self._schemas.same(item["trace"], other.get("trace"))
            ):
                self._document_change(
                    "unknown", "unknown", _at("trace", path), "TRACE operation changed", None
                )

    # --- Operations ---

    def _gone_operations(
        self, old: Mapping[OpKey, tuple[str, Operation]], new: Mapping[OpKey, tuple[str, Operation]]
    ) -> None:
        by_id = {op["operationId"]: key for key, (_, op) in new.items() if key not in old and _has_id(op)}
        for key, (path, operation) in old.items():
            if key in new:
                continue
            method = key[0].upper()
            target = by_id.get(operation.get("operationId"))
            moved = f"{target[0].upper()} {new[target][0]}" if target else None
            self._found.add(
                Finding(
                    "operation.moved" if moved else "operation.removed",
                    "breaking",
                    method,
                    path,
                    before=f"{method} {path}",
                    after=moved,
                    old_at=_at(method, path),
                    renamed_to=moved,
                )
            )

    def _operation(
        self, method: str, path: str, old: Operation, new: Operation, global_changed: bool
    ) -> None:
        if self._schemas.same(old, new):
            return
        at = _at(method, path)
        if new.get("deprecated") is True and old.get("deprecated") is not True:
            self._found.add(
                Finding("lifecycle.deprecated", "deprecation", method, path, before=f"{method} {path}",
                        after=f"{method} {path} (deprecated)", old_at=at, new_at=at)
            )  # fmt: skip
        if not (global_changed and "security" not in old and "security" not in new):
            before = old.get("security", self._old.root.get("security"))
            after = new.get("security", self._new.root.get("security"))
            if lost := _lost_security(before, after):
                self._found.add(
                    Finding("auth.changed", "breaking", method, path, before=lost,
                            after=_security_text(after), old_at=at, new_at=at)
                )  # fmt: skip
        self._parameters(method, path, old, new)
        self._request_body(Place(method, path, "request"), old, new)
        self._response_bodies(Place(method, path, "response"), old, new, at)
        for key, what in (("callbacks", "callbacks"), ("servers", "servers of this operation")):
            if not self._schemas.same(old.get(key), new.get(key)):
                self._operation_unknown(Place(method, path, "request"), f"#/{key}", f"{what} changed", at)

    def _operation_unknown(self, place: Place, pointer: str, text: str, at: str) -> None:
        self._found.add(
            Finding("unknown", "unknown", place.method, place.path, pointer, place.direction, before=text,
                    old_at=at, new_at=at)
        )  # fmt: skip

    def _parameters(self, method: str, path: str, old: Operation, new: Operation) -> None:
        at = _at(method, path)
        before, after = _parameters(self._old, old, at), _parameters(self._new, new, at)
        for name, placed in after.items():
            if name not in before:
                if placed.node.get("required") is True and not name.startswith("path:"):
                    self._parameter("request.field_required", "breaking", method, path, name, None, placed)
                else:
                    self._found.ignore("added parameters")
        for name, placed in before.items():
            if name.startswith("path:"):
                continue  # matched by position in the path; the name is not visible to callers
            other = after.get(name)
            if other is None:
                self._parameter("request.field_removed", "conditional", method, path, name, placed, None)
                continue
            if other.node.get("required") is True and placed.node.get("required") is not True:
                self._parameter("request.field_required", "breaking", method, path, name, placed, other)
            if other.node.get("deprecated") is True and placed.node.get("deprecated") is not True:
                self._parameter("lifecycle.deprecated", "deprecation", method, path, name, placed, other)
            place = Place(method, path, "request", name)
            self._schemas.compare(_parameter_schema(placed), _parameter_schema(other), place)
            styles = [
                (item.node.get("style"), item.node.get("explode"), item.node.get("content"))
                for item in (placed, other)
            ]
            if styles[0] != styles[1]:
                self._operation_unknown(place, name, f"{name}: encoding changed", other.at)

    def _parameter(
        self, kind: str, effect: str, method: str, path: str, name: str, old: Placed | None,
        new: Placed | None,
    ) -> None:  # fmt: skip
        self._found.add(
            Finding(
                kind, effect, method, path, name, "request",
                before=f"{name}: {describe(view(self._old, _parameter_schema(old)))}" if old else None,
                after=f"{name}: {describe(view(self._new, _parameter_schema(new)))}" if new else None,
                old_at=old.at if old else None, new_at=new.at if new else None,
                works_on="both" if old else "new_only",
            )
        )  # fmt: skip

    def _request_body(self, place: Place, old: Operation, new: Operation) -> None:
        at = _at(place.method, place.path)
        before, was_required = _request_media(self._old, old, at)
        after, is_required = _request_media(self._new, new, at)
        if is_required and not was_required:
            text = "a request body is required"
            self._body(place, "request.field_required", "breaking", None, text)
        if before and not after:
            self._body(place, "request.field_removed", "conditional", "request body", None)
            return
        gone = sorted(before.keys() - after.keys())
        if gone:
            self._body(place, "request.type_changed", "breaking", ", ".join(gone), ", ".join(sorted(after)))
        for media in sorted(before.keys() & after.keys()):
            self._schemas.compare(before[media], after[media], place)

    def _response_bodies(self, place: Place, old: Operation, new: Operation, at: str) -> None:
        before, after = _responses(self._old, old, at), _responses(self._new, new, at)
        added = [code for code in after if code.startswith("2") and code not in before]
        errors = []
        for code, response in before.items():
            other = after.get(code)
            if not code.startswith("2"):
                if other is None or not self._schemas.same(response.node, other.node):
                    errors.append(code)
                continue
            if other is None:
                now = ", ".join(code for code in after if code.startswith("2")) or None
                self._body(place, "response.status_or_media_changed", "breaking", code, now)
                # A changed status usually keeps the body, so its fields are still compared.
                other = after[added[0]] if added else None
            if other is not None:
                self._response_media(place, code, response, other)
                self._response_extras(place, response, other, at)
        if errors:
            self._operation_unknown(
                place, "#/responses", f"error responses changed: {', '.join(sorted(errors))}", at
            )

    def _response_extras(self, place: Place, old: Placed, new: Placed, at: str) -> None:
        for key in ("headers", "links"):
            if not self._schemas.same(old.node.get(key), new.node.get(key)):
                self._operation_unknown(place, f"#/responses/{key}", f"response {key} changed", at)

    def _response_media(self, place: Place, code: str, old: Placed, new: Placed) -> None:
        before, after = _media(self._old, old), _media(self._new, new)
        gone = sorted(before.keys() - after.keys())
        if gone:
            self._body(
                place, "response.status_or_media_changed", "breaking",
                f"{code}: {', '.join(gone)}", f"{code}: {', '.join(sorted(after)) or 'no body'}",
            )  # fmt: skip
        for media in sorted(before.keys() & after.keys()):
            self._schemas.compare(before[media], after[media], place)

    def _body(self, place: Place, kind: str, effect: str, before: str | None, after: str | None) -> None:
        at = _at(place.method, place.path)
        self._found.add(
            Finding(kind, effect, place.method, place.path, "", place.direction, None, before, after, at, at)
        )


# --- Reading operations ---


def _is_list(value: Any) -> bool:
    return isinstance(value, list)


def _object(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _plain_https(url: str) -> bool:
    return re.fullmatch(r"https://[^\s<>\"\\{}]+", url) is not None


def _at(method: str, path: str) -> str:
    return f"#/paths/{path.replace('~', '~0').replace('/', '~1')}/{method.lower()}"


def _plain_path(path: str) -> str:
    return re.sub(r"\{[^{}]*\}", "{}", path)


def _has_id(operation: Operation) -> bool:
    return isinstance(operation.get("operationId"), str)


def _path_items(document: Document) -> dict[str, dict[str, Any]]:
    paths = _object(document.root.get("paths"))
    return {
        path: _object(resolve(document, Placed(item, f"#/paths/{path}")).node) for path, item in paths.items()
    }


def _operations(document: Document) -> dict[OpKey, tuple[str, Operation]]:
    """Operations with the path-level parameters and servers folded in."""
    result: dict[OpKey, tuple[str, Operation]] = {}
    for path, item in _path_items(document).items():
        shared = item.get("parameters") if _is_list(item.get("parameters")) else []
        for method in METHODS:
            operation = item.get(method)
            if not isinstance(operation, dict):
                continue
            if shared or "servers" in item:
                own = operation.get("parameters")
                operation = {
                    **({"servers": item["servers"]} if "servers" in item else {}),
                    **operation,
                    "parameters": [*(shared or []), *(own if isinstance(own, list) else [])],
                }
            result.setdefault((method, _plain_path(path)), (path, operation))
    return result


def _parameters(document: Document, operation: Operation, at: str = "") -> dict[str, Placed]:
    """By `in:name`; an operation's own parameter replaces a shared one."""
    result = {}
    values = operation.get("parameters")
    for value in values if isinstance(values, list) else []:
        placed = resolve(document, Placed(value, f"{at}/parameters"))
        node = placed.node
        if isinstance(node, dict) and isinstance(node.get("name"), str) and isinstance(node.get("in"), str):
            name = node["name"].lower() if node["in"] == "header" else node["name"]
            result[f"{node['in']}:{name}"] = placed
    return result


def _parameter_schema(placed: Placed) -> Placed:
    return Placed(placed.node.get("schema", {}), f"{placed.at}/schema")


def _media(document: Document, holder: Placed) -> dict[str, Placed]:
    placed = resolve(document, holder)
    content = _object(_object(placed.node).get("content"))
    return {
        name.split(";")[0].strip().lower(): Placed(
            _object(value).get("schema", {}), f"{placed.at}/content/{name}/schema"
        )
        for name, value in content.items()
    }


def _request_media(document: Document, operation: Operation, at: str = "") -> tuple[dict[str, Placed], bool]:
    if "requestBody" not in operation:
        return {}, False
    placed = resolve(document, Placed(operation["requestBody"], f"{at}/requestBody"))
    return _media(document, placed), _object(placed.node).get("required") is True


def _responses(document: Document, operation: Operation, at: str = "") -> dict[str, Placed]:
    responses = _object(operation.get("responses"))
    return {
        code.upper(): resolve(document, Placed(node, f"{at}/responses/{code}"))
        for code, node in responses.items()
        if isinstance(node, dict)
    }


# --- Security ---


def _schemes(document: Document) -> dict[str, Any]:
    return _object(_object(document.root.get("components")).get("securitySchemes"))


def _scheme_text(scheme: Any) -> str:
    known = _object(scheme)
    return " ".join(str(known[key]) for key in ("type", "scheme", "in", "name") if key in known) or "changed"


def _alternatives(security: Any) -> dict[frozenset[str], str]:
    """Each entry is one accepted way in: the set of schemes and scopes it asks for."""
    result = {}
    for entry in security if isinstance(security, list) else []:
        needs = {
            name if scope is None else f"{name}:{scope}"
            for name, scopes in _object(entry).items()
            for scope in (None, *(scopes if isinstance(scopes, list) else []))
        }
        result[frozenset(needs)] = " + ".join(sorted(needs)) or "no credentials"
    return result or {frozenset(): "no credentials"}


def _lost_security(old: Any, new: Any) -> str | None:
    """Ways in that worked before and are not enough now."""
    before, after = _alternatives(old), _alternatives(new)
    lost = [text for needs, text in before.items() if not any(other <= needs for other in after)]
    return "; ".join(lost) or None


def _security_text(security: Any) -> str:
    return "; ".join(_alternatives(security).values())
