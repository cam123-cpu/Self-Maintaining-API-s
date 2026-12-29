"""Requests, responses and version headers that take a detour before they reach the API."""

from typing import Any

import pytest

from sma import scan
from tests.fix.test_python_codemods import PIN, guarded, move, outcome
from tests.scan.builders import API, http, release, snapshot
from tests.scan.test_scan import DELETE, SOURCE, found

STATUS = move("status", "state", "name")
ONE_READ = (
    f'import requests\n\nAPI = "{API}"\n\n\n'
    'def load(i):\n    return requests.get(f"{API}/payments/{i}")\n'
)
SHOW = "def show(i):\n    p = load(i).json()\n"


def status(use: str, start: str = "") -> list[tuple[str, str, str]]:
    text = (
        f'import requests\n\nAPI = "{API}"\n\n\ndef f(i, given):\n'
        f"    r = requests.get(f'{{API}}/payments/{{i}}')\n    {use}\n"
    )
    return found({"a.py": start + text}, [STATUS], "openapi")


# --- One response, several places ---


@pytest.mark.parametrize(
    "files",
    [
        {
            "api.py": (
                "def fetch(i):\n    body = load(i).json()\n"
                '    body["status"] = body["status"].lower()\n    return body\n'
            ),
            "app.py": 'from api import fetch\n\n\ndef show(i):\n    return fetch(i)["status"]\n',
        },
        {
            "api.py": (
                "def norm(p):\n"
                '    p["status"] = p["status"].lower()\n'
                "\n\ndef show(i):\n    p = load(i).json()\n    norm(p)\n"
                '    return p["status"]\n'
            )
        },
        {"api.py": SHOW + '    unknown(p)\n    return p["status"]\n'},
        {"api.py": SHOW + '    p["state"] = 1\n    return p["status"]\n'},
        {"api.py": SHOW + '    if "status" in p:\n        return p["status"]\n'},
        {"api.py": SHOW + '    if {"status"} <= p.keys():\n        return p["status"]\n'},
    ],
)
def test_a_response_that_is_changed_anywhere_is_not_edited(store, files: dict[str, str]) -> None:
    files = {**files, "api.py": f"{ONE_READ}\n\n{files['api.py']}"}
    report = scan.scan(snapshot(files), release("openapi", [STATUS]))
    sure = [site.confidence for site in report.sites]
    # The response that goes to unknown code is reported as well.
    assert "exact" not in sure and "probable" in sure


def test_a_list_whose_rows_are_rewritten_is_not_edited(store) -> None:
    rows = http("response.field_removed", "GET", "/payments", "/*/status", None)
    rows["transform"] = move("status", "state")["transform"].model_copy(update={"container": ("*",)})
    text = (
        f'import requests\n\nrows = requests.get("{API}/payments").json()\n'
        'for row in rows:\n    row["status"] = row["status"].lower()\n'
        'print([p["status"] for p in rows])\n'
    )
    got = found({"a.py": text}, [rows], "openapi")
    assert len(got) == 3 and {sure for _, _, sure in got} == {"probable"}
    clean = text.replace('row["status"] = row["status"].lower()', 'print(row["status"])')
    assert [sure for _, _, sure in found({"a.py": clean}, [rows], "openapi")] == ["exact"] * 2


@pytest.mark.parametrize(
    "use",
    [
        'print(r.json()); return r.json()["status"]',
        "p = r.json(); log(p['id']); return p['status']",
        "p = r.json(); show(p); return p['status']",
        "p = r.json(); p['seen'] = True; return p['status']",
    ],
)
def test_harmless_uses_of_a_response_leave_it_exact(store, use: str) -> None:
    start = "def show(p):\n    print(p['id'], p.get('name'))\n\n\n"
    assert {sure for _, _, sure in status(use, start)} == {"exact"}


# --- Reads after a detour ---


@pytest.mark.parametrize(
    ("use", "expected"),
    [
        ("p = r.json().copy(); return p['status']", ("p['status']", "exact")),
        ("return sorted(r.json()['x'], key=lambda p: p['status'])", None),
        ("return {**r.json(), 'seen': True}['status']", ("{**r.json(), 'seen': True}['status']", "possible")),
        ("return Payment(**r.json()).status", ("r.json()", "possible")),
        ("return [r.json()][0]['status']", ("[r.json()][0]['status']", "probable")),
        ("return {'p': r.json()}['p']['status']", ("{'p': r.json()}['p']['status']", "probable")),
        ("return given | r.json()", ("r.json()", "possible")),
        ("given['p'] = r.json()", ("r.json()", "possible")),
        ("given.p = r.json()", ("r.json()", "possible")),
        ("match r.json():\n        case {'status': x}:\n            return x", ("r.json()", "possible")),
    ],
)
def test_a_response_that_leaves_the_code_we_follow(store, use: str, expected: tuple[str, str] | None) -> None:
    got = [(text, sure) for _, text, sure in status(use)]
    assert (expected in got) if expected else all(sure != "exact" for _, sure in got)


