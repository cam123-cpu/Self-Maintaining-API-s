"""Hostile and broken files. Every one must be refused with a reason, not half read."""

import json

import pytest
from detect_helpers import spec

from sma.detect import load
from sma.detect.load import load_document, look_up
from sma.errors import InputLimitExceeded, InvalidSpec, ReferenceRefused


def encoded(**extra: object) -> bytes:
    return json.dumps({**spec({}), **extra}).encode()


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"[]",
        b"{",
        b"\xff\xfe{}",
        b"just text",
        b'{"openapi": NaN}',
        b'{"swagger": "2.0", "paths": {}}',
        b'{"openapi": "3.2.0", "paths": {}}',
        b'{"openapi": "3.1.0", "paths": []}',
        b"openapi: 3.1.0\npaths: !!python/object/apply:os.system [echo]\n",
        b"a: b: c",
    ],
)
def test_not_a_supported_document(data: bytes) -> None:
    with pytest.raises(InvalidSpec):
        load_document(data)


@pytest.mark.parametrize(
    "target",
    ["http://169.254.169.254/latest", "https://a.example/x.json#/A", "file:///etc/passwd", "other.yaml#/A"],
)
def test_reference_outside_the_file_is_refused(target: str) -> None:
    with pytest.raises(ReferenceRefused):
        load_document(encoded(components={"schemas": {"A": {"items": {"$ref": target}}}}))


def test_reference_in_an_example_is_data() -> None:
    load_document(encoded(components={"schemas": {"A": {"example": {"$ref": "https://a.example"}}}}))


def test_property_called_ref_is_a_property() -> None:
    document = load_document(
        encoded(components={"schemas": {"A": {"properties": {"$ref": {"type": "string"}}}}})
    )
    assert document.references == set()


def test_deep_nesting_is_refused() -> None:
    depth = load.MAX_DEPTH + 1
    with pytest.raises(InputLimitExceeded):
        load_document(encoded(extra=json.loads("[" * depth + "]" * depth)))
    with pytest.raises(InputLimitExceeded):
        load_document(b'{"a":' * 200_000)
    with pytest.raises(InputLimitExceeded):
        load_document(b"a: " + b"[" * depth + b"]" * depth)


def test_yaml_alias_bomb_is_refused() -> None:
    lines = ["a0: &a0 [x, x]"]
    lines += [f"a{n}: &a{n} [{', '.join([f'*a{n - 1}'] * 9)}]" for n in range(1, 30)]
    with pytest.raises(InputLimitExceeded):
        load_document("\n".join(lines).encode())


def test_small_alias_count_that_expands_too_far(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(load, "MAX_NODES", 1000)
    lines = ["openapi: 3.1.0", "a0: &a0 [x, x]"]
    lines += [f"a{n}: &a{n} [{', '.join([f'*a{n - 1}'] * 9)}]" for n in range(1, 6)]
    with pytest.raises(InputLimitExceeded):
        load_document("\n".join(lines).encode())


def test_yaml_that_contains_itself_is_refused() -> None:
    with pytest.raises(InputLimitExceeded):
        load_document(b"openapi: 3.1.0\nx: &a\n  y: *a\n")


def test_size_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(load, "MAX_JSON_BYTES", 10)
    monkeypatch.setattr(load, "MAX_YAML_BYTES", 10)
    for data in (encoded(), b"openapi: 3.1.0"):
        with pytest.raises(InputLimitExceeded):
            load_document(data)


def test_yaml_dates_and_status_numbers_stay_text() -> None:
    document = load_document(
        b"\xef\xbb\xbfopenapi: 3.0.3\npaths:\n  /a:\n    get:\n      responses:\n        200: {$ref: '#/x'}\n"
        b"x-ignored: 1\nx: {enum: [2026-01-15, 1, true]}\n"
    )
    assert document.is_30
    assert "200" in document.root["paths"]["/a"]["get"]["responses"]
    assert document.root["x"]["enum"] == ['"2026-01-15"', "1", "true"]


def test_look_up() -> None:
    root = {"paths": {"/a/{b}": {"x~y": [1, {"z": 2}]}}}
    assert look_up(root, "#/paths/~1a~1%7Bb%7D/x~0y/1/z") == 2
    assert look_up(root, "#") is root
    for missing in ("#/nope", "#Anchor", "#/paths/~1a~1%7Bb%7D/x~0y/9"):
        assert look_up(root, missing) is None
