"""`check_contract` for OpenAPI and for wheels."""

from typing import Any

import pytest

from sma import scan
from sma.contracts import (
    CallSite,
    MoveResponseField,
    OldArg,
    PassArg,
    Release,
    RenameRequestField,
    RenameSymbol,
    RewriteArgs,
    Span,
    compute_site_id,
)
from sma.errors import ScanError
from tests.scan.builders import API, header_pin, http, release, snapshot, spec, symbol, wheel


def site_at(text: str, needle: str, rel: Release, index: int = 0) -> CallSite:
    start = len(text[: text.index(needle)].encode())
    end = start + len(needle.encode())
    change = rel.changes[index]
    return CallSite(
        id=compute_site_id(change.id, "a.py", start, end),
        change_id=change.id,
        language="python",
        path="a.py",
        start_byte=start,
        end_byte=end,
        line=1,
        end_line=1,
        target="x",
        confidence="exact",
        reason="r",
        window=Span(start_byte=0, end_byte=len(text.encode())),
    )


def check(text: str, needle: str, rel: Release) -> str:
    (result,) = scan.check_contract(snapshot({"a.py": text}), [site_at(text, needle, rel)], rel)
    return result.status


PAYMENT = {
    "type": "object",
    "properties": {
        "charges": {"type": "object", "properties": {"fee": {"type": "integer"}}},
        "items": {"type": "array", "items": {"$ref": "#/components/schemas/Item"}},
        "extra": {"type": "object", "additionalProperties": True},
        "loop": {"$ref": "#/components/schemas/Loop"},
        "either": {
            "oneOf": [
                {"type": "object", "properties": {"a": {}}},
                {"type": "object", "properties": {"b": {}}},
            ]
        },
    },
}
SPEC = spec(
    {
        "/payments": {
            "post": {
                "parameters": [{"name": "dry", "in": "query"}],
                "requestBody": {
                    "content": {"application/json": {"schema": {"$ref": "#/components/schemas/New"}}}
                },
                "responses": {},
            }
        },
        "/payments/{id}": {
            "get": {"responses": {"200": {"content": {"application/json": {"schema": PAYMENT}}}}},
        },
    },
    {
        "Item": {"allOf": [{"type": "object", "properties": {"sku": {"type": "string"}}}]},
        "Loop": {"$ref": "#/components/schemas/Loop"},
        "New": {
            "type": "object",
            "required": ["method"],
            "properties": {
                "method": {},
                "to": {"type": "object", "required": ["id"], "properties": {"id": {}}},
            },
        },
    },
)


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ('json={"method": 1}', "passed"),
        ('json={"method": 1}, params={"dry": 1}', "passed"),
        ('json={"method": 1}, params={"wet": 1}', "failed"),
        ('json={"source": 1}', "failed"),
        ('json={"method": 1, "source": 1}', "failed"),
        ('json={"method": 1, "to": {}}', "passed"),
        ('json={"method": 1, "to": {"name": 2}}', "failed"),
        ("json={}", "failed"),
        ("json=body", "inconclusive"),
        ('json={"method": 1, **body}', "inconclusive"),
    ],
)
def test_requests(store, arguments: str, expected: str) -> None:
    change = http(
        "request.field_renamed",
        "POST",
        "/payments",
        "/source",
        RenameRequestField(old_name="source", new_name="method"),
    )
    call = f'requests.post("{API}/payments", {arguments})'
    text = f"import requests\n\n\ndef f(body):\n    {call}\n"
    assert check(text, call, release("openapi", [change], new=SPEC)) == expected


@pytest.mark.parametrize(
    ("access", "expected"),
    [
        ('p["charges"]["fee"]', "passed"),
        ('p["fee"]', "failed"),
        ('p["items"][0]["sku"]', "passed"),
        ('p["items"][0]["name"]', "failed"),
        ('p["extra"]["any"]', "inconclusive"),
        ('p["loop"]["any"]', "inconclusive"),
        ('p["either"]["a"]', "inconclusive"),
        ("p[key]", "inconclusive"),
        ('other["fee"]', "inconclusive"),
    ],
)
def test_responses(store, access: str, expected: str) -> None:
    change = http(
        "response.field_removed",
        "GET",
        "/payments/{id}",
        "/fee",
        MoveResponseField(from_path=("fee",), to_path=("charges", "fee")),
    )
    text = (
        "import requests\n"
        "\n"
        "\n"
        "def f(i, key, other):\n"
        f'    p = requests.get(f"{API}/payments/{{i}}").json()\n'
        f"    return {access}\n"
    )
    assert check(text, access, release("openapi", [change], new=SPEC)) == expected


