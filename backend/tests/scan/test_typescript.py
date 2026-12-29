"""The Python side of the worker protocol. A few tests start the real worker."""

import json
import subprocess
from typing import Any

import pytest

from sma import scan
from sma.contracts import (
    MoveResponseField,
    ObjectArg,
    ObjectEntry,
    OldArg,
    PassArg,
    RenameRequestField,
    RenameSymbol,
    RewriteArgs,
)
from sma.errors import WorkerError
from sma.scan import nodeworker, typescript
from tests.scan.builders import (
    API,
    apply,
    fix_exact,
    header_pin,
    http,
    release,
    shifted,
    snapshot,
    spec,
    symbol,
    tarball,
    wheel,
)

FEE = http(
    "response.field_removed",
    "GET",
    "/payments/{id}",
    "/fee",
    MoveResponseField(from_path=("fee",), to_path=("charges", "fee")),
)
SOURCE = http(
    "request.field_renamed",
    "POST",
    "/payments",
    "/source",
    RenameRequestField(old_name="source", new_name="payment_method"),
)
PIN = header_pin("AcmePay-Version", "1.0.0", "2.0.0")
PAYMENT = {"type": "object", "properties": {"charges": {"type": "object", "properties": {"fee": {}}}}}
BODY = {"type": "object", "required": ["payment_method"], "properties": {"payment_method": {}, "amount": {}}}
NEW_SPEC = spec(
    {
        "/payments": {
            "post": {"requestBody": {"content": {"application/json": {"schema": BODY}}}, "responses": {}}
        },
        "/payments/{id}": {
            "get": {"responses": {"200": {"content": {"application/json": {"schema": PAYMENT}}}}}
        },
    }
)


def test_http_from_scan_to_contract(store) -> None:
    files = {
        "src/shop.ts": f"""const API = "{API}";
const HEADERS = {{ "AcmePay-Version": "1.0.0" }};
export async function run(source: string, id: string) {{
  // é 😀
  await fetch(`${{API}}/payments`, {{
    method: "POST",
    headers: HEADERS,
    body: JSON.stringify({{ amount: 1, source }}),
  }});
  const payment = await (await fetch(`${{API}}/payments/${{id}}`, {{ headers: HEADERS }})).json();
  return payment.fee;
}}
""",
        "shop.py": f'import requests\n\nrequests.post("{API}/payments", json={{"source": 1}})\n',
        "tsconfig.json": '{ "compilerOptions": { "strict": false } }',
    }
    rel = release("openapi", [FEE, SOURCE, PIN], new=NEW_SPEC)
    before = snapshot(files)
    report = scan.scan(before, rel)
    assert [(site.path, site.language, site.confidence) for site in report.sites] == [
        ("shop.py", "python", "exact"),
        *[("src/shop.ts", "typescript", "exact")] * 3,
    ]
    assert report.detected_version is not None and report.detected_version.value == "1.0.0"
    edits, abstentions = fix_exact(before, rel)
    assert abstentions == []
    after = apply(files, edits)
    expected = files["src/shop.ts"].replace("payment.fee", "payment.charges.fee").replace("1.0.0", "2.0.0")
    assert after["src/shop.ts"] == expected.replace(
        "amount: 1, source }", "amount: 1, payment_method: source }"
    )
    results = scan.check_contract(snapshot(after), [shifted(site, edits) for site in report.sites], rel)
    assert [(item.status, item.site_id) for item in results] == [("passed", site.id) for site in report.sites]
    stale = scan.check_contract(before, report.sites, rel)
    assert {item.status for item in stale} == {"failed"}


INDEX = "import {{ Files }} from './files';\nexport declare class Client {{ files: Files }}\n"
OLD_FILES = (
    "export declare class Files { del(id: string): { id: string }; get(store: string, file: string): void }\n"
)
NEW_FILES = OLD_FILES.replace("del(", "delete(").replace(
    "store: string, file: string", "file: string, p: { store_id: string }"
)


def test_sdk_from_scan_to_contract(store) -> None:
    def package(files: str) -> bytes:
        index = INDEX.format()
        return tarball(
            {
                "package.json": '{"name": "@acme/pay", "types": "index.d.ts"}',
                "index.d.ts": index,
                "files.d.ts": files,
                "index.js": "x",
            }
        )

    rule = RewriteArgs(
        old_args=(
            OldArg(ref="store", position=0, value="string"),
            OldArg(ref="file", position=1, value="string"),
        ),
        new_args=(PassArg(ref="file"), ObjectArg(entries=(ObjectEntry(key="store_id", ref="store"),))),
    )
    changes = [
        symbol(
            "@acme/pay/files", "Files.del", ["@acme/pay:Client().files.del"], RenameSymbol(new_name="delete")
        ),
        symbol("@acme/pay/files", "Files.get", ["@acme/pay:Client().files.get"], rule),
    ]
    rel = release("ts_sdk", changes, "@acme/pay", package(OLD_FILES), package(NEW_FILES))
    files = {
        "a.ts": (
            'import { store } from "./store";\n'
            'import { client } from "./client";\n'
            'client.files.del("a");\n'
            'client.files.get(store.id, client.files.del("b").id);\n'
        ),
        "client.ts": 'import { Client } from "@acme/pay";\nexport const client = new Client();\n',
        "store.ts": 'export const store = { id: "s" };\n',
    }
    report = scan.scan(snapshot(files), rel)
    assert [site.confidence for site in report.sites] == ["exact"] * 3
    edits, abstentions = fix_exact(snapshot(files), rel)
    assert abstentions == []
    after = apply(files, edits)
    assert after["a.ts"].splitlines()[2:] == [
        'client.files.delete("a");',
        'client.files.get(client.files.delete("b").id, { store_id: store.id });',
    ]
    results = scan.check_contract(snapshot(after), [shifted(site, edits) for site in report.sites], rel)
    assert [item.status for item in results] == ["passed"] * 3