@pytest.mark.parametrize(
    "use",
    [
        "for i, p in enumerate(rows):\n    print(p['status'])",
        "for p in sorted(rows, key=lambda q: q['id']):\n    print(p['status'])",
        "sorted(rows, key=lambda p: p['status'])",
        "rows.sort(key=lambda p: p['status'])",
        "for p, n in zip(rows, names):\n    print(p['status'])",
        "for p in [q for q in rows if q]:\n    print(p['status'])",
        "for p in [*rows]:\n    print(p['status'])",
        "for p in reversed(list(rows)):\n    print(p['status'])",
        "p = max(rows, key=lambda q: q['id'])\nprint(p['status'])",
        "p = rows[0].copy()\nprint(p['status'])",
    ],
)
def test_elements_are_followed_through_builtins(store, use: str) -> None:
    change = http("response.field_removed", "GET", "/payments", "/*/status")
    text = f'import requests\n\nrows = requests.get("{API}/payments").json()\n{use}\n'
    got = found({"a.py": text}, [change], "openapi")
    assert [sure for _, _, sure in got if sure != "possible"] in (["exact"], ["probable"])


# --- Requests ---


@pytest.mark.parametrize(
    ("use", "expected"),
    [
        ('requests.post(f"{API}/payments", **opts)', "probable"),
        ('requests.post(f"{API}/payments", timeout=3, **opts)', "probable"),
        ('requests.post(*args, json={"source": 1})', "possible"),
        ('requests.post(f"{API}/payments", *args)', "probable"),
        ('session.post(f"{API}/payments", json={"source": 1})', "probable"),
        ('send(f"{API}/payments", {"source": 1})', "possible"),
        ('client._request("POST", "payments", {"source": 1})', "possible"),
        ('session.post(f"{API}/payments", json=body, headers={"a": "b"})', "probable"),
        ('requests.Request("POST", f"{API}/payments", json={"source": 1})', "exact"),
        ('s = aiohttp.ClientSession()\ns.post(f"{API}/payments", json={"source": 1})', "exact"),
        ('url = API\nurl += "/payments"\nrequests.post(url, json={"source": 1})', "probable"),
        ('requests.post(f"{API}/payments{qs}", json={"source": 1})', "probable"),
        ('requests.post(f"{API}/{path}", json={"source": 1})', "possible"),
        ('requests.post(API + path, json={"source": 1})', "possible"),
    ],
)
def test_every_form_of_a_request_is_reported(store, use: str, expected: str) -> None:
    text = f'import aiohttp\nimport requests\n\nAPI = "{API}"\n{use}\n'
    report = scan.scan(snapshot({"a.py": text}), release("openapi", [SOURCE]))
    assert [site.confidence for site in report.sites] == [expected]


@pytest.mark.parametrize(
    "use",
    [
        'requests.post(f"{API}/payments", timeout=3)',
        'requests.post(f"{API}/refunds", **opts)',
        "requests.get(*args)",
        'session.get(f"{API}/payments", json={"source": 1})',
        'session.post(f"{API}/payments", json={"amount": 1})',
        'log.info(f"{API}/payments")',
        'requests.post(f"{API}/refunds/{path}", json={"source": 1})',
        'requests.post(url, json={"amount": 1})',
        'print(f"{API}/payments")',
        'session.post(f"{API}/payments", {"amount": 1}, headers={"a": "b"})',
        'requests.post(f"{API}/payments{qs}", json={"amount": 1}, params={})',
    ],
)
def test_other_requests_are_not_reported(store, use: str) -> None:
    text = f'import requests\n\nAPI = "{API}"\n{use}\n'
    got = [sure for _, _, sure in found({"a.py": text}, [SOURCE], "openapi")]
    # A query string that is not known could hold the field.
    assert got == (["probable"] if "{qs}" in use else [])


def test_a_prepared_request_gives_a_response(store) -> None:
    text = (
        f'import requests\n\ns = requests.Session()\nr = requests.Request("GET", "{API}/payments/1")\n'
        'print(s.send(r.prepare()).json()["status"])\n'
    )
    assert found({"a.py": text}, [STATUS], "openapi") == [
        ("a.py", 's.send(r.prepare()).json()["status"]', "exact")
    ]


def test_the_callers_of_a_wrapper_give_the_path(store) -> None:
    text = (
        f'import requests\n\nAPI = "{API}"\n\n\ndef send(path, body):\n'
        '    return requests.post(f"{API}/{path}", json=body)\n\n\n'
        'send("payments", {"source": 1})\nsend("refunds", {"source": 1})\nsend("payments", {"amount": 1})\n'
    )
    assert found({"a.py": text}, [SOURCE], "openapi") == [
        ("a.py", 'send("payments", {"source": 1})', "probable")
    ]
    hidden = text + 'send(given, {"source": 1})\n'
    assert ("a.py", 'requests.post(f"{API}/{path}", json=body)', "possible") in found(
        {"a.py": hidden}, [SOURCE], "openapi"
    )


