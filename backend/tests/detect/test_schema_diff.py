"""One small case per rule of the schema diff, in both directions."""

from typing import Any

import pytest
from detect_helpers import diff, diff_schemas, fields, kinds, only, operation, spec

STRING, INTEGER = {"type": "string"}, {"type": "integer"}


@pytest.mark.parametrize(
    ("direction", "kind", "works_on"),
    [("request", "request.field_removed", "both"), ("response", "response.field_removed", "new_only")],
)
def test_removed_field(direction: str, kind: str, works_on: str) -> None:
    found = only(diff_schemas(direction, fields(a=STRING, b=INTEGER), fields(a=STRING)))
    assert (found.kind, found.pointer, found.effect, found.works_on) == (kind, "/b", "conditional", works_on)
    assert found.before == "b: integer"


def test_rename_is_guessed_only_for_similar_names_of_one_type() -> None:
    found = only(diff_schemas("response", fields(state=STRING), fields(status=STRING)))
    assert (found.kind, found.renamed_to) == ("response.field_renamed_or_moved", "status")
    other_type = diff_schemas("response", fields(state=STRING), fields(status=INTEGER))
    assert kinds(other_type) == {("response.field_removed", "/state")}
    unlike = diff_schemas("response", fields(source=STRING), fields(payment_method=STRING))
    assert kinds(unlike) == {("response.field_removed", "/source")}


def test_two_equally_good_candidates_are_not_a_rename() -> None:
    found = only(diff_schemas("response", fields(name=STRING), fields(name1=STRING, name2=STRING)))
    assert found.kind == "response.field_removed"


@pytest.mark.parametrize(
    ("direction", "old", "new", "expected"),
    [
        ("request", {"type": "integer"}, {"type": "string"}, "request.type_changed"),
        ("response", {"type": "integer"}, {"type": "string"}, "response.type_changed"),
        ("request", {"type": "integer"}, {"type": "number"}, None),
        ("request", {"type": "number"}, {"type": "integer"}, "request.type_changed"),
        ("response", {"type": "number"}, {"type": "integer"}, None),
        ("response", {"type": "integer"}, {"type": "number"}, "response.type_changed"),
        ("response", STRING, {"type": ["string", "null"]}, "response.type_changed"),
        ("response", {"type": ["string", "null"]}, STRING, None),
        ("request", {"type": ["string", "null"]}, STRING, "request.type_changed"),
        ("request", STRING, {"type": ["string", "null"]}, None),
        ("response", STRING, {"type": "string", "format": "date"}, None),
        ("response", {"type": "string", "format": "date"}, STRING, "response.type_changed"),
        ("response", STRING, {}, "response.type_changed"),
        ("request", STRING, {}, None),
        ("request", {}, STRING, "request.type_changed"),
        ("response", {"enum": ["a"]}, {"enum": ["a", "b"]}, "response.enum_added"),
        ("response", {"enum": ["a", "b"]}, {"enum": ["a"]}, None),
        ("request", {"enum": ["a", "b"]}, {"enum": ["a"]}, "request.constraint_tightened"),
        ("request", {"enum": ["a"]}, {"enum": ["a", "b"]}, None),
        ("request", {"type": "integer", "maximum": 9}, {"type": "integer", "maximum": 5},
         "request.constraint_tightened"),
        ("request", {"type": "integer", "maximum": 5}, {"type": "integer", "maximum": 9}, None),
        ("request", {"type": "integer", "minimum": 1}, {"type": "integer", "minimum": 2},
         "request.constraint_tightened"),
        ("response", {"type": "integer", "maximum": 9}, {"type": "integer", "maximum": 5}, None),
        ("request", STRING, {"type": "string", "pattern": "(a+)+$"}, "request.constraint_tightened"),
        ("request", {"type": "integer", "default": 1}, {"type": "integer", "default": 2},
         "request.default_changed"),
        ("response", {"type": "integer", "default": 1}, {"type": "integer", "default": 2}, None),
        ("request", {"type": "boolean", "default": True}, {"type": "boolean", "default": 1},
         "request.default_changed"),
        ("response", STRING, {"type": "string", "deprecated": True}, "lifecycle.deprecated"),
        ("response", STRING, {"type": "string", "not": {"enum": ["x"]}}, "unknown"),
    ],
)  # fmt: skip
def test_field_rules(direction: str, old: Any, new: Any, expected: str | None) -> None:
    found = diff_schemas(direction, fields(a=old), fields(a=new))
    assert kinds(found) == ({(expected, "/a")} if expected else set())


def test_required_request_fields() -> None:
    old = fields(a=STRING)
    became = only(diff_schemas("request", old, {**old, "required": ["a"]}))
    assert (became.kind, became.effect, became.works_on) == ("request.field_required", "breaking", "both")
    added = only(diff_schemas("request", old, {**fields(a=STRING, b=STRING), "required": ["b"]}))
    assert (added.kind, added.pointer, added.works_on) == ("request.field_required", "/b", "new_only")


