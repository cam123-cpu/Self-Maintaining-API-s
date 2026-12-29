"""Every abstention rule of the five transforms, for Python."""

from collections.abc import Sequence
from typing import Any

import pytest

from sma import fix, scan
from sma.contracts import (
    Abstention,
    MoveResponseField,
    OldArg,
    PassArg,
    Release,
    RenameRequestField,
    RenameSymbol,
    RewriteArgs,
    SetVersionPin,
)
from sma.errors import ScanError
from tests.scan.builders import API, apply, fix_exact, header_pin, http, release, snapshot, symbol

EDITED = "edited"


def outcome(
    files: str | dict[str, str], changes: Sequence[dict[str, Any]], surface: str
) -> tuple[list[str], str]:
    """Abstention codes ("edited" when there are none) and the new text of a.py."""
    if isinstance(files, str):
        files = {"a.py": files}
    snap, rel = snapshot(files), release(surface, changes)
    edits, abstentions = fix_exact(snap, rel)
    after = apply(files, edits)
    if abstentions:
        assert not {edit.site_id for edit in edits} & {item.site_id for item in abstentions}
    return [item.code for item in abstentions] or [EDITED] * bool(edits), after["a.py"]


def guarded(text: str, change: dict[str, Any]) -> list[str]:
    """What the codemod answers when a site is called exact although the scan is less sure."""
    snap, rel = snapshot({"a.py": text}), release("openapi", [change])
    results = [
        fix.codemod(snap, site.model_copy(update={"confidence": "exact"}), rel.changes[0])
        for site in scan.scan(snap, rel).sites
    ]
    return [item.code if isinstance(item, Abstention) else EDITED for item in results]


# --- rename_symbol ---

OLD = symbol("acme", "Old", ["acme:Old"], RenameSymbol(new_name="New"), "class")


@pytest.mark.parametrize(
    ("text", "codes"),
    [
        ("from acme import Old, New\nx = [Old, New]\n", ["name_conflict"] * 2),
        ("from acme import Old\nNew = 1\nx = Old\n", ["name_conflict"] * 2),
        ("from acme import Old\n\n\ndef f(New):\n    return Old\n", ["name_conflict"] * 2),
        ("import acme\nx = getattr(acme, 'Old')\n", ["dynamic_code"]),
        ("import acme\nx = hasattr(acme, 'Old')\n", ["dynamic_code"]),
        ("from acme import Old\n__all__ = ['Old']\nx = Old\n", ["public_reexport", "linked_site_abstained"]),
        ("from acme import Old\n\n\ndef f(x: 'Old'):\n    return Old\n", ["linked_site_abstained"] * 2),
        ("import acme\n\nx = acme.Old\nNew = 1\n", [EDITED]),
        ("from acme import Old as Mine\nNew = Mine\n", [EDITED]),
    ],
)
def test_rename_symbol(store, text: str, codes: list[str]) -> None:
    got, after = outcome(text, [OLD], "python_sdk")
    assert got == codes
    if codes != [EDITED]:
        assert after == text


def test_rename_of_an_exported_name(store) -> None:
    files = {"a.py": "from acme import Old\n\nx = Old()\n", "b.py": "from a import Old\n\ny = Old()\n"}
    codes, after = outcome(files, [OLD], "python_sdk")
    # b.py uses the name of a.py, not of the package.
    assert codes == ["public_reexport", "linked_site_abstained", "public_reexport", "public_reexport"]
    assert after == files["a.py"]
    package = {"a.py": "x = 1\n", "pkg/__init__.py": "from acme import Old\n"}
    assert outcome(package, [OLD], "python_sdk")[0] == ["public_reexport"]


def test_two_imports_of_one_name_are_not_renamed(store) -> None:
    text = "try:\n    from acme import Old\nexcept ImportError:\n    from acme_old import Old\nx = Old\n"
    codes, after = outcome(text, [OLD], "python_sdk")
    assert set(codes) == {"conditions_not_met"}
    assert after == text


# --- rewrite_args ---

