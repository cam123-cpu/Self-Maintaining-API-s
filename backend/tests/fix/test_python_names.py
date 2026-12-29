"""Renames and clients: every form in which a name can be read, bound again or passed on."""

import pytest

from sma import scan
from sma.contracts import OldArg, PassArg, RenameSymbol, RewriteArgs
from tests.fix.test_python_codemods import EDITED, OLD, outcome
from tests.scan.builders import apply, fix_exact, release, snapshot, symbol
from tests.scan.test_scan import DELETE, found

RUN = symbol("acme.legacy", "legacy", ["acme:legacy"], RenameSymbol(new_name="classic"), "namespace")


def fixed(files: dict[str, str], change: dict) -> tuple[dict[str, str], list[str]]:
    snap, rel = snapshot(files), release("python_sdk", [change])
    edits, abstentions = fix_exact(snap, rel)
    return apply(files, edits), [item.code for item in abstentions]


@pytest.mark.parametrize(
    "use",
    [
        "def make(kind=Old):\n    return kind()",
        "def make(a, *, kind=Old):\n    return kind()",
        "make = lambda kind=Old: kind()",
        "def make(Old=Old):\n    return 1",
        "class Mine(Old, metaclass=Old):\n    kind = Old",
        "def make(x):\n    match x:\n        case Old():\n            return 1",
        "@Old\ndef make(): ...",
        "make = [Old for x in (Old,) if Old]",
    ],
)
def test_every_read_of_an_imported_name_changes(store, use: str) -> None:
    text = f"from acme import Old\n\n{use}\n"
    codes, after = outcome(text, [OLD], "python_sdk")
    assert set(codes) == {EDITED}
    expected = text.replace("Old", "New").replace("make(New=New)", "make(Old=New)")
    assert after == expected


@pytest.mark.parametrize(
    "use",
    [
        "def make(x):\n    match x:\n        case {'kind': Old}:\n            return Old",
        "def make(x):\n    match x:\n        case [1, *Old]:\n            return Old",
        "def make(x):\n    match x:\n        case {'a': 1, **Old}:\n            return Old",
        "def make(x):\n    match x:\n        case int() as Old:\n            return Old",
    ],
)
def test_a_name_that_a_match_pattern_binds_stays(store, use: str) -> None:
    text = f"from acme import Old\n\nx = Old()\n\n\n{use}\n"
    codes, after = outcome(text, [OLD], "python_sdk")
    assert after == text
    assert EDITED not in codes and codes


def test_a_client_that_a_match_pattern_binds_is_not_the_outer_one(store) -> None:
    text = (
        "import acme\n\n\nclient = acme.Client()\n\n\ndef f(x):\n    match x:\n        case {pattern}:\n"
        "            client.files.remove(1)\n\n\ndef g():\n    client.files.remove(2)\n"
    )
    for pattern in (
        "{'store': client}",
        "(client, i)",
        "[1, *client]",
        "{'a': 1, **client}",
        "str() as client",
    ):
        got = found({"a.py": text.replace("{pattern}", pattern)}, [DELETE])
        assert [sure for _, _, sure in got] == ["probable", "exact"], pattern


@pytest.mark.parametrize(
    ("compat", "use"),
    [
        ("from acme import Old\n", "import compat\n\nx = compat.Old()\n"),
        ("from acme import Old\n", "import compat as c\n\nx = c.Old()\n"),
        ("import acme\n\nOld = acme.Old\n", "import compat as c\n\nx = c.Old()\n"),
        (
            "import acme\n\n\nclass Kinds:\n    Old = acme.Old\n",
            "from compat import Kinds\n\nx = Kinds.Old()\n",
        ),
        ("import acme\n\n\nclass Kinds:\n    Old = acme.Old\n", "import compat\n\nx = compat.Kinds().Old\n"),
    ],
)
def test_a_local_module_or_class_keeps_the_name_it_gives(store, compat: str, use: str) -> None:
    after, codes = fixed({"compat.py": compat, "a.py": use}, OLD)
    assert after["a.py"] == use
    # The definition may change as long as it still gives the old name.
    assert after["compat.py"] in (compat, compat.replace("acme.Old", "acme.New"))
    if "class" not in compat:
        assert "public_reexport" in codes


def test_a_submodule_of_the_shop_that_passes_the_name_on(store) -> None:
    files = {
        "shop/__init__.py": "",
        "shop/sdk.py": "try:\n    from acme import Old\nexcept ImportError:\n    Old = None\n",
        "a.py": "from shop import (\n    sdk as s,\n)\n\nx = s.Old()\n",
    }
    after, codes = fixed(files, OLD)
    assert after == files
    assert "public_reexport" in codes


def test_an_attribute_that_holds_the_old_method_keeps_its_name(store) -> None:
    text = (
        "import acme\n\n\nclass Store:\n    def __init__(self):\n"
        "        self.remove = acme.Client().files.remove\n"
        "\n    def f(self):\n        self.remove(1)\n"
    )
    codes, after = outcome(text, [DELETE], "python_sdk")
    assert codes == [EDITED]
    assert after == text.replace("files.remove", "files.delete")


