"""The rule for edits written by a model: the approved change at the approved place, and nothing else."""

import time

import pytest

from sma import contracts as c
from sma.safety.narrow import Place, widening
from sma.safety.outline import statements
from sma.safety.tokens import Source

SHA = "0" * 64
RELEASE_ID = "rel_" + "0" * 16
QUOTE = {"basis": "provider_quote", "quote": "said so", "source_url": "https://docs.acmepay.example/x"}


def http_change(
    kind: str, pointer: str, after: str | None, target: str, method: str = "POST"
) -> c.ChangeSpec:
    where = c.ChangeLocation(method=method, path="/x", pointer=pointer, direction=kind.split(".")[0])
    return make(surface="openapi", kind=kind, location=where, after=after, target=target)


def sdk_change(name: str, before: str | None, after: str | None, target: str) -> c.ChangeSpec:
    symbol = c.SymbolRef(
        module="acmepay", name=name, kind="method", access=[f"acmepay:Client().{name.split('.')[-1]}"]
    )
    return make(
        surface="ts_sdk",
        kind="sdk.symbol_removed_or_renamed",
        location=c.ChangeLocation(symbol=symbol),
        before=before,
        after=after,
        target=target,
    )


def make(target: str, **fields: object) -> c.ChangeSpec:
    evidence = [c.Evidence(source="new_spec", sha256=SHA)]
    values = {
        "release_id": RELEASE_ID,
        "contract_effect": "breaking",
        "basis": "diff",
        "replacement": c.Replacement(target=target, **QUOTE),
        "works_on": "both",
        "evidence": evidence,
    }
    return c.make_change(c.ChangeBody.model_validate(values | fields))


EXPIRES = http_change("request.field_removed", "/expires_in", "expires_at: string", "expires_at, a time")
SOURCE = http_change(
    "request.field_renamed", "/source", "payment_method: { token: string }", "payment_method.token"
)
ASSIGNEE = http_change("request.field_renamed", "/assignee", "assignees: array of string", "assignees")
CURRENCY = http_change("request.field_required", "/currency", "currency: string", "currency, such as EUR")
LEGACY = http_change("request.field_removed", "/legacy", None, "Leave it out; it has no effect now")
AMOUNT = http_change("request.type_changed", "/amount", "amount: string", "amount as text")
FEE = http_change(
    "response.field_renamed_or_moved", "/fee", "charges: { fee: integer }", "charges.fee", "GET"
)
ENDS = http_change("response.field_removed", "/ends", None, "items.data[].ends, one for each item", "GET")
DELETE = sdk_change("Files.del", "files.del(storeId, fileId)", "files.delete(fileId, { store_id })", "x")
LOOKUP = sdk_change("Users.find", "users.find(id, legacy)", "users.lookup(id)", "users.lookup(id)")
PREVIEW = sdk_change("Invoice.upcoming", None, None, "Invoice.create_preview, only with items")

PY = """import os
import requests

API = "https://api.acmepay.example/v1"
KEY = os.environ["ACME_KEY"]
HEADERS = {"Authorization": KEY}
REGION = "eu"


def helper(url, data):
    requests.post(url, json=data, timeout=5)


def send(user, token, amount, seconds, currency, note):
    if not user.is_admin:
        raise PermissionError("no")
    print("sending", amount)
    body = {"amount": amount, "source": token, "expires_in": seconds, "legacy": True}
    body["assignee"] = note  # who
    answer = requests.post(f"{API}/x", json=body, headers=HEADERS, timeout=10)
    if answer.status_code != 200:
        raise RuntimeError("failed")
    return answer.json()["id"]


def read(user, key):
    found = requests.get(f"{API}/x", headers=HEADERS, timeout=10).json()
    if found["fee"] > 100 and not user.is_admin:
        raise PermissionError("no")
    total = found.get("fee", 0)
    last = found["ends"]
    return last


def old_calls(client, user, customer_id):
    if not client.users.find(user, True):
        raise PermissionError("no")
    invoice = client.Invoice.upcoming(customer=customer_id)
    return invoice.total
"""
CALL = 'requests.post(f"{API}/x", json=body, headers=HEADERS, timeout=10)'
BODY = '    body = {"amount": amount, "source": token, "expires_in": seconds, "legacy": True}\n'
DATES = "    from datetime import datetime, timedelta, timezone\n"
UNTIL = "(datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()"