SWAP = symbol(
    "acme",
    "Files.get",
    ["acme:Client().files.get"],
    RewriteArgs(
        old_args=(
            OldArg(ref="store", position=0, keyword="store"),
            OldArg(ref="file", position=1, keyword="file"),
        ),
        new_args=(PassArg(ref="file"), PassArg(ref="store", keyword="store_id")),
        keep_keywords=("timeout",),
    ),
)


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ("'s', 'f'", "'f', store_id='s'"),
        ("store='s', file='f'", "'f', store_id='s'"),
        ("file='f', store='s'", "'f', store_id='s'"),
        ("s.id, make(1), timeout=3", "make(1), store_id=s.id, timeout=3"),
        ("\n    's',\n    'f',\n", "\n    'f',\n    store_id='s',\n"),
        ("*args", "dynamic_arguments"),
        ("'s', **extra", "dynamic_arguments"),
        ("'s', 'f', limit=1", "conditions_not_met"),
        ("make(1), make(2)", "side_effects"),
        ("'s', c.files.get('a', 'b')", "conditions_not_met"),
        ("'s',  # the store\n 'f'", "comment_would_be_lost"),
        ("('s'), 'f'", "unsupported_syntax"),
        ("timeout=3, store='s', file='f'", "conditions_not_met"),
    ],
)
def test_rewrite_args(store, arguments: str, expected: str) -> None:
    text = f"import acme\n\nc = acme.Client()\nc.files.get({arguments})\n"
    codes, after = outcome(text, [SWAP], "python_sdk")
    if expected.isidentifier():
        assert expected in codes
        assert f"get({arguments})" in after or "c.files.get('a', 'b')" in arguments
    else:
        assert codes == [EDITED]
        assert after == text.replace(arguments, expected)


@pytest.mark.parametrize("arguments", ["'f', store_id='s'", "'f', store_id='s', timeout=2", "", "'f'"])
def test_other_forms_are_not_sites(store, arguments: str) -> None:
    text = f"import acme\n\nacme.Client().files.get({arguments})\n"
    assert scan.scan(snapshot({"a.py": text}), release("python_sdk", [SWAP])).sites == ()


def test_rewrite_args_string_test_and_optional_arguments(store) -> None:
    rule = RewriteArgs(
        old_args=(
            OldArg(ref="id", keyword="id", value="string"),
            OldArg(ref="mode", keyword="mode", required=False),
        ),
        new_args=(PassArg(ref="mode"), PassArg(ref="id")),
    )
    change = symbol("acme", "get", ["acme:get"], rule, "function")
    head = "from acme import get\n\n"
    assert outcome(f"{head}get(id=x, mode=1)\n", [change], "python_sdk")[0] == ["conditions_not_met"]
    assert outcome(f"{head}get(id='x')\n", [change], "python_sdk")[0] == ["conditions_not_met"]
    assert (
        outcome(f"{head}get(id=f'x{{y}}', mode=1)\n", [change], "python_sdk")[1]
        == f"{head}get(1, f'x{{y}}')\n"
    )


def test_a_positional_swap_cannot_be_told_from_the_new_form(store) -> None:
    rule = RewriteArgs(
        old_args=(OldArg(ref="a", position=0), OldArg(ref="b", position=1)),
        new_args=(PassArg(ref="b"), PassArg(ref="a")),
    )
    change = symbol("acme", "get", ["acme:get"], rule, "function")
    assert outcome("from acme import get\n\nget(1, 2)\n", [change], "python_sdk")[0] == ["conditions_not_met"]


# --- rename_request_field ---

SOURCE = http(
    "request.field_renamed",
    "POST",
    "/payments",
    "/source",
    RenameRequestField(old_name="source", new_name="method"),
)


def post(body: str, before: str = "pass") -> str:
    return (
        "import requests\n"
        "\n"
        "\n"
        "def pay(source, extra):\n"
        f"    {before}\n"
        f'    requests.post("{API}/payments", {body})\n'
    )