def test_a_star_import_that_passes_the_name_on_is_reported(store) -> None:
    files = {"compat.py": "from acme import *\n", "a.py": "import compat\n\nx = compat.Old()\n"}
    assert ("a.py", "Old", "probable") in found(files, [OLD])


@pytest.mark.parametrize(
    "text",
    [
        "import acme.legacy\n\nacme.legacy.run()\n",
        "from acme.legacy import run\n\nrun()\n",
        "from acme import legacy as old\n\nold.run()\n",
        "from acme.legacy.tools import run\n\nrun()\n",
        "import acme.legacy.tools as t\n\nt.run()\n",
    ],
)
def test_the_module_path_of_an_import_changes_too(store, text: str) -> None:
    after, codes = fixed({"a.py": text}, RUN)
    assert codes == []
    assert after["a.py"] == text.replace("legacy", "classic")


def test_a_local_package_of_the_same_name_is_not_the_sdk(store) -> None:
    files = {"acme/__init__.py": "", "acme/legacy.py": "def run(): ...\n", "a.py": "import acme.legacy\n"}
    assert scan.scan(snapshot(files), release("python_sdk", [RUN])).sites == ()


# --- Clients in attributes ---

CLIENT = "import acme\n\n\nclass LocalDisk: ...\n\n\nclass S:\n    def __init__(self):\n        {init}\n\n"
USE = "    def f(self, x):\n        self.c.files.remove(x)\n"


@pytest.mark.parametrize(
    ("init", "after"),
    [
        ("self.c, self.d = pair()", ""),
        ("self.c = acme.Client(); self.c, self.d = pair()", ""),
        ("self.c = acme.Client()\n        with pair() as self.c: pass", ""),
        ("self.c = acme.Client()\n        for self.c in pair(): pass", ""),
        ("self.c = acme.Client()\n        self.c += 1", ""),
        ("self.c = acme.Client()\n        setattr(self, 'c', pair())", ""),
        ("self.c = acme.Client()\n        def later():\n            self.c = LocalDisk()", ""),
        ("self.c = acme.Client()", "\n\ns = S()\ns.c = LocalDisk()\n"),
        ("self.c = acme.Client()", "\n\ndef patch(s):\n    s.c = LocalDisk()\n"),
        ("self.c = acme.Client()", "\n\nclass L(S):\n    c = LocalDisk()\n"),
        (
            "self.c = acme.Client()",
            "\n\nclass L(S):\n    def __init__(self):\n        self.c = LocalDisk()\n",
        ),
    ],
)
def test_an_attribute_with_a_second_value_is_never_exact(store, init: str, after: str) -> None:
    text = CLIENT.format(init=init) + USE + after
    assert [sure for _, _, sure in found({"a.py": text}, [DELETE])] == ["probable"]


@pytest.mark.parametrize(
    ("path", "after"),
    [
        ("a.py", ""),
        ("a.py", "\n\ns = S()\ns.c = acme.Client()\n"),
        ("a.py", "\n\nclass L(S):\n    d = LocalDisk()\n"),
        ("tests/test_a.py", "from a import S, LocalDisk\n\n\ns = S()\ns.c = LocalDisk()\n"),
    ],
)
def test_the_same_client_again_or_a_fake_in_a_test_changes_nothing(store, path: str, after: str) -> None:
    text = CLIENT.format(init="self.c = acme.Client()") + USE
    files = {"a.py": text + after} if path == "a.py" else {"a.py": text, path: after}
    assert found(files, [DELETE]) == [("a.py", "remove", "exact")]


@pytest.mark.parametrize(
    "line",
    [
        "ok = flag and (c := acme.Client())",
        "ok = 1 if flag else (c := acme.Client())",
        "ok = [c := acme.Client() for _ in flag]",
        "ok = 1 < flag < (c := acme.Client())",
    ],
)
def test_a_walrus_that_may_not_run_does_not_hide_the_earlier_value(store, line: str) -> None:
    text = f"import acme\n\n\ndef f(flag, other):\n    c = other\n    {line}\n    c.files.remove(1)\n"
    assert [sure for _, _, sure in found({"a.py": text}, [DELETE])] == ["probable"]
    sure = text.replace(line, "ok = (c := acme.Client()) and flag")
    assert [item[2] for item in found({"a.py": sure}, [DELETE])] == ["exact"]


# --- rewrite_args ---


@pytest.mark.parametrize(
    ("argument", "keyword", "code"),
    [
        ("x for x in y", "ids", "unsupported_syntax"),
        ("z := 1", "ids", "unsupported_syntax"),
        ("[x for x in y]", "ids", EDITED),
    ],
)
def test_a_bare_argument_that_cannot_get_a_name(store, argument: str, keyword: str, code: str) -> None:
    rule = RewriteArgs(
        old_args=(OldArg(ref="ids", position=0),), new_args=(PassArg(ref="ids", keyword=keyword),)
    )
    change = symbol("acme", "send", ["acme:send"], rule, "function")
    text = f"from acme import send\n\nsend({argument})\n"
    codes, after = outcome(text, [change], "python_sdk")
    assert codes == [code]
    compile(after, "a.py", "exec")