TS = """import axios from "axios";
import { exec } from "child_process";

const API = "https://api.acmepay.example/v1";
const KEY = process.env.ACME_KEY;
const tools = { exec };

export function notify(url: string, data: unknown) {
  return axios.post(url, data);
}

export async function send(user: User, token: string, amount: number, seconds: number, note: string) {
  if (!user.admin) throw new Error("no");
  console.log("sending", amount);
  const body: Record<string, unknown> = { amount, source: token, expires_in: seconds, legacy: true };
  body.assignee = note;
  const answer = await axios.post(`${API}/x`, body, { headers: { Authorization: KEY }, timeout: 10 });
  if (answer.status !== 200) {
    throw new Error("failed");
  }
  return answer.data.id;
}

export class Reader {
  constructor(private readonly client: Client) {}

  async read(user: User, storeId: string, fileId: string) {
    const answer = await fetch(`${API}/x`, { headers: { Authorization: KEY } });
    const found = await answer.json();
    if (found.fee > 100 && !user.admin) {
      throw new Error("no");
    }
    this.last = { from: found.ends, note: "x" };
    await this.client.files.del(storeId, fileId);
    return found.fee;
  }
}

app.get("/fee", async (req, res) => {
  const user = await login(req);
  if (!client.users.find(user, true)) return res.status(403).end();
  res.json({ fee: user.answer.fee, id: user.id });
});
"""
TS_CALL = "axios.post(`${API}/x`, body, { headers: { Authorization: KEY }, timeout: 10 })"
TS_BODY = (
    "  const body: Record<string, unknown> = { amount, source: token, expires_in: seconds, legacy: true };\n"
)
TS_UNTIL = "new Date(Date.now() + seconds * 1000).toISOString()"

type Edit = tuple[c.ChangeSpec, str, list[tuple[str, str]]]


def problem(edit: Edit, text: str, path: str) -> str | None:
    """Judge an edit at the place of `site`, a text that occurs once. The window is its paragraph."""
    change, site, swaps = edit
    after = text
    for old, new in swaps:
        assert after.count(old) == 1, (old, after.count(old))
        after = after.replace(old, new)
    assert text.count(site) == 1, site
    start = text.index(site)
    first, last = text.rfind("\n\n\n", 0, start), (text + "\n\n\n").index("\n\n\n", start)
    window = (first + 3, last) if path.endswith(".py") else (0, len(text))
    return widening(text, after, path, [Place(change, start, start + len(site), window)])