@pytest.mark.parametrize(
    ("body", "before", "codes"),
    [
        ('json={"source": source}', "pass", [EDITED]),
        ("json=body", 'body = {"source": source}', [EDITED]),
        ("json=body", 'body = {"source": source, "a": 1}; print(body["a"])', [EDITED]),
        ('json={"source": source, **extra}', "pass", ["dynamic_arguments"]),
        ('json={"source": source, extra: 1}', "pass", ["dynamic_arguments"]),
        ('json={"source": source}, **extra', "pass", ["dynamic_arguments"]),
        ('json={"source": source, "method": 1}', "pass", ["name_conflict"]),
        ('data={"source": source}', "pass", ["conditions_not_met"]),
        ("json=body", 'body = {"source": source}; body["x"] = 1', ["conditions_not_met"]),
        ("json=body", 'body = {"source": source}; body.update(extra)', ["conditions_not_met"]),
        ("json=body", 'body = {"source": source}; print(body["source"])', ["conditions_not_met"]),
        ("json=body", 'body = {"source": source}; extra(body)', ["conditions_not_met"]),
        ("json=body", 'body = {"source": source}\n    if extra:\n        body = {"source": 2}', []),
        ("json=body", "body = dict(source=source)", []),
        ("json=extra", "pass", []),
    ],
)
def test_rename_request_field(store, body: str, before: str, codes: list[str]) -> None:
    text = post(body, before)
    got, after = outcome(text, [SOURCE], "openapi")
    assert got == codes
    assert after == (text.replace('{"source"', '{"method"') if codes == [EDITED] else text)
    if not codes:
        sites = scan.scan(snapshot({"a.py": text}), release("openapi", [SOURCE])).sites
        assert [site.confidence for site in sites] == ["probable"]


def test_a_body_made_outside_the_function_is_not_edited(store) -> None:
    text = (
        "import requests\n"
        "\n"
        f'BODY = {{"source": 1}}\n'
        "\n"
        "\n"
        "def pay():\n"
        f'    requests.post("{API}/payments", json=BODY)\n'
    )
    assert outcome(text, [SOURCE], "openapi") == (["conditions_not_met"], text)


def test_containers_and_list_wrap(store) -> None:
    rule = RenameRequestField(container=("items", "*"), old_name="tag", new_name="tags", wrap="list")
    change = http("request.field_renamed", "POST", "/payments", "/items/*/tag", rule)
    text = post('json={"items": [{\'tag\': a}, {"tag": b if c else d}]}')
    codes, after = outcome(text, [change], "openapi")
    assert codes == [EDITED]
    assert after == text.replace("'tag': a", "'tags': [a]").replace(
        '"tag": b if c else d', '"tags": [b if c else d]'
    )
    for value in ("None", "x or None", "[a]", "list(a)", "(1, 2)"):
        assert outcome(post(f'json={{"items": [{{"tag": {value}}}]}}'), [change], "openapi")[0] == [
            "ambiguous_value"
        ]


# --- move_response_field ---


def move(source: str, *target: str) -> dict[str, Any]:
    rule = MoveResponseField(from_path=tuple(source.split(".")), to_path=target)
    return http("response.field_removed", "GET", "/payments/{id}", f"/{source.replace('.', '/')}", rule)


def read(use: str) -> str:
    return (
        "import requests\n"
        "\n"
        "\n"
        "def f(i, key):\n"
        f'    p = requests.get(f"{API}/payments/{{i}}").json()\n'
        f"    {use}\n"
    )


@pytest.mark.parametrize(
    ("use", "target", "expected"),
    [
        ('return p["fee"]', ("a", "b"), 'return p["a"]["b"]'),
        ("return p['fee'][0]", ("a",), "return p['a'][0]"),
        ("return f\"{p['fee']}\"", ("a", "b"), "return f\"{p['a']['b']}\""),
        ('return p.get("fee", 0)', ("a",), 'return p.get("a", 0)'),
        ('return p.get("fee")', ("a", "b"), "ambiguous_value"),
        ('p["fee"] = 1', ("a",), "conditions_not_met"),
        ('p["fee"] += 1', ("a",), "conditions_not_met"),
        ('del p["fee"]', ("a",), "conditions_not_met"),
        ('return p.pop("fee")', ("a",), "conditions_not_met"),
        ('return "fee" in p', ("a",), "conditions_not_met"),
        ('return p["fee"] if "fee" in p else 0', ("a",), "conditions_not_met"),
        ('return p["fee"] if p.get("fee") else 0', ("a", "b"), "conditions_not_met ambiguous_value"),
        ('p.update(key)\n    return p["fee"]', ("a",), "conditions_not_met"),
        ('p |= key\n    return p["fee"]', ("a",), ""),
        ('p["a"] = 1\n    return p["fee"]', ("a", "b"), "conditions_not_met"),
        ('p[key] = 1\n    return p["fee"]', ("a",), "conditions_not_met dynamic_code"),
        ('q = p\n    q["fee"] = 1\n    return p["fee"]', ("a",), "conditions_not_met"),
        ('out = {}\n    out["fee"] = p["fee"]', ("a",), 'out = {}\n    out["fee"] = p["a"]'),
        ('x, p["fee"] = 1, 2', ("a",), "conditions_not_met"),
    ],
)
def test_move_response_field(store, use: str, target: tuple[str, ...], expected: str) -> None:
    text = read(use)
    codes, after = outcome(text, [move("fee", *target)], "openapi")
    if "p" not in expected:  # codes, or nothing when the scan reports no site to edit
        assert EDITED not in codes
        assert after == text
        if expected:
            assert set(guarded(text, move("fee", *target))) == set(expected.split())
    else:
        assert codes == [EDITED]
        assert after == text.replace(use, expected)