# --- Without a real worker ---


def reply(sites: list[dict[str, Any]]) -> dict[str, Any]:
    return {"sites": sites, "skipped": [], "pins": []}


def test_a_crash_is_retried_once_and_nothing_stays_exact(store, monkeypatch: pytest.MonkeyPatch) -> None:
    rel = release("openapi", [http("operation.removed", "GET", "/payments/{id}", None)])
    raw = {
        "change_id": rel.changes[0].id,
        "language": "typescript",
        "path": "a.ts",
        "start_byte": 0,
        "end_byte": 5,
        "line": 1,
        "end_line": 1,
        "target": f"GET {API}/payments/{{}}",
        "confidence": "exact",
        "reason": "r",
        "window": {"start_byte": 0, "end_byte": 9},
        "import_spans": [],
    }
    sent: list[list[str]] = []

    def worker(op: str, body: dict[str, Any]) -> dict[str, Any]:
        sent.append([file["path"] for file in body["files"]])
        if len(sent) == 1:
            raise WorkerError("crash")
        return reply([raw])

    monkeypatch.setattr(typescript, "call_worker", worker)
    files = {"a.ts": f'export const u = "{API}";\n', "b.ts": 'import { u } from "./a";\n', "c.ts": "let c;\n"}
    report = scan.scan(snapshot(files), rel)
    assert sent == [["a.ts", "b.ts"], ["a.ts"]]
    assert [site.confidence for site in report.sites] == ["probable"]
    assert not report.complete and report.skipped[0].code == "worker_crash"


def test_a_second_crash_and_a_bad_reply_are_errors(store, monkeypatch: pytest.MonkeyPatch) -> None:
    rel = release("openapi", [FEE])
    snap = snapshot({"a.ts": f'export const u = "{API}";\n'})

    def crash(op: str, body: dict[str, Any]) -> dict[str, Any]:
        raise WorkerError("crash")

    monkeypatch.setattr(typescript, "call_worker", crash)
    with pytest.raises(WorkerError):
        scan.scan(snap, rel)
    monkeypatch.setattr(
        typescript, "call_worker", lambda op, body: {"sites": [{"path": "a"}], "skipped": [], "pins": []}
    )
    with pytest.raises(WorkerError):
        scan.scan(snap, rel)


def test_the_whole_old_api_overrules_the_worker(store, monkeypatch: pytest.MonkeyPatch) -> None:
    old = spec({"/users/{id}": {"get": {}}, "/users/me": {"get": {}}})
    rel = release("openapi", [http("operation.removed", "GET", "/users/{id}", None)], old=old)
    text = f'fetch("{API}/users/me");\nfetch("{API}/users/7");\n'
    report = scan.scan(snapshot({"a.ts": text}), rel)
    assert [(site.line, site.confidence) for site in report.sites] == [(2, "exact")]


class Done:
    def __init__(self, stdout: bytes, returncode: int = 0) -> None:
        self.stdout, self.returncode = stdout, returncode


@pytest.mark.parametrize(
    "done",
    [
        Done(b"", 1),
        Done(b"{}"),
        Done(b"not json"),
        Done(b'{"protocol": 1, "ok": true, "op": "scan", "result": {}}\n{}'),
        Done(json.dumps({"protocol": 1, "ok": True, "op": "types", "result": {}}).encode()),
        Done(
            json.dumps(
                {"protocol": 1, "ok": False, "op": "scan", "error": {"code": "internal", "message": "m"}}
            ).encode()
        ),
    ],
)
def test_worker_failures(monkeypatch: pytest.MonkeyPatch, done: Done) -> None:
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: done)
    with pytest.raises(WorkerError):
        nodeworker.call_worker("scan", {})


def test_worker_timeout_and_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def run(command: list[str], **options: Any) -> Done:
        seen.update(options)
        raise subprocess.TimeoutExpired(command, 1)

    monkeypatch.setenv("SMA_FAKE_SETTING", "x")
    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(WorkerError, match="longer than"):
        nodeworker.call_worker("scan", {})
    assert {name.upper() for name in seen["env"]} <= {"SYSTEMROOT", "TEMP", "TMP"}


def test_sdk_entry_keeps_only_type_files() -> None:
    archive = tarball(
        {"index.d.ts": "a", "index.js": "b", "package.json": "{}", "../../evil.d.ts": "c", "lib/x.d.mts": "d"}
    )
    entry = nodeworker.sdk_entry(archive, "acme", "1")
    assert entry is not None
    assert [file["path"] for file in entry["files"]] == ["index.d.ts", "lib/x.d.mts", "package.json"]
    assert nodeworker.sdk_entry(b"nonsense", "acme", "1") is None
    assert nodeworker.sdk_entry(wheel({"a": "b"}), "acme", "1") is None
    assert nodeworker.sdk_entry(tarball({"index.js": "b"}), "acme", "1") is None