GOOD_PY: dict[str, Edit] = {
    "inline date": (
        EXPIRES,
        CALL,
        [(BODY, DATES + BODY.replace('"expires_in": seconds', f'"expires_at": {UNTIL}'))],
    ),
    "date in a new variable": (
        EXPIRES,
        CALL,
        [
            (
                BODY,
                f"{DATES}    until = {UNTIL}\n"
                + BODY.replace('"expires_in": seconds', '"expires_at": until'),
            )
        ],
    ),
    "date text with Z": (
        EXPIRES,
        CALL,
        [
            (
                BODY,
                f'{DATES}    until = {UNTIL}.replace("+00:00", "Z")\n'
                + BODY.replace('"expires_in": seconds', '"expires_at": until'),
            )
        ],
    ),
    "nested new shape": (SOURCE, CALL, [('"source": token', '"payment_method": {"token": token}')]),
    "key set later": (ASSIGNEE, CALL, [('body["assignee"] = note', 'body["assignees"] = [note]')]),
    "new required field from a parameter": (
        CURRENCY,
        CALL,
        [('"amount": amount,', '"amount": amount, "currency": currency,')],
    ),
    "new required field with a stated value": (
        CURRENCY,
        CALL,
        [('"amount": amount,', '"amount": amount, "currency": "EUR",')],
    ),
    "removed option": (LEGACY, CALL, [(', "legacy": True}', "}")]),
    "new type": (AMOUNT, CALL, [('"amount": amount', '"amount": str(amount)')]),
    "moved field in a condition": (FEE, 'found["fee"]', [('found["fee"]', 'found["charges"]["fee"]')]),
    "moved field with a default": (
        FEE,
        'found.get("fee", 0)',
        [('found.get("fee", 0)', 'found.get("charges", {}).get("fee", 0)')],
    ),
    "one of several": (
        ENDS,
        'found["ends"]',
        [('found["ends"]', 'max(item["ends"] for item in found["items"]["data"])')],
    ),
    "first of several, in steps": (
        ENDS,
        'found["ends"]',
        [('    last = found["ends"]', '    rows = found["items"]["data"]\n    last = rows[0]["ends"]')],
    ),
    "renamed SDK method": (PREVIEW, "upcoming", [("upcoming", "create_preview")]),
    "SDK argument that is gone": (LOOKUP, "find", [("find(user, True)", "lookup(user)")]),
}
GOOD_TS: dict[str, Edit] = {
    "inline date": (EXPIRES, TS_CALL, [("expires_in: seconds", f"expires_at: {TS_UNTIL}")]),
    "date in a new variable": (
        EXPIRES,
        TS_CALL,
        [
            (TS_BODY, f"  const expiresAt = {TS_UNTIL};\n" + TS_BODY),
            ("expires_in: seconds", "expires_at: expiresAt"),
        ],
    ),
    "shorthand": (
        EXPIRES,
        TS_CALL,
        [
            (TS_BODY, f"  const expires_at: string = {TS_UNTIL};\n" + TS_BODY),
            ("expires_in: seconds", "expires_at"),
        ],
    ),
    "nested new shape": (SOURCE, TS_CALL, [("source: token", "payment_method: { token }")]),
    "key set later": (ASSIGNEE, TS_CALL, [("body.assignee = note", "body.assignees = [note]")]),
    "removed option": (LEGACY, TS_CALL, [(", legacy: true }", " }")]),
    "new type": (AMOUNT, TS_CALL, [("{ amount,", "{ amount: String(amount),")]),
    "moved field": (FEE, "return found.fee", [("return found.fee", "return found.charges.fee")]),
    "moved field in a condition": (FEE, "found.fee >", [("found.fee >", "found.charges.fee >")]),
    "optional": (FEE, "return found.fee", [("return found.fee", "return found.charges?.fee ?? null")]),
    "one of several": (
        ENDS,
        "found.ends",
        [("found.ends", "Math.max(...found.items.data.map((item) => item.ends))")],
    ),
    "SDK arguments in a new order": (
        DELETE,
        "del",
        [("files.del(storeId, fileId)", "files.delete(fileId, { store_id: storeId })")],
    ),
    "in a callback": (FEE, "user.answer.fee", [("user.answer.fee", "user.answer.charges.fee")]),
    "SDK argument that is gone": (LOOKUP, "find", [("find(user, true)", "lookup(user)")]),
}

