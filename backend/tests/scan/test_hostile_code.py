"""Repository text that would stop the scan, or hide a site behind another value."""

import time
from collections.abc import Iterator

import pytest

from sma import scan
from sma.contracts import RenameSymbol, ScanReport
from sma.scan import files as scan_files
from sma.scan.pysource import PySource, Unreadable
from sma.scan.versions import _package_json, _yarn_lock
from tests.scan.builders import API, http, release, snapshot, symbol

pytestmark = pytest.mark.usefixtures("store")
REFUND = http("response.field_removed", "GET", "/payments/{id}/refund", "/fee")
DELETE = symbol("acme.files", "Files.delete", ["acme:Client().files.delete"], RenameSymbol(new_name="remove"))
USES = f"# {API}\nimport requests\n"
CALL = f'requests.get("{API}/payments/1/refund").json()["fee"]\n'


@pytest.fixture(autouse=True)
def is_quick() -> Iterator[None]:
    start = time.monotonic()
    yield
    assert time.monotonic() - start < 10, "too slow"


def scanned(files: dict[str, str]) -> ScanReport:
    return scan.scan(snapshot(files), release("openapi", [REFUND]))


def confidences(body: str) -> list[str]:
    text = f"import acme, other\ndef f(flag, i):\n    {body}\n"
    report = scan.scan(snapshot({"a.py": text}), release("python_sdk", [DELETE]))
    return [site.confidence for site in report.sites]


@pytest.mark.parametrize(
    "body",
    [
        "c = other.Store(); ok = flag and (c := acme.Client()); c.files.delete(i)",
        "c = acme.Client(); ok = flag and (c := other.Store()); c.files.delete(i)",
        "c = other.Store()\n    if flag: c = acme.Client()\n    c.files.delete(i)",
        "c = other.Store() if flag else acme.Client(); c.files.delete(i)",
        "c = flag and other.Store() or acme.Client(); c.files.delete(i)",
    ],
)
def test_a_client_that_is_sometimes_the_changed_one_is_probable(body: str) -> None:
    assert confidences(body) == ["probable"]


def test_a_client_that_is_never_or_always_the_changed_one() -> None:
    assert confidences("c = other.Store(); c.files.delete(i)") == []
    assert confidences("c = acme.Client(); c.files.delete(i)") == ["exact"]


def test_a_url_that_is_sometimes_the_changed_one_is_probable() -> None:
    body = f'u = "https://o.example/x"; ok = flag and (u := "{API}/payments/1/refund")'
    report = scanned(
        {"a.py": f'import requests\ndef f(flag):\n    {body}\n    return requests.get(u).json()["fee"]\n'}
    )
    assert [site.confidence for site in report.sites] == ["probable"]


@pytest.mark.parametrize(
    "files",
    [
        {"a.py": "from b import X\nrequests.get(X)\n", "b.py": "from a import X\n"},
        {"a.py": "from b import *\nrequests.get(X)\nX.y()\n", "b.py": "from a import *\n"},
        {"a.py": "class A(B): pass\nclass B(A): pass\nrequests.get(A().url)\nA.x()\n"},
        {
            "a.py": "from b import B\nclass A(B):\n    def f(self):\n        requests.get(self.url)\n",
            "b.py": "from a import A\nclass B(A): pass\n",
        },
        {"a.py": "def f():\n    global x\n    x = x\nrequests.get(x)\n"},
    ],
    ids=["import", "star", "class", "class in two files", "name"],
)
def test_code_that_leads_back_to_itself_ends(files: dict[str, str]) -> None:
    report = scanned({path: USES + text + CALL for path, text in files.items()})
    assert len(report.sites) == len(files) and report.complete


def test_constants_made_of_each_other_do_not_grow() -> None:
    text = 'A0 = "aaaaaaaaaa"\n' + "".join(f"A{i + 1} = {'+'.join([f'A{i}'] * 10)}\n" for i in range(11))
    many = f'B0 = "{API}/payments/1/refund"\n'
    many += "".join(f"if A0:\n    B{i + 1} = B{i}\n" * 30 for i in range(4))
    report = scanned({"a.py": USES + text + many + f"requests.get(A11)\nrequests.get(B4)\n{CALL}"})
    assert report.sites[-1].confidence == "exact"


@pytest.mark.parametrize(
    "code",
    [
        "import " + ".".join(["a"] * 20_000),
        "from " + ".".join(["a"] * 20_000) + " import b",
        "x = " + " and ".join(["a"] * 20_000),
        "x = " + " or ".join(["a"] * 20_000),
        "x = [a " + "for a in b " * 5_000 + "]",
    ],
    ids=["import", "from", "and", "or", "for"],
)
def test_code_that_is_deep_without_brackets_is_refused(code: str) -> None:
    """These crashed the whole process, so a failure here ends the test run."""
    with pytest.raises(Unreadable):
        PySource("a.py", code.encode() + b"\n")


def test_the_chosen_files_together_have_a_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(scan_files, "MAX_PYTHON_SIZE", 500)
    report = scanned({"small.py": USES + CALL, "big.py": USES + "f(a)\n" * 200, "z.py": USES + CALL})
    assert [(item.path, item.code) for item in report.skipped] == [("big.py", "limit_reached")]
    assert not report.complete and {site.path for site in report.sites} == {"small.py", "z.py"}


def test_imports_after_a_comment_in_brackets_are_seen() -> None:
    names = scan_files._python_imports("a.py", b"from pay import (\n    a,  # one (1)\n    b,\n)\n")
    assert {"pay.a", "pay.b"} <= names
    scan_files._python_imports("a.py", b"from a import (\n" * 20_000)


def test_lock_files_are_read_in_linear_time() -> None:
    lock = b'"acme@^1.0.0", acme@^1.1.0:\n  version "1.2.3"\n  resolved "x"\n\nother@1:\n  version "9.9.9"\n'
    assert [item and item.value for item in _yarn_lock(lock, "acme")] == ["1.2.3"]
    assert list(_yarn_lock(b"acme@1:\n" * 3, "acme")) == [None] * 3
    list(_yarn_lock(b"acme@1:\n" + b"  a\n" * 100_000, "acme"))
    spaces = b'{"dependencies": {"acme": "^1.0.0' + b" " * 200_000 + b'x"}}'
    assert list(_package_json(spaces, "acme")) == [None]
