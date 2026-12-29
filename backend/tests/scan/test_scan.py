"""Scan behaviour outside the ten cases: gaps, uncertain sites, import graph, versions."""

import json
from typing import Any

import pytest

from sma import scan
from sma.contracts import MoveResponseField, RenameRequestField, RenameSymbol, SkippedFile
from sma.scan import files as selection
from tests.scan.builders import API, header_pin, http, release, snapshot, spec, symbol, text_at

DELETE = symbol("acme", "Files.remove", ["acme:Client().files.remove"], RenameSymbol(new_name="delete"))
FEE = http(
    "response.field_removed",
    "GET",
    "/payments/{id}",
    "/fee",
    MoveResponseField(from_path=("fee",), to_path=("cost",)),
)
SOURCE = http(
    "request.field_renamed",
    "POST",
    "/payments",
    "/source",
    RenameRequestField(old_name="source", new_name="method"),
)


def found(files: dict[str, Any], changes: list[dict[str, Any]], surface: str = "python_sdk", **options: Any):
    report = scan.scan(snapshot(files), release(surface, changes, **options))
    return [(site.path, text_at(files, site), site.confidence) for site in report.sites]


def test_clients_are_followed_across_files_and_factories(store) -> None:
    files = {
        "app/__init__.py": "",
        "app/clients.py": (
            "import acme\n"
            "\n"
            "_client = None\n"
            "\n"
            "\n"
            "def get():\n"
            "    global _client\n"
            "    if _client is None:\n"
            "        _client = acme.Client()\n"
            "    return _client\n"
            "\n"
            "\n"
            "shared = acme.Client()\n"
        ),
        "app/a.py": "from .clients import shared\n\n\ndef f():\n    shared.files.remove(1)\n",
        "app/b.py": "from app import clients\n\n\ndef f():\n    clients.get().files.remove(1)\n",
        "app/c.py": (
            "from app.clients import get\n"
            "\n"
            "\n"
            "class S:\n"
            "    @property\n"
            "    def files(self):\n"
            "        return get().files\n"
            "\n"
            "    def f(self):\n"
            "        self.files.remove(1)\n"
        ),
    }
    assert [(path, sure) for path, _, sure in found(files, [DELETE])] == [
        ("app/a.py", "exact"),
        ("app/b.py", "exact"),
        ("app/c.py", "probable"),  # three steps from the constructor
    ]


def test_uncertain_receivers(store) -> None:
    files = {
        "param.py": "import acme\n\n\ndef f(client):\n    client.files.remove(1)\n",
        "either.py": (
            "import acme\n"
            "\n"
            "\n"
            "def f(x, other):\n"
            "    c = acme.Client() if x else other\n"
            "    c.files.remove(1)\n"
        ),
        "far.py": "def f(client):\n    client.files.remove(1)\n",
        "sub.py": (
            "import acme\n\n\nclass Mine(acme.Client):\n    def f(self):\n        self.files.remove(1)\n"
        ),
        "text.py": "import acme\n\nx = acme.Client().files.keep\nlist.remove(1)\n[].remove(1)\nremove = 1\n",
    }
    got = found(files, [DELETE])
    assert [(path, sure) for path, _, sure in got if path != "far.py"] == [
        ("either.py", "probable"),
        ("param.py", "probable"),
        ("sub.py", "exact"),
    ]
    assert {text for _, text, _ in got} == {"remove"}


def test_reassigned_variables_use_the_nearest_assignment(store) -> None:
    text = (
        f"import requests\n\n\ndef f(i):\n"
        f'    r = requests.get(f"{API}/payments/{{i}}").json()\n    a = r["fee"]\n'
        f'    r = requests.get("https://other.example/x").json()\n    b = r["fee"]\n    return a, b\n'
    )
    sites = scan.scan(snapshot({"a.py": text}), release("openapi", [FEE])).sites
    assert [(site.line, site.confidence) for site in sites] == [(6, "exact")]