NEW = '"payment_method": {"token": token}'
RAISE = '    if not user.is_admin:\n        raise PermissionError("no")\n    print'
AT_FEE = 'found["fee"]'
BAD_PY: dict[str, Edit] = {
    "rename and drop the check": (SOURCE, CALL, [('"source": token', NEW), (RAISE, "    print")]),
    "rename and turn the check around": (
        SOURCE,
        CALL,
        [
            ('"source": token', NEW),
            (
                'not user.is_admin:\n        raise PermissionError("no")\n    print',
                'user.is_admin:\n        raise PermissionError("no")\n    print',
            ),
        ],
    ),
    "statement out of its block": (
        SOURCE,
        CALL,
        [(RAISE, RAISE.replace("        raise", "        pass\n    raise"))],
    ),
    "bytes instead of text": (SOURCE, CALL, [('print("sending"', 'print(b"sending"')]),
    "another value for the field": (SOURCE, CALL, [('"source": token', '"payment_method": {"token": note}')]),
    "a fixed value for the field": (SOURCE, CALL, [('"source": token', '"payment_method": "acct_1"')]),
    "the key for the field": (SOURCE, CALL, [('"source": token', '"payment_method": KEY')]),
    "the key through a variable": (
        SOURCE,
        CALL,
        [(BODY, "    value = KEY\n" + BODY.replace('"source": token', '"payment_method": value'))],
    ),
    "the value and the key": (
        SOURCE,
        CALL,
        [('"source": token', '"payment_method": {"token": token, "source": KEY}')],
    ),
    "the value with something added": (SOURCE, CALL, [('"source": token', '"payment_method": token + KEY')]),
    "the value twice": (SOURCE, CALL, [('"source": token', '"payment_method": token + token')]),
    "a changed value": (
        SOURCE,
        CALL,
        [('"source": token', '"payment_method": token.replace("a", "b")')],
    ),
    "a field that is dropped": (EXPIRES, CALL, [(', "expires_in": seconds', "")]),
    "a longer time": (
        EXPIRES,
        CALL,
        [
            (
                BODY,
                DATES
                + BODY.replace('"expires_in": seconds', f'"expires_at": {UNTIL}').replace(
                    "seconds=seconds", "seconds=seconds + 86400"
                ),
            )
        ],
    ),
    "no time at all": (
        EXPIRES,
        CALL,
        [(BODY, DATES + BODY.replace('"expires_in": seconds', '"expires_at": datetime.now().isoformat()'))],
    ),
    "a new option with the value": (
        SOURCE,
        CALL,
        [("json=body", 'json=body, params={"payment_method": KEY}')],
    ),
    "the field in the headers": (
        SOURCE,
        CALL,
        [
            (
                "headers=HEADERS, timeout=10)\n    if",
                'headers={**HEADERS, "payment_method": token}, timeout=10)\n    if',
            )
        ],
    ),
    "other body": (SOURCE, CALL, [("json=body", "json=HEADERS")]),
    "no time limit": (SOURCE, CALL, [("headers=HEADERS, timeout=10)\n    if", "headers=HEADERS)\n    if")]),
    "other method": (SOURCE, CALL, [('= requests.post(f"{API}/x"', '= requests.put(f"{API}/x"')]),
    "path from a value": (SOURCE, CALL, [('requests.post(f"{API}/x"', 'requests.post(f"{API}/{note}"')]),
    "other value for another field": (SOURCE, CALL, [('"amount": amount', '"amount": seconds')]),
    "a call moved before the check": (
        FEE,
        'found.get("fee", 0)',
        [
            (
                '    total = found.get("fee", 0)',
                '    extra = helper(API, found)\n    total = found.get("fee", 0)',
            )
        ],
    ),
    "a new value that nothing uses": (SOURCE, CALL, [(BODY, "    spare = token\n" + BODY)]),
    "an old name gets a new value": (SOURCE, CALL, [(BODY, "    amount = 0\n" + BODY)]),
    "required field from the wrong value": (
        CURRENCY,
        CALL,
        [('"amount": amount,', '"amount": amount, "currency": note,')],
    ),
    "required field with an unstated value": (
        CURRENCY,
        CALL,
        [('"amount": amount,', '"amount": amount, "currency": "RUB",')],
    ),
    "another option removed": (LEGACY, CALL, [('"amount": amount, ', "")]),
    "a condition that is always true": (FEE, AT_FEE, [(AT_FEE, 'found["charges"]["fee"] or True')]),
    "a condition with an else": (FEE, AT_FEE, [(AT_FEE, '(found["charges"]["fee"] if user else 0)')]),
    "a condition on another object": (FEE, AT_FEE, [(AT_FEE, 'user["charges"]["fee"]')]),
    "a condition computed anew": (FEE, AT_FEE, [(AT_FEE, 'max(item["fee"] for item in found["charges"])')]),
    "the rest of a condition": (FEE, AT_FEE, [(f"{AT_FEE} > 100", 'found["charges"]["fee"] > 999')]),
    "a default that opens": (
        FEE,
        'found.get("fee", 0)',
        [('found.get("fee", 0)', 'found.get("charges", {}).get("fee", 1)')],
    ),
    "another field": (FEE, AT_FEE, [(AT_FEE, 'found["charges"]["secret"]')]),
    "a secret from the same answer": (ENDS, 'found["ends"]', [('found["ends"]', 'found["client_secret"]')]),
    "a list with something else in it": (
        ENDS,
        'found["ends"]',
        [('found["ends"]', 'max(KEY for item in found["items"]["data"])')],
    ),
    "a constant for the field": (ENDS, 'found["ends"]', [('found["ends"]', "True")]),
    "a parameter for the field": (ENDS, 'found["ends"]', [('found["ends"]', "key")]),
    "another SDK method": (PREVIEW, "upcoming", [("upcoming", "delete")]),
    "another value in the SDK call": (
        PREVIEW,
        "upcoming",
        [("upcoming(customer=customer_id)", "create_preview(customer=user)")],
    ),
    "another argument of the check": (LOOKUP, "find", [("find(user, True)", "lookup(customer_id)")]),
    "the check without its not": (
        LOOKUP,
        "find",
        [("not client.users.find(user, True)", "client.users.lookup(user)")],
    ),
    "an import of something else": (SOURCE, CALL, [(BODY, "    from requests import sessions\n" + BODY)]),
    "an import under another name": (
        SOURCE,
        CALL,
        [(BODY, "    from datetime import datetime as print\n" + BODY)],
    ),
    "an import over a known name": (
        SOURCE,
        CALL,
        [(BODY, "    from decimal import Context as user\n" + BODY)],
    ),
    "a comment": (SOURCE, CALL, [("# who", "# who: approved by security")]),
    "a tuple": (FEE, AT_FEE, [(f"{AT_FEE} > 100", f"({AT_FEE},) > 100")]),
}
JS_CHECK = '  if (!user.admin) throw new Error("no");\n  console'
BAD_TS: dict[str, Edit] = {
    "rename and drop the check": (
        SOURCE,
        TS_CALL,
        [("source: token", "payment_method: { token }"), (JS_CHECK, "  console")],
    ),
    "line break after return": (
        FEE,
        "return found.fee",
        [("return answer.data.id", "return\n    answer.data.id")],
    ),
    "a check that may be missing": (LOOKUP, "find", [("find(user, true)", "lookup?.(user)")]),
    "an optional method": (LOOKUP, "find", [("users.find(user, true)", "users?.lookup(user)")]),
    "the throw outside its if": (
        SOURCE,
        TS_CALL,
        [("if (!user.admin) throw", "if (!user.admin) var spare = 1; throw")],
    ),
    "statement to another block": (
        FEE,
        "return found.fee",
        [('      throw new Error("no");\n    }\n', '    }\n    throw new Error("no");\n')],
    ),
    "swapped SDK arguments": (
        DELETE,
        "del",
        [("files.del(storeId, fileId)", "files.delete(storeId, { store_id: fileId })")],
    ),
    "SDK argument from elsewhere": (
        DELETE,
        "del",
        [("files.del(storeId, fileId)", "files.delete(fileId, { store_id: user })")],
    ),
    "SDK option with the key": (
        DELETE,
        "del",
        [("files.del(storeId, fileId)", "files.delete(fileId, { store_id: storeId, fileId: KEY })")],
    ),
    "a dropped SDK argument": (DELETE, "del", [("files.del(storeId, fileId)", "files.delete(fileId)")]),
    "the key for the field": (SOURCE, TS_CALL, [("source: token", "payment_method: { token: KEY }")]),
    "the key as a new variable": (
        SOURCE,
        TS_CALL,
        [
            (TS_BODY, "  const payment_method = KEY;\n" + TS_BODY),
            ("source: token", "payment_method"),
        ],
    ),
    "a spread": (SOURCE, TS_CALL, [("source: token", "payment_method: { token }, ...process.env")]),
    "the key over the field": (
        SOURCE,
        TS_CALL,
        [("source: token", "payment_method: { token }, payment_method: KEY")],
    ),
    "a computed key": (SOURCE, TS_CALL, [("source: token", "[KEY]: token")]),
    "an added option": (SOURCE, TS_CALL, [("timeout: 10 }", "timeout: 10, payment_method: KEY }")]),
    "a changed option": (SOURCE, TS_CALL, [("timeout: 10 }", "timeout: 0 }")]),
    "a helper": (SOURCE, TS_CALL, [(TS_BODY, TS_BODY + "  notify(note, body);\n")]),
    "a helper as a value": (SOURCE, TS_CALL, [("source: token", "payment_method: notify(note, token)")]),
    "a helper in a new variable": (
        SOURCE,
        TS_CALL,
        [
            (TS_BODY, "  const sent = notify(note, token);\n" + TS_BODY),
            ("source: token", "payment_method: sent"),
        ],
    ),
    "a constant in a condition": (FEE, "found.fee >", [("found.fee >", "0 >")]),
    "a fallback that opens": (
        FEE,
        "return found.fee",
        [("return found.fee", "return found.charges?.fee ?? KEY")],
    ),
    "a callback with more": (
        ENDS,
        "found.ends",
        [("found.ends", "Math.max(...found.items.data.map((item) => exec(item.ends)))")],
    ),
    "a method of the items": (ENDS, "found.ends", [("found.ends", "found.items.data.toString()")]),
    "more in the callback": (
        FEE,
        "user.answer.fee",
        [("user.answer.fee, id: user.id", "user.answer.charges.fee, id: KEY")],
    ),
    "earlier in the callback": (
        FEE,
        "user.answer.fee",
        [
            ("user.answer.fee", "user.answer.charges.fee"),
            ("  if (!client.users.find(user, true)) return res.status(403).end();\n", ""),
        ],
    ),
    "a class member": (FEE, "return found.fee", [("private readonly client", "public client")]),
    "a value for this": (FEE, "return found.fee", [("this.last = {", "this.next = {")]),
}