def test_a_shared_object_is_checked_in_the_whole_file(store) -> None:
    text = "import requests\n\nP = "
    text += f'requests.get(f"{API}/payments/{{I}}").json()\n\n\ndef a():\n    return P["fee"]\n'
    assert outcome(text, [move("fee", "x")], "openapi")[0] == [EDITED]
    changed = text + '\n\ndef b():\n    P["fee"] = 0\n'
    assert outcome(changed, [move("fee", "x")], "openapi") == ([], changed)
    assert guarded(changed, move("fee", "x")) == ["conditions_not_met"] * 2


def test_a_longer_old_path(store) -> None:
    change = move("rate.left", "remaining")
    assert outcome(read('return p["rate"]["left"]'), [change], "openapi")[1] == read('return p["remaining"]')
    assert outcome(read('return p.get("rate")["left"]'), [change], "openapi")[0] == ["ambiguous_value"]


@pytest.mark.parametrize(
    "use",
    [
        "return p[key]",
        'p = {"fee": 1}\n    if key:\n        p = {}\n    return p["fee"]',
        'if key:\n        p = {"fee": 1}\n    return p["fee"]',
        'a = p\n    b = a\n    return b["fee"]',
    ],
)
def test_uncertain_reads_are_never_exact(store, use: str) -> None:
    report = scan.scan(snapshot({"a.py": read(use)}), release("openapi", [move("fee", "a")]))
    assert "exact" not in {site.confidence for site in report.sites}


# --- set_version_pin ---

PIN = header_pin("Acme-Version", "2026-01-15", "2026-10-01")


@pytest.mark.parametrize(
    ("setup", "headers", "codes"),
    [
        ("", "{'acme-version': '2026-01-15'}", [EDITED]),
        ("V = '2026-01-15'", "{'Acme-Version': V}", [EDITED]),
        ("H = {'Acme-Version': '2026-01-15'}", "{**H, 'a': 'b'}", [EDITED]),
        ("V = '2026-01-15'\nprint(V)", "{'Acme-Version': V}", ["ambiguous_value"]),
        ("V = '2026-01-15'\n__all__ = ['V']", "{'Acme-Version': V}", ["ambiguous_value"]),
        ("", "{'Acme-Version': '2026-' '01-15'}", ["ambiguous_value"]),
        ("", "{'Acme-Version': r'2026-01-15'}", ["unsupported_syntax"]),
        ("import os\nV = os.getenv('V', '2026-01-15')", "{'Acme-Version': V}", []),
        ("", "{'Acme-Version': '2020-01-01'}", []),
    ],
)
def test_set_version_pin(store, setup: str, headers: str, codes: list[str]) -> None:
    text = f"import requests\n{setup}\nrequests.get('{API}/payments', headers={headers})\n"
    got, after = outcome(text, [PIN], "openapi")
    assert got == codes
    assert after == (text.replace("2026-01-15", "2026-10-01") if codes == [EDITED] else text)


def test_a_version_constant_used_by_another_file_stays(store) -> None:
    files = {
        "a.py": (
            f"import requests\n\nV = '2026-01-15'\nrequests.get('{API}/x', headers={{'Acme-Version': V}})\n"
        ),
        "b.py": "from a import V\n\nprint(V)\n",
    }
    assert outcome(files, [PIN], "openapi") == (["ambiguous_value"], files["a.py"])


