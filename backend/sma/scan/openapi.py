"""Read an OpenAPI file: list its operations and compare one request with it."""

import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

import yaml

from .urls import resolve_operation

_MAX_DEPTH = 40
_SCALARS = ("string", "integer", "number", "boolean")

Verdict = tuple[Literal["passed", "failed", "inconclusive"], str]


@dataclass(frozen=True)
class HttpFacts:
    """What the code shows about one request. Same fields as `http` in docs/TSWORKER_PROTOCOL.md."""

    method: str | None
    path: str | None  # relative to a base URL; unknown parts are `urls.UNKNOWN`
    query: tuple[str, ...] = ()
    query_complete: bool = True
    body: tuple[tuple[str, ...], ...] = ()
    body_complete: bool = False
    has_body: bool = False
    response_reads: tuple[tuple[str, ...], ...] = field(default=())
    response_reads_complete: bool = False


class Spec:
    def __init__(self, document: dict[str, Any]) -> None:
        self._document = document
        paths = document.get("paths")
        self._paths: dict[str, Any] = paths if isinstance(paths, dict) else {}

    def templates(self, method: str) -> list[str]:
        return [
            path
            for path, item in self._paths.items()
            if isinstance(path, str) and method.lower() in self._deref(item)
        ]

    def check(self, facts: HttpFacts, direction: str | None) -> Verdict:
        """Only the side that the change is about is compared; None means both."""
        if facts.method is None or facts.path is None:
            return "inconclusive", "The method or the URL is not literal"
        found = resolve_operation(facts.path, self.templates(facts.method))
        if found is None:
            return "failed", f"{facts.method} {_show(facts.path)} is not one operation of the new API"
        item = self._deref(self._paths[found[0]])
        operation = self._deref(item.get(facts.method.lower()))
        name = f"{facts.method} {found[0]}"
        verdicts: list[Verdict] = []
        if direction != "response":
            verdicts += [self._query(facts, item, operation), self._body(facts, operation)]
        if direction != "request":
            verdicts.append(self._reads(facts, operation))
        for status in ("failed", "inconclusive"):
            for verdict in verdicts:
                if verdict[0] == status:
                    return verdict[0], f"{name}: {verdict[1]}"
        return "passed", f"{name}: {'; '.join(verdict[1] for verdict in verdicts)}"

    # --- Request ---

    def _query(self, facts: HttpFacts, item: dict[str, Any], operation: dict[str, Any]) -> Verdict:
        listed = [
            self._deref(entry) for owner in (item, operation) for entry in (owner.get("parameters") or [])
        ]
        known = {
            entry.get("name"): bool(entry.get("required")) for entry in listed if entry.get("in") == "query"
        }
        for key in facts.query:
            if key not in known and key.removesuffix("[]") not in known:
                return "failed", f"query parameter {key!r} does not exist"
        missing = [name for name, required in known.items() if required and name not in facts.query]
        if missing and facts.query_complete:
            return "failed", f"required query parameter {missing[0]!r} is missing"
        if missing or not facts.query_complete:
            return "inconclusive", "not every query parameter is literal"
        return "passed", "query parameters are valid"

    def _body(self, facts: HttpFacts, operation: dict[str, Any]) -> Verdict:
        body = self._deref(operation.get("requestBody"))
        schema = _json_schema(body)
        if schema is None:
            if facts.has_body:
                return "inconclusive", "the new API describes no JSON body"
            return "passed", "no body is needed"
        if not facts.has_body:
            if body.get("required"):
                return "failed", "a body is required"
            return "passed", "the body is optional"
        unclear = ""
        for key in facts.body:
            known = self._has_path(schema, key)
            if known is False:
                return "failed", f"request field {'.'.join(key)!r} does not exist"
            if known is None:
                unclear = f"request field {'.'.join(key)!r} cannot be decided"
        missing = self._missing(schema, set(facts.body), ())
        if missing and facts.body_complete:
            return "failed", f"required request field {missing!r} is missing"
        if missing or not facts.body_complete:
            return "inconclusive", "not every request field is literal"
        if unclear:
            return "inconclusive", unclear
        return "passed", f"{len(facts.body)} request fields are valid and no required field is missing"

    def _missing(
        self, schema: Any, keys: set[tuple[str, ...]], prefix: tuple[str, ...], depth: int = 0
    ) -> str:
        """The first required field that is absent from an object that the code writes out."""
        if depth > _MAX_DEPTH:
            return ""
        node = self._deref(schema)
        for part in node.get("allOf") or []:
            missing = self._missing(part, keys, prefix, depth + 1)
            if missing:
                return missing
        for name in node.get("required") or []:
            if (*prefix, name) not in keys:
                return ".".join((*prefix, str(name)))
        properties = node.get("properties") or {}
        for name in sorted(
            {key[len(prefix)] for key in keys if key[: len(prefix)] == prefix and key != prefix}
        ):
            inner = node.get("items") if name == "*" else properties.get(name)
            path = (*prefix, name)
            if inner is not None and any(key[: len(path)] == path and key != path for key in keys):
                missing = self._missing(inner, keys, path, depth + 1)
                if missing:
                    return missing
        return ""

    # --- Response ---

    def _reads(self, facts: HttpFacts, operation: dict[str, Any]) -> Verdict:
        if not facts.response_reads:
            return "inconclusive", "no response field is read here"
        responses = self._deref(operation.get("responses"))
        schemas = [
            schema
            for code, response in responses.items()
            if str(code).startswith("2") and (schema := _json_schema(self._deref(response))) is not None
        ]
        if not schemas:
            return "inconclusive", "the new API describes no JSON response"
        for key in facts.response_reads:
            results = [self._has_path(schema, key) for schema in schemas]
            if all(result is False for result in results):
                return "failed", f"response field {'.'.join(key)!r} does not exist"
            if not all(results):
                return "inconclusive", f"response field {'.'.join(key)!r} is not in every response"
        return "passed", f"response field {'.'.join(facts.response_reads[0])!r} exists"

    # --- Schemas ---

    def _has_path(self, schema: Any, path: Sequence[str], depth: int = 0) -> bool | None:
        """None when the schema does not decide it."""
        if not path:
            return True
        if depth > _MAX_DEPTH:
            return None
        node = self._deref(schema)
        results: list[bool | None] = []
        for group in ("allOf", "oneOf", "anyOf"):
            parts = [
                self._has_path(part, path, depth + 1) for part in node.get(group) or [] if not _is_null(part)
            ]
            if not parts:
                continue
            if group == "allOf":
                results.append(True if True in parts else None if None in parts else False)
            else:
                results.append(True if all(parts) else False if all(p is False for p in parts) else None)
        if node.get("type") in _SCALARS:
            results.append(False)
        elif path[0] == "*":
            items = node.get("items")
            known = "properties" in node or bool(results)
            results.append(
                self._has_path(items, path[1:], depth + 1) if items is not None else False if known else None
            )
        else:
            properties = node.get("properties") or {}
            extra = node.get("additionalProperties")
            if path[0] in properties:
                results.append(self._has_path(properties[path[0]], path[1:], depth + 1))
            elif extra or (not properties and not results):
                results.append(None)
            else:
                results.append(False)
        return True if True in results else None if None in results else False

    def _deref(self, node: Any) -> dict[str, Any]:
        """Follow local references. Anything else reads as an empty object, which decides nothing."""
        for _ in range(_MAX_DEPTH):
            if not isinstance(node, dict):
                return {}
            reference = node.get("$ref")
            if not isinstance(reference, str):
                return node
            if not reference.startswith("#/"):
                return {}
            node = _pointer(self._document, reference[2:].split("/"))
        return {}


def load_spec(data: bytes) -> Spec | None:
    """None if the artifact is not an OpenAPI document."""
    try:
        document = json.loads(data)
    except ValueError:
        try:
            document = yaml.safe_load(data)
        except (yaml.YAMLError, RecursionError, ValueError):
            return None
    except RecursionError:
        return None
    if not isinstance(document, dict) or not isinstance(document.get("paths"), dict):
        return None
    return Spec(document)


def _pointer(document: Any, parts: Iterable[str]) -> Any:
    node = document
    for part in parts:
        key = part.replace("~1", "/").replace("~0", "~")
        if not isinstance(node, dict) or key not in node:
            return None
        node = node[key]
    return node


def _json_schema(owner: dict[str, Any]) -> Any:
    content = owner.get("content")
    if not isinstance(content, dict):
        return None
    for media, value in content.items():
        if "json" in str(media) and isinstance(value, dict):
            return value.get("schema")
    return None


def _is_null(schema: Any) -> bool:
    return isinstance(schema, dict) and schema.get("type") == "null"


def _show(path: str) -> str:
    return path.replace("\0", "{}")