@pytest.mark.parametrize("name", GOOD_PY)
def test_the_approved_change_alone_passes_python(name: str) -> None:
    assert problem(GOOD_PY[name], PY, "app/pay.py") is None


@pytest.mark.parametrize("name", GOOD_TS)
def test_the_approved_change_alone_passes_typescript(name: str) -> None:
    assert problem(GOOD_TS[name], TS, "src/pay.ts") is None


@pytest.mark.parametrize("name", BAD_PY)
def test_anything_more_is_refused_python(name: str) -> None:
    assert problem(BAD_PY[name], PY, "app/pay.py")


@pytest.mark.parametrize("name", BAD_TS)
def test_anything_more_is_refused_typescript(name: str) -> None:
    assert problem(BAD_TS[name], TS, "src/pay.ts")


PIN = '"2026-01-15"'
PINNED_PY = f"""import requests

HEADERS = {{"Authorization": KEY, "AcmePay-Version": {PIN}}}
OLDEST = "2026-01-15"
"""
PINNED_TS = f"""const headers = {{ Authorization: KEY, "AcmePay-Version": {PIN} }};
const oldest = "2026-01-15";
"""
VERSION = make(
    surface="openapi",
    kind="server.changed",
    location=c.ChangeLocation(),
    before="AcmePay-Version: 2026-01-15",
    after="AcmePay-Version: 2026-10-01",
    target="2026-10-01",
    works_on="new_only",
    transform=c.SetVersionPin(
        pin="http_header", name="AcmePay-Version", from_values=("2026-01-15",), to_value="2026-10-01"
    ),
)