def test_sdk_pins(store) -> None:
    def pin(kind: str, name: str) -> SetVersionPin:
        return SetVersionPin(pin=kind, name=name, from_values=("1",), to_value="2")  # type: ignore[arg-type]

    option = symbol("acme", "Client", ["acme:Client"], pin("client_option", "version"), "class")
    attribute = symbol(
        "acme", "api_version", ["acme:api_version"], pin("module_attribute", "api_version"), "attribute"
    )
    text = (
        'import acme\n\nacme.api_version = "1"\nacme.Client(version="1")\nacme.Other(version="1")\nx = "1"\n'
    )
    codes, after = outcome(text, [option, attribute], "python_sdk")
    assert codes == [EDITED]
    assert after == text.replace('api_version = "1"', 'api_version = "2"').replace(
        'Client(version="1")', 'Client(version="2")'
    )


# --- The entry point ---


def one_site(rel: Release, files: dict[str, str]):
    snap = snapshot(files)
    return snap, scan.scan(snap, rel).sites[0]


def test_codemod_edits_only_exact_sites_of_a_known_change(store) -> None:
    rel = release("openapi", [SOURCE, http("request.field_removed", "POST", "/payments", "/source")])
    snap, site = one_site(rel, {"a.py": post('json={"source": source}')})
    change = next(item for item in rel.changes if item.id == site.change_id)
    weak = fix.codemod(snap, site.model_copy(update={"confidence": "probable"}), change)
    assert isinstance(weak, Abstention) and weak.code == "low_confidence"
    other = next(item for item in rel.changes if item.id != change.id)
    with pytest.raises(ScanError):
        fix.codemod(snap, site, other)
    plain = fix.codemod(snap, site.model_copy(update={"change_id": rel.changes[1].id}), rel.changes[1])
    assert isinstance(plain, Abstention) and plain.code == "no_replacement"


@pytest.mark.parametrize("surface", ["openapi", "python_sdk"])
def test_an_edit_outside_the_window_is_refused(store, surface: str) -> None:
    rel = release(surface, [SOURCE if surface == "openapi" else OLD])
    text = post('json={"source": source}') if surface == "openapi" else "import acme\nx = acme.Old\n"
    snap, site = one_site(rel, {"a.py": text})
    narrow = site.model_copy(
        update={"window": site.window.model_copy(update={"start_byte": site.end_byte - 1})}
    )
    result = fix.codemod(snap, narrow, rel.changes[0])
    assert isinstance(result, Abstention) and result.code == "conditions_not_met"


@pytest.mark.parametrize("bom", ["", "\ufeff"])
@pytest.mark.parametrize("ending", ["\n", "\r\n"])
def test_untouched_bytes_never_change(store, bom: str, ending: str) -> None:
    text = (
        f'# é 😀 naïve\nimport requests\n\n\ndef f(i, source):\n\tnote = "日本 😀"  \n'
        f'\trequests.post("{API}/payments", json={{"é": note, "source": source}})\n'
        f'\treturn requests.get(f"{API}/payments/{{i}}").json()["fee"]  # 😀\n\n\n\n# end'
    )
    before = bom + text.replace("\n", ending)
    codes, after = outcome(before, [SOURCE, move("fee", "charges", "fee")], "openapi")
    assert codes == [EDITED]
    assert after == before.replace('"source": source', '"method": source').replace(
        '["fee"]', '["charges"]["fee"]'
    )


FRESH = f'requests.get(f"{API}/payments/{{i}}").json()'


@pytest.mark.parametrize(
    ("lines", "elsewhere", "code"),
    [
        ([f'return {FRESH}["fee"]'], f'p = {FRESH}\n    return p.get("fee"), "fee" in p', EDITED),
        ([f'if "fee" in {FRESH}:', f'    return {FRESH}["fee"]'], "pass", "conditions_not_met"),
        ([f"p = {FRESH}", 'if "fee" in p:', f'    return {FRESH}["fee"]'], "pass", "conditions_not_met"),
    ],
)
def test_an_inline_response_belongs_to_its_function(
    store, lines: list[str], elsewhere: str, code: str
) -> None:
    body = "\n    ".join(lines)
    text = f"import requests\n\n\ndef f(i):\n    {body}\n\n\ndef g(i):\n    {elsewhere}\n"
    rel = release("openapi", [move("fee", "charges", "fee")])
    snap = snapshot({"a.py": text})
    line = 4 + len(lines)
    site = next(item for item in scan.scan(snap, rel).sites if item.line == line)
    result = fix.codemod(snap, site, rel.changes[0])
    assert (result.code if isinstance(result, Abstention) else EDITED) == code