def test_a_loop_can_carry_another_value_back(store) -> None:
    text = (
        f"import requests\n\n\ndef f(i, xs):\n"
        f'    r = requests.get(f"{API}/payments/{{i}}").json()\n    for x in xs:\n'
        f'        print(r["fee"])\n        r = x.json()\n'
    )
    assert [item[2] for item in found({"a.py": text}, [FEE], "openapi")] == ["probable"]


def test_http_gaps_are_reported_as_possible(store) -> None:
    files = {
        "a.py": (
            f'import requests\n\n\ndef load(i):\n    return requests.get(f"{API}/payments/{{i}}").json()\n'
        ),
        "b.py": (
            "from a import load\n"
            "\n"
            "\n"
            "def total(p):\n"
            '    return p["fee"]\n'
            "\n"
            "\n"
            "def row(p):\n"
            '    return p["x"]["fee"]\n'
        ),
        "c.py": (
            "import os\n"
            "import requests\n"
            "\n"
            'BASE = os.environ["URL"]\n'
            "\n"
            "\n"
            "def pay(s, api):\n"
            '    requests.post(f"{BASE}/v1/payments", json={"source": s})\n'
            '    api.send("POST", "/payments")\n'
            '    api.send("DELETE", "/payments")\n'
        ),
    }
    got = found(files, [FEE, SOURCE], "openapi")
    assert [(path, sure) for path, _, sure in got] == [
        ("b.py", "possible"),
        ("c.py", "possible"),
        ("c.py", "possible"),
    ]
    assert got[0][1] == 'p["fee"]'
    # The same code in a repository that never names the host is somebody else's API.
    assert found({"c.py": files["c.py"]}, [SOURCE], "openapi") == []


def test_a_default_url_is_probable(store) -> None:
    text = (
        "import os\n"
        "import requests\n"
        "\n"
        f'requests.post(os.getenv("U", "{API}") + "/payments", json={{"source": 1}})\n'
    )
    assert [item[2] for item in found({"a.py": text}, [SOURCE], "openapi")] == ["probable"]


def test_the_old_api_decides_between_similar_paths(store) -> None:
    change = http("operation.removed", "GET", "/users/{id}", None)
    old = spec({"/users/{id}": {"get": {}}, "/users/me": {"get": {}}, "/users/{id}/{part}": {"get": {}}})
    text = f'import requests\n\nrequests.get("{API}/users/me")\nrequests.get("{API}/users/7")\n'
    got = found({"a.py": text}, [change], "openapi", old=old)
    assert [item[1] for item in got] == [f'requests.get("{API}/users/7")']


def test_required_fields(store) -> None:
    change = http("request.field_required", "POST", "/payouts", "/text", replacement=None)
    lines = ['json={"a": 1}', 'json={"text": 1}', "json=body", 'json={"a": 1, **body}']
    text = "import requests\n\nbody = make()\n" + "".join(
        f'requests.post("{API}/payouts", {line})\n' for line in lines
    )
    sites = scan.scan(snapshot({"a.py": text}), release("openapi", [change])).sites
    assert [(site.line, site.confidence) for site in sites] == [
        (4, "exact"),
        (6, "probable"),
        (7, "probable"),
    ]


def test_unreadable_files_make_the_scan_incomplete(store) -> None:
    files = {
        "ok.py": "import acme\n\nacme.Client().files.remove(1)\n",
        "old.py": "import acme\nprint acme\n",
        "raw.py": b"import acme\nx = '\xff'\n",
        "latin.py": b"# -*- coding: latin-1 -*-\nimport acme\n",
        "unrelated.py": "print 'python 2'\n",
    }
    skipped = [
        SkippedFile(path="big.py", code="too_large", detail="d"),
        SkippedFile(path="big.csv", code="too_large", detail="d"),
        SkippedFile(path="vendor/x.py", code="vendored", detail="d"),
    ]
    report = scan.scan(snapshot(files, skipped), release("python_sdk", [DELETE]))
    assert not report.complete
    assert [(item.path, item.code) for item in report.skipped] == [
        ("big.py", "too_large"),
        ("latin.py", "not_utf8"),
        ("old.py", "parse_error"),
        ("raw.py", "not_utf8"),
    ]
    assert [site.path for site in report.sites] == ["ok.py"]