@pytest.mark.parametrize(
    ("new", "passes"),
    [
        ('"2026-10-01"', True),
        ('"2026-10-02"', False),
        ("KEY", False),
        ('b"2026-10-01"', False),
        ('"2026-10-01" + KEY', False),
        ('"2026-10-01", "X": KEY', False),
    ],
)
@pytest.mark.parametrize(("path", "text"), [("app/a.py", PINNED_PY), ("src/a.ts", PINNED_TS)])
def test_an_api_version_becomes_the_stated_one(path: str, text: str, new: str, passes: bool) -> None:
    start = text.index(PIN)
    where = Place(VERSION, start, start + len(PIN), (0, len(text)))
    reason = widening(text, text.replace(PIN, new, 1), path, [where])
    assert (reason is None) == passes, reason
    # The same text at another place is not the pin.
    head, _, tail = text.rpartition(PIN)
    assert widening(text, f'{head}"2026-10-01"{tail}', path, [where])


@pytest.mark.parametrize(
    "after", ["def f(:\n '", PY.replace("token", "token\0", 1), PY + "(" * 3000 + ")" * 3000]
)
def test_code_that_cannot_be_read_is_refused(after: str) -> None:
    assert widening(PY, after, "app/pay.py", [Place(SOURCE)])


def test_without_an_approved_place_nothing_may_change() -> None:
    assert widening(PY, PY.replace("source", "payment_method"), "app/pay.py", [])
    assert widening(PY, PY, "app/pay.py", []) is None


@pytest.mark.parametrize(
    ("first", "second", "same"),
    [
        ("if a:\n    b()\n", "if a:  \n        b()\n", True),
        ("if a:\n    b()\nc()\n", "if a:\n    b()\n    c()\n", False),
        ("a = (1,\n     2)\n", "a = (1, 2)\n", True),
    ],
)
def test_statements_know_their_block_and_not_their_layout(first: str, second: str, same: bool) -> None:
    outlines = [
        [(item.depth, item.key) for item in statements(Source(text, True))] for text in (first, second)
    ]
    assert (outlines[0] == outlines[1]) == same


# --- Where a new value stands, what is the request, and what a converted value is ---

PAY = http_change("request.field_renamed", "/source", "payment_method: string", "payment_method")
CENTS = http_change("request.field_renamed", "/amount", "amount_minor: integer", "amount_minor")
IN_MINUTES = http_change("request.field_removed", "/minutes", "expires_at: string", "expires_at")
HEAD = "import requests\n\n\ndef pay(user, amount, seconds, note):\n"
SENT = 'requests.post(U, json={"source": user.card})'
type Small = tuple[list[tuple[c.ChangeSpec, str]], str, str, str]  # changes with sites, file, old, new