def test_response_field_that_may_now_be_absent() -> None:
    old = fields(a=STRING)
    found = only(diff_schemas("response", {**old, "required": ["a"]}, old))
    assert (found.kind, found.after) == ("response.type_changed", "a: may be absent")


def test_added_fields_are_counted_not_listed() -> None:
    found = diff_schemas("response", fields(a=STRING), fields(a=STRING, b=STRING))
    assert not found.items and found.ignored == {"added fields": 1}


def test_read_only_fields_are_not_request_fields() -> None:
    old = fields(a=STRING, id={"type": "string", "readOnly": True})
    assert not diff_schemas("request", old, fields(a=STRING)).items
    assert kinds(diff_schemas("response", old, fields(a=STRING))) == {("response.field_removed", "/id")}


def test_openapi_30_and_31_mean_the_same() -> None:
    old = fields(a={"type": "string", "nullable": True}, b={"type": "integer", "minimum": 1,
                                                            "exclusiveMinimum": True})  # fmt: skip
    new = fields(a={"type": ["string", "null"]}, b={"type": "integer", "exclusiveMinimum": 1})
    for direction in ("request", "response"):
        found = diff_schemas(direction, old, new, versions=("3.0.3", "3.1.0"))
        assert not found.items and not found.ignored


def test_description_changes_are_not_changes() -> None:
    old = fields(a={"type": "string", "description": "one", "example": 1})
    found = diff_schemas("response", old, fields(a={"type": "string", "description": "two"}))
    assert not found.items and not found.ignored


def test_fields_named_like_keywords_are_fields() -> None:
    old = fields(description=STRING, example=STRING, title=STRING, default=INTEGER)
    found = diff_schemas("response", old, fields())
    assert {pointer for _, pointer in kinds(found)} == {"/description", "/example", "/title", "/default"}


def test_nested_arrays_maps_and_escaped_names() -> None:
    def nested(inner: dict[str, Any]) -> dict[str, Any]:
        return fields(data={"type": "array", "items": fields(m={"additionalProperties": inner})})

    found = diff_schemas("response", nested(fields(**{"a/b": STRING})), nested(fields()))
    assert kinds(found) == {("response.field_removed", "/data/*/m/*/a~1b")}


def test_all_of_parts_are_merged() -> None:
    old = {"allOf": [fields(a=STRING), {**fields(b=STRING), "required": ["b"]}]}
    assert not diff_schemas("response", old, {**fields(a=STRING, b=STRING), "required": ["b"]}).items
    assert kinds(diff_schemas("response", old, fields(a=STRING))) == {("response.field_removed", "/b")}


@pytest.mark.parametrize("keyword", ["oneOf", "anyOf"])
def test_changes_inside_union_members_are_found(keyword: str) -> None:
    """The first version of the diff dropped every `oneOf`; oasdiff showed it on GitHub's real file."""
    old = {keyword: [{"$ref": "#/components/schemas/A"}, STRING]}
    schemas = [{"schemas": {"A": fields(a=STRING, b=STRING)}}, {"schemas": {"A": fields(a=STRING)}}]
    documents = [spec({"/x": {"get": operation(response=old)}}, components=part) for part in schemas]
    assert kinds(diff(*documents)) == {("response.field_removed", "/b")}


def test_union_members_that_come_or_go() -> None:
    one, two = {"oneOf": [STRING, INTEGER]}, {"oneOf": [STRING, INTEGER, {"type": "boolean"}]}
    assert only(diff_schemas("response", one, two)).kind == "response.type_changed"
    assert not diff_schemas("response", two, one).items
    assert only(diff_schemas("request", two, one)).kind == "request.type_changed"
    assert not diff_schemas("request", one, two).items


def test_null_member_means_nullable() -> None:
    old = fields(a={"anyOf": [STRING, {"type": "null"}]})
    assert not diff_schemas("response", old, fields(a={"type": ["string", "null"]})).items
    assert only(diff_schemas("response", fields(a=STRING), old)).effect == "breaking"


def test_recursive_schema_is_compared_once() -> None:
    def node(**extra: Any) -> dict[str, Any]:
        child = {"$ref": "#/components/schemas/Node"}
        return {"schemas": {"Node": fields(child=child, children={"type": "array", "items": child}, **extra)}}

    paths = {"/x": {"get": operation(response={"$ref": "#/components/schemas/Node"})}}
    found = diff(spec(paths, components=node(gone=STRING)), spec(paths, components=node()))
    assert kinds(found) == {("response.field_removed", "/gone")}
    assert any("Recursive" in note for note in found.notes)


def test_missing_reference_is_reported_as_unknown() -> None:
    found = diff_schemas("response", fields(a={"$ref": "#/components/schemas/Gone"}), fields(a=STRING))
    assert ("unknown", "/a") in kinds(found)