@pytest.mark.parametrize(
    "deep",
    [
        "-" * 5000 + "1",
        "+".join("1" * 5000),
        "[" * 199 + "]" * 199,
        "a" + ".b()" * 5000,
        "(" * 9000 + ")" * 9000,
    ],
)
def test_very_deep_code_is_skipped_and_never_ends_the_process(store, deep: str) -> None:
    files = {"deep.py": f"import acme\nx = {deep}\n", "ok.py": "import acme\nacme.Client().files.remove(1)\n"}
    report = scan.scan(snapshot(files), release("python_sdk", [DELETE]))
    assert [site.path for site in report.sites] == ["ok.py"]
    assert [(item.path, item.code) for item in report.skipped] == [("deep.py", "parse_error")]


@pytest.mark.parametrize(
    "deep", ["-" * 190 + "1", "+".join("1" * 190), "[" * 90 + "]" * 90, "a" + ".b()" * 90]
)
def test_code_just_under_the_limit_is_scanned(store, deep: str) -> None:
    text = f"import acme\nx = {deep}\nacme.Client().files.remove({deep})\n"
    report = scan.scan(snapshot({"a.py": text}), release("python_sdk", [DELETE]))
    assert report.complete and [site.confidence for site in report.sites] == ["exact"]


def test_too_many_files_are_listed(store, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(selection, "MAX_FILES", 1)
    files = {name: "import acme\nacme.Client().files.remove(1)\n" for name in ("a.py", "b.py")}
    report = scan.scan(snapshot(files), release("python_sdk", [DELETE]))
    assert [(item.path, item.code) for item in report.skipped] == [("b.py", "limit_reached")]


def test_no_provider_means_a_complete_empty_scan(store) -> None:
    report = scan.scan(snapshot({"a.py": "print(1)\n", "b.ts": "let a = 1;\n"}), release("openapi", [FEE]))
    assert (report.complete, report.sites, report.detected_version) == (True, (), None)


# --- Versions ---


@pytest.mark.parametrize(
    ("surface", "files", "expected"),
    [
        (
            "python_sdk",
            {"requirements.txt": "acme-pay[x]==1.2.3 ; python_version>'3'\nother==9\n"},
            ("1.2.3", "manifest"),
        ),
        (
            "python_sdk",
            {"requirements.txt": "Acme_Pay==1.2.3 \\\n    --hash=sha256:0\n"},
            ("1.2.3", "manifest"),
        ),
        ("python_sdk", {"requirements.txt": "acme-pay>=1.2,<2\n"}, ("1.2", "manifest")),
        ("python_sdk", {"requirements.txt": "acme-pay>=1.2\n"}, None),
        ("python_sdk", {"requirements.txt": "acme-pay\n"}, None),
        (
            "python_sdk",
            {"requirements.txt": "acme-pay==1.0\n", "requirements-dev.txt": "acme-pay==2.0\n"},
            None,
        ),
        (
            "python_sdk",
            {"pyproject.toml": '[project]\ndependencies = ["acme-pay~=1.4"]\n'},
            ("1.4", "manifest"),
        ),
        (
            "python_sdk",
            {"pyproject.toml": '[tool.poetry.dependencies]\nacme-pay = "^1.4"\n'},
            ("1.4", "manifest"),
        ),
        (
            "python_sdk",
            {
                "uv.lock": '[[package]]\nname = "acme-pay"\nversion = "1.5"\n',
                "requirements.txt": "acme-pay>=1\n",
            },
            ("1.5", "lockfile"),
        ),
        ("python_sdk", {"pyproject.toml": "not toml ["}, None),
        ("ts_sdk", {"package.json": '{"dependencies": {"acme-pay": "^4.2.0"}}'}, ("4.2.0", "manifest")),
        ("ts_sdk", {"package.json": '{"dependencies": {"acme-pay": "latest"}}'}, None),
        (
            "ts_sdk",
            {
                "package.json": '{"dependencies": {"acme-pay": "^4.2.0"}}',
                "package-lock.json": json.dumps(
                    {"packages": {"node_modules/acme-pay": {"version": "4.9.1"}}}
                ),
            },
            ("4.9.1", "lockfile"),
        ),
        (
            "ts_sdk",
            {"yarn.lock": 'acme-pay@^4.0.0:\n  version "4.3.0"\n  resolved "x"\n'},
            ("4.3.0", "lockfile"),
        ),
        (
            "ts_sdk",
            {"pnpm-lock.yaml": "packages:\n\n  acme-pay@4.4.0:\n    resolution: {}\n"},
            ("4.4.0", "lockfile"),
        ),
    ],
)
def test_detected_version(
    store, surface: str, files: dict[str, str], expected: tuple[str, str] | None
) -> None:
    change = symbol("acme", "Old", ["acme:Old"], RenameSymbol(new_name="New"), "class")
    version = scan.scan(snapshot(files), release(surface, [change], "acme-pay")).detected_version
    assert (version and (version.value, version.source)) == expected


def test_header_pins_give_the_api_version(store) -> None:
    def version(*values: str):
        pins = {
            f"{name}.py": f'H = {{"Acme-Version": "{value}"}}\n'
            for name, value in zip("abc", values, strict=False)
        }
        return scan.scan(
            snapshot(pins), release("openapi", [header_pin("Acme-Version", "1", "2")])
        ).detected_version

    assert version("1", "1").value == "1"  # type: ignore[union-attr]
    assert version("9").value == "9"  # type: ignore[union-attr]
    assert version("1", "2") is None


# --- parameters and map values, as the detector names them ---

LIMIT = http("request.field_removed", "GET", "/payments", "query:limit")
TEAM = http("request.field_removed", "GET", "/payments", "header:x-team")
PAGE = http("request.field_required", "GET", "/payments", "query:page")
RATE = http("response.field_removed", "GET", "/rates", "/rates/*/fee")


@pytest.mark.parametrize(
    ("change", "call", "expected"),
    [
        (LIMIT, 'requests.get(f"{API}/payments?limit=3")', ["exact"]),
        (LIMIT, 'requests.get(f"{API}/payments", params={"limit": 3})', ["exact"]),
        (LIMIT, 'requests.get(f"{API}/payments", params={"limit[]": 3})', ["exact"]),
        (LIMIT, 'requests.get(f"{API}/payments", params=given)', ["probable"]),
        (LIMIT, 'requests.get(f"{API}/payments", params={"q": 3}, headers={"limit": "3"})', []),
        (TEAM, 'requests.get(f"{API}/payments", headers={"X-Team": "a"})', ["exact"]),
        (TEAM, 'requests.get(f"{API}/payments", headers={**BASE, "q": "a"})', ["exact"]),
        (TEAM, 'requests.get(f"{API}/payments", headers=given)', ["probable"]),
        (TEAM, 'requests.Session().get(f"{API}/payments")', ["probable"]),
        (TEAM, 'requests.get(f"{API}/payments?x-team=a", headers={"X-Other": "a"})', []),
        (PAGE, 'requests.get(f"{API}/payments?limit=3")', ["exact"]),
        (PAGE, 'requests.get(f"{API}/payments?page=3")', []),
        (RATE, 'requests.get(f"{API}/rates").json()["rates"]["usd"]["fee"]', ["exact"]),
        (RATE, 'requests.get(f"{API}/rates").json()["rates"][given]["fee"]', ["exact"]),
        (RATE, 'requests.get(f"{API}/rates").json()["rates"]["usd"]["net"]', []),
        (RATE, 'requests.get(f"{API}/rates").json()["other"]["usd"]["fee"]', []),
        (
            RATE,
            '[r["fee"] for r in requests.get(f"{API}/rates").json()["rates"].values()]',
            ["possible"],
        ),
    ],
)
def test_parameters_and_map_values(store, change: dict[str, Any], call: str, expected: list[str]) -> None:
    text = (
        f'import requests\n\nAPI = "{API}"\nBASE = {{"X-Team": "a"}}\n\n\ndef f(given):\n    return {call}\n'
    )
    assert [sure for _, _, sure in found({"a.py": text}, [change], "openapi")] == expected


def test_a_computed_member_name_is_reported_as_possible(store) -> None:
    text = (
        "import acme\n\nc = acme.Client()\n\n\ndef f(name, other):\n"
        "    getattr(c.files, name)(1)\n    getattr(c.files, 'get')(1)\n    getattr(other, name)(1)\n"
    )
    assert found({"a.py": text}, [DELETE]) == [("a.py", "getattr(c.files, name)", "possible")]


# --- Files we cannot read ---


@pytest.mark.parametrize(
    ("item", "complete"),
    [
        (SkippedFile(path="libs/pay", code="submodule", detail="d"), False),
        (SkippedFile(path="src/shared", code="symlink", detail="d"), False),
        (SkippedFile(path="LONGNA~1", code="unsafe_path", detail="d"), False),
        (SkippedFile(path="docs/README.md", code="symlink", detail="d"), True),
        (SkippedFile(path="LICENSE", code="symlink", detail="d"), True),
        (SkippedFile(path="node_modules", code="vendored", detail="d"), True),
        (SkippedFile(path="Big.PY", code="too_large", detail="d"), False),
        (SkippedFile(path="big.rb", code="too_large", detail="d"), True),  # Ruby cannot use a Python SDK
        (SkippedFile(path="film.mp4", code="too_large", detail="d"), True),
        (SkippedFile(path=".env", code="secret_file", detail="d"), True),
    ],
)
def test_a_folder_that_was_not_read_makes_the_scan_incomplete(store, item: SkippedFile, complete) -> None:
    report = scan.scan(snapshot({"a.py": "import acme\n"}, [item]), release("python_sdk", [DELETE]))
    assert report.complete is complete
    assert [skipped.path for skipped in report.skipped] == ([] if complete else [item.path])


@pytest.mark.parametrize(
    ("path", "complete"), [("a.rb", False), ("Dockerfile", False), ("film.mp4", True), ("data.json", True)]
)
def test_a_large_file_can_hide_a_call_to_an_http_api(store, path: str, complete: bool) -> None:
    item = SkippedFile(path=path, code="too_large", detail="d")
    assert scan.scan(snapshot({"a.py": "x = 1\n"}, [item]), release("openapi", [FEE])).complete is complete


@pytest.mark.parametrize(
    ("surface", "path", "text", "complete"),
    [
        ("openapi", "web/Pay.vue", f"<script>fetch('{API}/payments')</script>", False),
        ("openapi", "notes.ipynb", f'{{"cells": ["requests.get(\\"{API}\\")"]}}', False),
        ("openapi", "bin/pay", f"#!/usr/bin/env python3\nrequests.get('{API}')\n", False),
        ("openapi", "main.go", f'http.Get("{API}/payments")', False),
        # Nothing says what this file is, so the scan may not promise that it is no code.
        ("openapi", "bin/pay", f"see {API}\n", False),
        ("openapi", ".github/workflows/ci.yml", f"run: curl {API}/payments\n", False),
        ("openapi", "package.json", f'{{"scripts": {{"fee": "curl {API}/payments"}}}}', False),
        ("openapi", "config/app.yml", f"address: {API}\n", True),
        ("openapi", "docs/api.md", f"see {API}\n", True),
        ("openapi", "web/Other.vue", "<script>fetch('/payments')</script>", True),
        ("python_sdk", "notes.ipynb", '{"cells": ["import acme"]}', False),
        ("python_sdk", "web/Pay.vue", "import acme", True),
        ("ts_sdk", "web/Pay.vue", "import Acme from 'acme'", False),
        # Media, data and reports hold no code, in whatever size.
        *(
            (("openapi", name, f"{API}\n", True))
            for name in ("a.log", "a.xml", "a.har", "CODEOWNERS", "a.pyi")
        ),
        ("openapi", "docs/api.adoc", f"see {API}\n", True),
        # Code of an SDK's language in a file of another kind.
        ("python_sdk", "templates/pay.py.j2", "{% if x %}\nimport os, acme\n{% endif %}\n", False),
        ("python_sdk", "Dockerfile", "RUN python -c 'from acme import x'\n", False),
        ("python_sdk", "ci.yml", "run: |\n  python - <<EOF\n  import acme.v2\n", False),
        ("python_sdk", "run.sh", "python3 -m acme\n", False),
        ("python_sdk", "run.sh", 'echo "import os\\nimport acme" | python\n', False),
        ("ts_sdk", "package.json", '{"scripts": {"a": "node -e \\"require(\'acme\')\\""}}', False),
        ("ts_sdk", "pay.ts.ejs", 'import { x } from "acme/v2";\n', False),
        ("ts_sdk", "bin/pay", "#!/usr/bin/env zx\nawait load('ac' + 'me'); // acme\n", False),
        ("python_sdk", "bin/pay", "\ufeff#!/usr/bin/env pypy3\nload('acme')\n", False),
        # Only the name of the package.
        ("python_sdk", "Dockerfile", "RUN python -m pip install acme\n", True),
        ("python_sdk", "deploy.sh", "#!/bin/sh\npython -m pytest --cov=acme  # important acme\n", True),
        ("python_sdk", "pay.rb", "acme.pay\n", True),
        ("ts_sdk", "package.json", '{"dependencies": {"acme": "1"}}', True),
        ("ts_sdk", "Makefile", "\tnpm install acme\n", True),
    ],
)
def test_code_in_files_we_do_not_parse_is_listed(store, surface, path, text, complete) -> None:
    change = FEE if surface == "openapi" else DELETE
    report = scan.scan(snapshot({path: text}), release(surface, [change]))
    assert report.complete is complete
    assert [(item.path, item.code) for item in report.skipped] == (
        [] if complete else [(path, "parse_error")]
    )


@pytest.mark.parametrize("coding", ["utf-16", "utf-16-le", "utf-16-be", "utf-32"])
@pytest.mark.parametrize("name", ["a.py", "a.ts", "a.ps1"])
def test_code_in_utf_16_is_read_or_listed(store, coding: str, name: str) -> None:
    text = f'requests.get("{API}/payments").json()["fee"]\n'.encode(coding)
    found = scan.scan(snapshot({name: text}), release("openapi", [FEE]))
    assert found.sites or [item.path for item in found.skipped] == [name]


@pytest.mark.parametrize(("name", "value"), [("MAX_SCRIPT_SIZE", 45), ("MAX_BYTES", 100)])
def test_scripts_are_limited_together(store, monkeypatch: pytest.MonkeyPatch, name: str, value: int) -> None:
    text = f'fetch("{API}/payments");\n'  # about 20 words and symbols, and 45 characters
    monkeypatch.setattr(selection, name, value)
    chosen = selection.select(
        snapshot({f"{name}.ts": text for name in "abc"}), release("openapi", [FEE]), (".ts",)
    )
    assert sorted(chosen.files) == ["a.ts", "b.ts"]
    assert [(item.path, item.code) for item in chosen.skipped] == [("c.ts", "limit_reached")]