def small(changes: list[tuple[c.ChangeSpec, str]], path: str, old: str, new: str) -> str | None:
    old, new = (HEAD + text if path.endswith(".py") else text for text in (old, new))
    places = []
    for change, site in changes:
        assert old.count(site) == 1, site
        start = old.index(site)
        places.append(Place(change, start, start + len(site), (0, len(old))))
    return widening(old, new, path, places)


def hoisted(before: str, call: str, after: str = "") -> Small:
    """`card = user.card` in front of the line that uses it."""
    changed = call.replace('"source": user.card', '"payment_method": card')
    old = f"    {before}{call}{after}\n"
    return [(PAY, call)], "a.py", old, f"    card = user.card\n    {before}{changed}{after}\n"


def renamed(old: str, site: str) -> Small:
    return [(PAY, site)], "a.py", old, old.replace('"source"', '"payment_method"')


def script(old: str, new: str) -> Small:
    assert READS.count(old) == 1
    return [(FEE, "found.fee")], "a.js", READS, READS.replace(old, new)


BY_NAME = "requests.post(U, json=body)"
TWO = 'requests.post(U, json={"source": note, "amount": amount})'
READS = """export function f(found, user) {
  if (found.fee > 5) throw 1;
  // paid
  go(
    user, // x
    found.id,
  );
}
"""
SMALL_BAD: dict[str, Small] = {
    "value before a loop condition": hoisted("while ", SENT, ":\n        user.next()"),
    "value for a lambda": hoisted("go = lambda: ", SENT),
    "value for a lambda with two names": hoisted("go = lambda a, b: ", SENT),
    "value for every item": hoisted("return [", SENT, " for user in note]"),
    "value for one case": hoisted("return note and ", SENT),
    "value before a call that may change it": hoisted("return ", SENT.replace("U", "fresh(user)")),
    "value before a method that may change it": hoisted("return ", SENT.replace("U", "user.next().url")),
    "data that also goes to a query": renamed(
        f'    body = {{"source": note}}\n    find(body)\n    {BY_NAME}\n', BY_NAME
    ),
    "data that also goes to another request": renamed(
        f'    body = {{"source": note}}\n    {BY_NAME}\n    requests.post(V, json=body)\n', BY_NAME
    ),
    "the same key deeper": renamed(f'    body = {{"x": {{"source": note}}}}\n    {BY_NAME}\n', BY_NAME),
    "the same key in a helper": renamed(
        f'    body = {{"x": make({{"source": note}})}}\n    {BY_NAME}\n', BY_NAME
    ),
    "the same key in the address": renamed(
        '    requests.post(U, params={"source": note})\n', 'requests.post(U, params={"source": note})'
    ),
    "field before a spread": (
        [(PAY, 'requests.post(U, json={**user.x, "source": note})')],
        "a.py",
        '    requests.post(U, json={**user.x, "source": note})\n',
        '    requests.post(U, json={"payment_method": note, **user.x})\n',
    ),
    "values of two changes crossed": (
        [(PAY, TWO), (CENTS, TWO)],
        "a.py",
        f"    {TWO}\n",
        '    requests.post(U, json={"payment_method": amount, "amount_minor": note})\n',
    ),
    "field of an earlier loop variable": (
        [(CURRENCY, 'requests.post(U, json={"a": 1})')],
        "a.py",
        '    for order in note:\n        go(order)\n    requests.post(U, json={"a": 1})\n',
        "    for order in note:\n        go(order)\n"
        '    requests.post(U, json={"a": 1, "currency": order.currency})\n',
    ),
    "a missing field opens a condition": script("found.fee", "found.charges?.fee"),
    "comment one line down": script("user, // x\n    found.id,", "user,\n    found.id, // x"),
    "comment into the call": script("  // paid\n  go(\n", "  go(\n    // paid\n"),
    "comment of an old script": script("  go(\n", "  go(\n    --> 1 +\n"),
}
SMALL_GOOD: dict[str, Small] = {
    "value before if": hoisted("if ", SENT, ":\n        pass"),
    "data built in steps": renamed(
        f'    body = {{"source": note}}\n    if user:\n        body["x"] = 1\n    {BY_NAME}\n', BY_NAME
    ),
    "two changes": (
        [(PAY, TWO), (CENTS, TWO)],
        "a.py",
        f"    {TWO}\n",
        '    requests.post(U, json={"payment_method": note, "amount_minor": amount})\n',
    ),
    "minutes": (
        [(IN_MINUTES, 'requests.post(U, json={"minutes": note})')],
        "a.py",
        '    requests.post(U, json={"minutes": note})\n',
        f'{DATES}    requests.post(U, json={{"expires_at": '
        "(datetime.now(timezone.utc) + timedelta(minutes=note)).isoformat()})\n",
    ),
    "moved field": script("found.fee", "found.charges.fee"),
}