# --- SDK clients ---


@pytest.mark.parametrize(
    "use",
    [
        "acme.Client().with_options(timeout=3).files.remove(1)",
        "c = acme.Client.from_env()\nc.files.remove(1)",
        "clients = {'a': acme.Client()}\nclients['a'].files.remove(1)",
        "for c in [acme.Client(), acme.Client()]:\n    c.files.remove(1)",
    ],
)
def test_clients_made_in_other_ways_are_reported(store, use: str) -> None:
    got = found({"a.py": f"import acme\n\n{use}\n"}, [DELETE])
    assert [sure for _, _, sure in got] == ["probable"]


def test_super_reaches_the_class_of_the_sdk(store) -> None:
    from sma.contracts import RenameSymbol
    from tests.scan.builders import symbol

    ping = symbol("acme", "Client.ping", ["acme:Client().ping"], RenameSymbol(new_name="check"))
    text = "import acme\n\n\nclass Mine(acme.Client):\n    def run(self):\n        return super().ping()\n"
    codes, after = outcome(text, [ping], "python_sdk")
    assert codes == ["edited"] and after == text.replace(".ping", ".check")


# --- Version headers ---


@pytest.mark.parametrize(
    ("use", "expected"),
    [
        ("requests.get(OTHER, headers=H)", ["probable"]),
        ("requests.get(given, headers=H)", ["probable"]),
        ("requests.get(OTHER, headers={'Acme-Version': H['Acme-Version']})", ["exact", "probable"]),
        ("requests.get(OTHER)", ["exact"]),
    ],
)
def test_a_header_that_other_hosts_get_too_is_not_moved(store, use: str, expected: list[str]) -> None:
    text = (
        f"import requests\n\nOTHER = 'https://other.example/x'\nH = {{'Acme-Version': '2026-01-15'}}\n"
        f"requests.get('{API}/payments', headers=H)\n{use}\n"
    )
    assert [sure for _, _, sure in found({"a.py": text}, [PIN], "openapi")] == expected


def test_a_constant_that_other_hosts_get_too_is_not_moved(store) -> None:
    text = (
        "import requests\n\nV = '2026-01-15'\n"
        f"requests.get('{API}/payments', headers={{'Acme-Version': V}})\n"
        "requests.get('https://other.example', headers={'Acme-Version': V})\n"
    )
    assert [sure for _, _, sure in found({"a.py": text}, [PIN], "openapi")] == ["probable"]


@pytest.mark.parametrize(
    "use",
    [
        "s.headers.setdefault('Acme-Version', '2026-01-15')",
        "r.add_header('Acme-Version', '2026-01-15')",
        "h = dict([('Acme-Version', '2026-01-15')])",
    ],
)
def test_other_ways_to_set_the_header_are_reported(store, use: str) -> None:
    text = f"import requests\n\ns = requests.Session()\ns.get('{API}/payments')\n{use}\n"
    report = scan.scan(snapshot({"a.py": text}), release("openapi", [PIN]))
    assert [site.confidence for site in report.sites] == ["probable"]
    assert report.detected_version is not None and report.detected_version.value == "2026-01-15"


def test_reading_the_header_is_not_a_pin(store) -> None:
    text = (
        f"import requests\nr = requests.get('{API}/payments')\nr.headers.get('Acme-Version', '2026-01-15')\n"
    )
    assert found({"a.py": text}, [PIN], "openapi") == []


# --- Presence tests the scan does not see ---


@pytest.mark.parametrize(
    "use",
    [
        'need = {"status"}\n    if need <= set(p):\n        return p["status"]',
        'for name in ("id", "status"):\n        check(name)\n    return p["status"]',
    ],
)
def test_the_field_name_in_the_same_function_stops_the_edit(store, use: str) -> None:
    text = (
        f'import requests\n\n\ndef f(i):\n    p = requests.get(f"{API}/payments/{{i}}").json()\n    {use}\n'
    )
    codes, after = outcome(text, [STATUS], "openapi")
    assert after == text and set(codes) <= {"conditions_not_met"}
    assert guarded(text, STATUS) == ["conditions_not_met"]


def test_the_same_key_of_another_object_is_no_test(store) -> None:
    use: Any = 'q = {"status": 1}\n    print(q["status"], q.get("status"))\n    return p["status"]'
    text = (
        f'import requests\n\n\ndef f(i):\n    p = requests.get(f"{API}/payments/{{i}}").json()\n    {use}\n'
    )
    assert outcome(text, [STATUS], "openapi")[0] == ["edited"]
