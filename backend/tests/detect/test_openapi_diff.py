"""Operations, parameters, bodies, status codes, security and the parts that are only checked for equality."""

from typing import Any

import pytest
from detect_helpers import as_document, body, diff, fields, kinds, only, operation, spec

from sma.detect.openapi import has_pointer, server_urls

STRING = {"type": "string"}


def param(name: str, where: str = "query", schema: Any = None, **rest: Any) -> dict[str, Any]:
    return {"name": name, "in": where, "schema": schema or STRING, **rest}


def test_removed_operation_even_when_it_was_deprecated_and_past_its_sunset() -> None:
    old = spec({"/a": {"get": operation(deprecated=True, **{"x-sunset": "2020-01-01"})}})
    found = only(diff(old, spec({})))
    assert (found.kind, found.effect, found.method, found.path) == (
        "operation.removed",
        "breaking",
        "GET",
        "/a",
    )


def test_same_operation_id_elsewhere_is_a_guessed_move() -> None:
    old = spec({"/a": {"get": operation(operationId="listA")}})
    found = only(diff(old, spec({"/v2/a": {"get": operation(operationId="listA")}})))
    assert (found.kind, found.renamed_to) == ("operation.moved", "GET /v2/a")


def test_renamed_path_parameter_is_the_same_operation() -> None:
    def with_name(name: str) -> dict[str, Any]:
        return spec({f"/a/{{{name}}}": {"get": operation(parameters=[param(name, "path", required=True)])}})

    assert not diff(with_name("id"), with_name("a_id")).items


def test_parameters() -> None:
    old = spec({"/a": {"get": operation(parameters=[param("x"), param("y"), param("X-H", "header")])}})
    new = [param("y", required=True), param("z", required=True), param("x-h", "header")]
    found = diff(old, spec({"/a": {"parameters": new, "get": operation()}}))
    assert kinds(found) == {
        ("request.field_removed", "query:x"),
        ("request.field_required", "query:y"),
        ("request.field_required", "query:z"),
    }


def test_parameter_schema_change_names_the_parameter() -> None:
    old = spec({"/a": {"get": operation(parameters=[param("n", schema={"type": "string"})])}})
    new = spec({"/a": {"get": operation(parameters=[param("n", schema={"type": "integer"})])}})
    assert kinds(diff(old, new)) == {("request.type_changed", "query:n")}


def test_request_body_changes() -> None:
    plain = operation()
    needed = {**plain, "requestBody": {"required": True, **body(fields(a=STRING))}}
    optional = {**plain, "requestBody": body(fields(a=STRING))}

    def compare(old: Any, new: Any) -> set[tuple[str, str | None]]:
        return kinds(diff(spec({"/a": {"post": old}}), spec({"/a": {"post": new}})))

    assert compare(plain, needed) == {("request.field_required", "")}
    assert compare(optional, needed) == {("request.field_required", "")}
    assert compare(needed, plain) == {("request.field_removed", "")}
    assert compare(plain, optional) == set()
    form = {**plain, "requestBody": {"content": {"application/xml": {}}}}
    assert compare(optional, form) == {("request.type_changed", "")}


def test_changed_status_still_compares_the_body() -> None:
    old = operation(response=fields(a=STRING, b=STRING))
    new = {"responses": {"202": body(fields(a=STRING))}}
    found = diff(spec({"/a": {"post": old}}), spec({"/a": {"post": new}}))
    assert kinds(found) == {("response.status_or_media_changed", ""), ("response.field_removed", "/b")}


def test_media_type_with_parameters_is_the_same_media_type() -> None:
    new = {"responses": {"200": {"content": {"application/json; charset=utf-8": {"schema": {}}}}}}
    assert not diff(spec({"/a": {"get": operation()}}), spec({"/a": {"get": new}})).items


@pytest.mark.parametrize(
    ("old", "new", "changed"),
    [
        ([{"key": []}], [{"key": []}, {"oauth": []}], False),
        ([{"key": []}], [{"oauth": []}], True),
        ([{"oauth": ["read"]}], [{"oauth": ["read", "admin"]}], True),
        ([{"oauth": ["read", "admin"]}], [{"oauth": ["read"]}], False),
        ([{"key": []}], [], False),
        ([], [{"key": []}], True),
        ([{"x-key": []}], [{"y-key": []}], True),
    ],
)
def test_operation_security(old: Any, new: Any, changed: bool) -> None:
    found = diff(
        spec({"/a": {"get": operation(security=old)}}), spec({"/a": {"get": operation(security=new)}})
    )
    assert kinds(found) == ({("auth.changed", None)} if changed else set())