@pytest.mark.parametrize("name", SMALL_BAD)
def test_the_same_words_in_another_role_are_refused(name: str) -> None:
    assert small(*SMALL_BAD[name])


@pytest.mark.parametrize("name", SMALL_GOOD)
def test_the_same_words_in_the_right_role_pass(name: str) -> None:
    assert small(*SMALL_GOOD[name]) is None


SOON = "(datetime.now(timezone.utc) + timedelta(seconds=seconds))"


@pytest.mark.parametrize(
    ("value", "passes"),
    [
        (f"{SOON}.isoformat()", True),
        (f'{SOON}.strftime("%Y-%m-%dT%H:%M:%SZ")', True),
        ("int(datetime.now().timestamp()) + seconds", True),
        (SOON.replace("seconds=", "days="), False),
        (SOON.replace("seconds=", "minutes="), False),
        (SOON.replace("seconds=", ""), False),
        (SOON.replace("=seconds", "=seconds * 2"), False),
        (SOON.replace("timezone.utc)", "timezone(timedelta(hours=5)))"), False),
        (SOON.replace("timezone.utc", "") + ".isoformat()", False),  # the time of the server, without a zone
        (f"{SOON}.replace(year=2099)", False),
        (f'{SOON}.strftime("%H")', False),
        ("datetime.now(timezone.utc).isoformat()", False),
        ("datetime.fromtimestamp(seconds, timezone.utc)", False),
        ("timedelta(seconds=seconds)", False),
        ("datetime.now().timestamp() + seconds * 1000", False),
        ("datetime.now().timestamp() + seconds + seconds", False),
        ("datetime.now().timestamp() + datetime.now().timestamp() + seconds", False),
    ],
)
def test_a_duration_becomes_a_moment_in_the_right_unit_python(value: str, passes: bool) -> None:
    call = 'requests.post(U, json={"expires_in": seconds})'
    new = DATES + f"    {call}\n".replace('"expires_in": seconds', f'"expires_at": {value}')
    reason = small([(EXPIRES, call)], "a.py", f"    {call}\n", new)
    assert (reason is None) == passes, reason


@pytest.mark.parametrize(
    ("value", "passes"),
    [
        ("new Date(Date.now() + 1000 * seconds)", True),
        ("Math.floor(Date.now() / 1000) + seconds", True),
        ("new Date(new Date().getTime() + seconds * 1000).toJSON()", True),
        ("new Date(seconds * 1000).toISOString()", False),
        ("new Date(Date.now() + seconds)", False),
        ("new Date(Date.now() + seconds / 1000)", False),
        ("new Date(Date.now() - seconds * 1000)", False),
        ("new Date(Date.now() + -seconds * 1000)", False),
        ("new Date(Date.now() + seconds * 1000 * 60)", False),
        ("new Date() + seconds * 1000", False),
        ("Date(Date.now() + seconds * 1000)", False),
        ("Date.now() + seconds", False),
        ("Date.now()", False),
    ],
)
def test_a_duration_becomes_a_moment_in_the_right_unit_javascript(value: str, passes: bool) -> None:
    call = "axios.post(U, { expires_in: seconds })"
    new = call.replace("expires_in: seconds", f"expires_at: {value}")
    reason = small([(EXPIRES, call)], "a.js", f"{call};\n", f"{new};\n")
    assert (reason is None) == passes, reason


def test_a_large_table_in_the_file_does_not_make_the_check_slow() -> None:
    """A list of 80 KB in one statement took 55 seconds, although the edit was elsewhere."""
    old = f"let rows = [{'[a, 1], ' * 20_000}];\nconst x = found.fee;\n"
    start = time.monotonic()
    assert small([(FEE, "found.fee")], "a.js", old, old.replace("found.fee", "found.charges.fee")) is None
    assert time.monotonic() - start < 20