def test_a_removed_operation_and_a_missing_spec(store) -> None:
    change = http("operation.removed", "GET", "/gone", None)
    call = f'requests.get("{API}/gone")'
    text = f"import requests\n\n{call}\n"
    assert check(text, call, release("openapi", [change], new=SPEC)) == "failed"
    assert check(text, call, release("openapi", [change], new=b"not a spec")) == "inconclusive"


def test_pins(store) -> None:
    rel = release("openapi", [header_pin("V", "1", "2")], new=SPEC)
    text = 'H = {"V": "2", "W": "1", "X": x}\n'
    assert [check(text, needle, rel) for needle in ('"2"', '"1"', "x}"[:1])] == [
        "passed",
        "failed",
        "inconclusive",
    ]


WHEEL = wheel(
    {
        "acme/__init__.py": "from ._client import Client\nfrom .models import *\n",
        "acme/_client.py": "from .files import Files\n\n\nclass Client:\n    files: Files\n",
        "acme/base.py": "class Base:\n    def inherited(self): ...\n",
        "acme/models.py": "class New:\n    pass\n",
        "acme/files.py": "from .base import Base\nfrom other import Unknown\n\n\nclass Files(Base):\n"
        "    def get(self, file, *, store_id, timeout=None): ...\n    def loose(self, **params): ...\n\n\n"
        "class Odd(Unknown):\n    pass\n",
    }
)


def symbol_release(
    name: str, transform: Any, module: str = "acme.files", access: str | None = None
) -> Release:
    path = access or f"acme:Client().files.{name.rsplit('.', 1)[-1]}"
    return release("python_sdk", [symbol(module, name, [path], transform)], "acme", new=WHEEL)


@pytest.mark.parametrize(
    ("name", "new", "written", "expected"),
    [
        ("Files.old", "inherited", "inherited", "passed"),
        ("Files.old", "inherited", "old", "failed"),
        ("Files.old", "missing", "missing", "failed"),
        ("Odd.old", "missing", "missing", "inconclusive"),
        ("Files.old", "loose", "loose", "passed"),
    ],
)
def test_renamed_methods(store, name: str, new: str, written: str, expected: str) -> None:
    text = f"import acme\n\nacme.Client().files.{written}()\n"
    assert check(text, written, symbol_release(name, RenameSymbol(new_name=new))) == expected


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ("1, store_id=2", "passed"),
        ("1, 2", "failed"),
        ("1", "failed"),
        ("1, store_id=2, other=3", "failed"),
        ("*x", "inconclusive"),
    ],
)
def test_signatures(store, arguments: str, expected: str) -> None:
    rule = RewriteArgs(
        old_args=(OldArg(ref="s", position=0), OldArg(ref="f", position=1)),
        new_args=(PassArg(ref="f"), PassArg(ref="s", keyword="store_id")),
    )
    call = f"acme.Client().files.get({arguments})"
    assert check(f"import acme\n\n{call}\n", call, symbol_release("Files.get", rule)) == expected


def test_a_class_that_moved_to_another_module_is_found_through_its_export(store) -> None:
    rel = symbol_release("Old", RenameSymbol(new_name="New"), "acme._old", "acme:Old")
    assert check("import acme\n\nacme.New()\n", "New", rel) == "passed"
    bad = release(
        "python_sdk", [symbol("acme", "Old", ["acme:Old"], RenameSymbol(new_name="New"))], "acme", new=b"x"
    )
    assert check("import acme\n\nacme.New()\n", "New", bad) == "inconclusive"


def test_a_site_that_does_not_belong_is_an_error(store) -> None:
    rel = symbol_release("Files.old", RenameSymbol(new_name="inherited"))
    site = site_at("import acme\n", "acme", rel)
    with pytest.raises(ScanError):
        scan.check_contract(snapshot({"b.py": ""}), [site], rel)
    with pytest.raises(ScanError):
        scan.check_contract(
            snapshot({"a.py": ""}), [site.model_copy(update={"change_id": "chg_" + "0" * 16})], rel
        )