def test_document_security_is_reported_once() -> None:
    paths = {f"/{name}": {"get": operation(response=fields(**{name: STRING}))} for name in "ab"}
    found = only(diff(spec(paths, security=[{"key": []}]), spec(paths, security=[{"oauth": []}])))
    assert (found.kind, found.path, found.pointer) == ("auth.changed", None, "#/security")


def test_security_scheme_and_server() -> None:
    def doc(name: str, url: str) -> dict[str, Any]:
        scheme = {"type": "apiKey", "in": "header", "name": name}
        return spec({}, components={"securitySchemes": {"key": scheme}}, servers=[{"url": url}])

    found = diff(doc("X-Old", "https://a.example/v1"), doc("X-New", "https://b.example/v1/"))
    assert {item.kind for item in found.items.values()} == {"auth.changed", "server.changed"}


@pytest.mark.parametrize(
    ("place", "pointer"),
    [
        ({"callbacks": {"done": {}}}, "#/callbacks"),
        ({"servers": [{"url": "https://other.example"}]}, "#/servers"),
        ({"responses": {"200": {"headers": {"X-A": {}}, **body({})}}}, "#/responses/headers"),
        ({"responses": {"200": body({}), "422": body({})}}, None),
    ],
)
def test_what_is_not_covered_becomes_unknown(place: dict[str, Any], pointer: str | None) -> None:
    old, new = operation(), {**operation(), **place}
    found = diff(spec({"/a": {"get": old}}), spec({"/a": {"get": new}}))
    assert kinds(found) == ({("unknown", pointer)} if pointer else set())


def test_changed_error_body_and_webhooks_are_unknown() -> None:
    def doc(name: str) -> dict[str, Any]:
        reply = {"200": body({}), "default": body(fields(**{name: STRING}))}
        return spec({"/a": {"get": {"responses": reply}}}, webhooks={name: {}})

    assert kinds(diff(doc("a"), doc("b"))) == {("unknown", "#/responses"), ("unknown", "#/webhooks")}


def test_deprecated_operation() -> None:
    found = only(diff(spec({"/a": {"get": operation()}}), spec({"/a": {"get": operation(deprecated=True)}})))
    assert (found.kind, found.effect) == ("lifecycle.deprecated", "deprecation")


def test_same_input_gives_the_same_findings_in_the_same_order() -> None:
    old = spec(
        {f"/{n}": {"get": operation(response=fields(**{k: STRING for k in "abcdef"}))} for n in range(5)}
    )
    new = spec({f"/{n}": {"get": operation(response=fields(a=STRING))} for n in range(5)})
    runs = [list(diff(old, new).items.values()) for _ in range(2)]
    assert runs[0] == runs[1] and len(runs[0]) == 25


def test_has_pointer() -> None:
    items = {"type": "array", "items": {"$ref": "#/components/schemas/A"}}
    document = as_document(
        spec(
            {"/a/{id}": {"post": operation(fields(x=STRING), fields(data=items), parameters=[param("q")])}},
            components={"schemas": {"A": {"oneOf": [fields(fee=STRING), fields(other=STRING)]}}},
        )
    )
    assert has_pointer(document, "POST", "/a/{other}", "response", "/data/*/fee")
    assert has_pointer(document, "POST", "/a/{id}", "request", "/x")
    assert has_pointer(document, "POST", "/a/{id}", "request", "query:q")
    assert not has_pointer(document, "POST", "/a/{id}", "request", "/data")
    assert not has_pointer(document, "POST", "/a/{id}", "response", "/data/fee")
    assert not has_pointer(document, "GET", "/a/{id}", "response", "/data")


def test_server_urls_keep_only_plain_https() -> None:
    urls = ["https://a.example/v1/", "http://a.example", "https://{region}.example", "/v1"]
    assert server_urls(as_document(spec({}, servers=[{"url": url} for url in urls]))) == [
        "https://a.example/v1"
    ]
