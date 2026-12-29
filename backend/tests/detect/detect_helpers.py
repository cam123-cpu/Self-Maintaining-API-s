"""Small OpenAPI documents built in the test, so each test shows exactly what changed."""

import json
from typing import Any

from sma.detect.findings import Finding, Findings
from sma.detect.load import Document, load_document
from sma.detect.openapi import diff_documents

Schema = dict[str, Any]


def as_document(root: dict[str, Any]) -> Document:
    return load_document(json.dumps(root).encode())


def spec(paths: dict[str, Any], version: str = "3.1.0", **rest: Any) -> dict[str, Any]:
    return {"openapi": version, "info": {"title": "t", "version": "1"}, "paths": paths, **rest}


def body(schema: Schema) -> dict[str, Any]:
    return {"content": {"application/json": {"schema": schema}}}


def operation(request: Schema | None = None, response: Schema | None = None, **rest: Any) -> dict[str, Any]:
    result: dict[str, Any] = {"responses": {"200": {"description": "ok", **body(response or {})}}, **rest}
    return result if request is None else {**result, "requestBody": body(request)}


def fields(**props: Schema) -> Schema:
    return {"type": "object", "properties": props}


def diff(old: dict[str, Any], new: dict[str, Any]) -> Findings:
    return diff_documents(as_document(old), as_document(new))


def diff_schemas(
    direction: str, old: Schema, new: Schema, versions: tuple[str, str] = ("3.1.0", "3.1.0"), **rest: Any
) -> Findings:
    """Diff one operation whose request or response body goes from `old` to `new`."""
    documents = [
        spec({"/things": {"post": operation(**{direction: schema})}}, version, **rest)
        for schema, version in zip((old, new), versions, strict=True)
    ]
    return diff(*documents)


def only(found: Findings) -> Finding:
    assert len(found.items) == 1, list(found.items)
    return next(iter(found.items.values()))


def kinds(found: Findings) -> set[tuple[str, str | None]]:
    return {(item.kind, item.pointer) for item in found.items.values()}
