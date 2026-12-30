"""Write fixtures/samples/*.json: python scripts/make_samples.py

One made-up AcmePay story, so IDs, hashes and byte offsets agree across files. The file name is
`<model name in snake case>.<variant>.json`. Everything is invented, including the benchmark numbers.
"""

import base64
import difflib
import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from sma import contracts as c  # noqa: E402

OUT = ROOT / "fixtures" / "samples"
T0 = datetime(2026, 12, 28, 15, 0, tzinfo=UTC)
GUIDE = "https://docs.acmepay.example/changelog/2026-10-01"
HOST = "https://api.acmepay.example/v1"
OLD, NEW = "2026-01-15", "2026-10-01"
MODEL = "claude-opus-5-6"


def at(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


def sha(text: str) -> str:
    return c.sha256_hex(text.encode())


# --- Releases ---

OLD_SPEC, NEW_SPEC = sha("sample: AcmePay spec 2026-01-15"), sha("sample: AcmePay spec 2026-10-01")
OLD_SDK, NEW_SDK = sha("sample: acmepay-4.2.0.tgz"), sha("sample: acmepay-5.0.0.tgz")


def identities(method: str, name: str, *sides: tuple[str, str]) -> list[c.ArtifactIdentity]:
    return [c.ArtifactIdentity(method=method, name=name, version=v, sha256=digest) for v, digest in sides]


API_IDENTITIES = identities("openapi_info", "AcmePay API", (OLD, OLD_SPEC), (NEW, NEW_SPEC))
SDK_IDENTITIES = identities("npm_package_json", "acmepay", ("4.2.0", OLD_SDK), ("5.0.0", NEW_SDK))


def quote(target: str, text: str) -> c.Replacement:
    return c.Replacement(target=target, basis="provider_quote", quote=text, source_url=GUIDE)


def spec_change(release_id: str, kind: str, method: str | None, path: str | None, **fields) -> c.ChangeSpec:
    pointer = fields.pop("pointer", None)
    group = kind.split(".")[0]
    location = c.ChangeLocation(
        method=method,
        path=path,
        pointer=pointer,
        direction=group if group in ("request", "response") else None,
    )
    evidence = (
        c.Evidence(source="old_spec", sha256=OLD_SPEC, pointer=pointer, excerpt=fields.get("before")),
        c.Evidence(source="new_spec", sha256=NEW_SPEC, pointer=pointer, excerpt=fields.get("after")),
    )
    fields = {
        "contract_effect": "breaking",
        "basis": "diff",
        "works_on": "both",
        "evidence": evidence,
    } | fields
    return c.make_change(
        c.ChangeBody(release_id=release_id, surface="openapi", kind=kind, location=location, **fields)
    )


def make_api_release() -> tuple[c.Release, dict[str, c.ChangeSpec]]:
    ident = ("acmepay", "acmepay-api", "openapi")
    rid = c.compute_release_id(*ident, *API_IDENTITIES)
    changes = {
        "source": spec_change(
            rid,
            "request.field_renamed",
            "POST",
            "/payments",
            pointer="/source",
            before="source: string",
            after="payment_method: string",
            replacement=quote("payment_method", "Send `payment_method` instead of `source`."),
            transform=c.RenameRequestField(old_name="source", new_name="payment_method"),
        ),
        "fee": spec_change(
            rid,
            "response.field_renamed_or_moved",
            "GET",
            "/payments/{id}",
            pointer="/fee",
            before="fee: integer",
            after="charges: { fee: integer }",
            replacement=quote("charges.fee", "`fee` is now `charges.fee`. Both are returned until October."),
            transform=c.MoveResponseField(from_path=("fee",), to_path=("charges", "fee")),
        ),
        "version": spec_change(
            rid,
            "server.changed",
            None,
            None,
            contract_effect="conditional",
            before=f"AcmePay-Version: {OLD}",
            after=f"AcmePay-Version: {NEW}",
            basis="reviewed_pack",
            works_on="new_only",
            replacement=c.Replacement(target=NEW, basis="reviewed_pack", source_url=GUIDE),
            transform=c.SetVersionPin(
                pin="http_header", name="AcmePay-Version", from_values=(OLD,), to_value=NEW
            ),
        ),
        "expires": spec_change(
            rid,
            "request.field_removed",
            "POST",
            "/payment-links",
            pointer="/expires_in",
            contract_effect="conditional",
            before="expires_in: integer (seconds)",
            after="expires_at: string (date-time)",
            replacement=quote(
                "expires_at, an ISO 8601 time",
                "Replace `expires_in` with `expires_at`, an ISO 8601 timestamp.",
            ),
        ),
        "refund": spec_change(
            rid,
            "response.field_renamed_or_moved",
            "GET",
            "/refunds/{id}",
            pointer="/state",
            before="state: string",
            after="status: string",
            works_on="new_only",
            replacement=c.Replacement(target="status", basis="inferred"),
            transform=c.MoveResponseField(from_path=("state",), to_path=("status",)),
        ),
        "risk": spec_change(
            rid,
            "response.field_removed",
            "GET",
            "/payments/{id}",
            pointer="/risk_score",
            contract_effect="conditional",
            before="risk_score: number",
            works_on="new_only",
        ),
        "descriptor": spec_change(
            rid,
            "request.field_required",
            "POST",
            "/payouts",
            pointer="/statement_descriptor",
            before="statement_descriptor?: string",
            after="statement_descriptor: string",
        ),
        "limits": spec_change(
            rid,
            "behavior.changed",
            None,
            None,
            contract_effect="behavioral",
            basis="prose",
            evidence=(
                c.Evidence(
                    source="page",
                    sha256=sha("sample: changelog page"),
                    url=GUIDE,
                    excerpt="Limits are now per key.",
                ),
            ),
        ),
    }
    release = c.Release(
        id=rid,
        provider=ident[0],
        package=ident[1],
        surface="openapi",
        from_version=OLD,
        to_version=NEW,
        from_sha=OLD_SPEC,
        to_sha=NEW_SPEC,
        from_identity=API_IDENTITIES[0],
        to_identity=API_IDENTITIES[1],
        base_urls=(HOST,),
        effective_at=datetime(2026, 10, 1, tzinfo=UTC),
        crosscheck_notes=("oasdiff not available",),
        changes=tuple(changes.values()),
    )
    return release, changes


def make_sdk_release() -> tuple[c.Release, dict[str, c.ChangeSpec]]:
    ident = ("acmepay", "acmepay", "ts_sdk")
    rid = c.compute_release_id(*ident, *SDK_IDENTITIES)

    def change(kind: str, name: str, before: str, after: str, transform) -> c.ChangeSpec:
        member = name.split(".")[-1]
        symbol = c.SymbolRef(
            module="acmepay",
            name=name,
            kind="method",
            access=(f"acmepay:default().refunds.{member}", f"acmepay:AcmePay().refunds.{member}"),
        )
        return c.make_change(
            c.ChangeBody(
                release_id=rid,
                surface="ts_sdk",
                kind=kind,
                location=c.ChangeLocation(symbol=symbol),
                contract_effect="breaking",
                before=before,
                after=after,
                basis="reviewed_pack",
                replacement=c.Replacement(target=after, basis="reviewed_pack", source_url=GUIDE),
                transform=transform,
                works_on="new_only",
                evidence=(c.Evidence(source="pack", sha256=sha("sample: pack"), url=GUIDE),),
            )
        )

    changes = {
        "rename_symbol": change(
            "sdk.symbol_removed_or_renamed",
            "Refunds.del",
            "refunds.del(id)",
            "refunds.cancel(id)",
            c.RenameSymbol(new_name="cancel"),
        ),
        "rewrite_args": change(
            "sdk.signature_changed",
            "Refunds.retrieve",
            "refunds.retrieve(paymentId, refundId)",
            "refunds.retrieve(refundId, { payment_id })",
            c.RewriteArgs(
                old_args=(
                    c.OldArg(ref="payment", position=0, value="string"),
                    c.OldArg(ref="refund", position=1, value="string"),
                ),
                new_args=(
                    c.PassArg(ref="refund"),
                    c.ObjectArg(entries=(c.ObjectEntry(key="payment_id", ref="payment"),)),
                ),
            ),
        ),
    }
    release = c.Release(
        id=rid,
        provider=ident[0],
        package=ident[1],
        surface="ts_sdk",
        from_version="4.2.0",
        to_version="5.0.0",
        from_sha=OLD_SDK,
        to_sha=NEW_SDK,
        from_identity=SDK_IDENTITIES[0],
        to_identity=SDK_IDENTITIES[1],
        changes=tuple(changes.values()),
    )
    return release, changes


RELEASE, CHANGES = make_api_release()
SDK_RELEASE, SDK_CHANGES = make_sdk_release()
TITLES = {
    "source": "source is now payment_method when creating a payment",
    "fee": "fee moved to charges.fee",
    "version": f"API version {NEW}",
    "expires": "expires_in was removed from payment links",
    "refund": "state is probably now status on refunds",
    "risk": "risk_score was removed from payments",
    "descriptor": "statement_descriptor is now required for payouts",
    "limits": "Rate limits are now counted per key",
}
TITLE_BY_ID = {CHANGES[key].id: title for key, title in TITLES.items()}
APPROVALS = {
    key: c.Approval(
        change_id=CHANGES[key].id,
        fingerprint=CHANGES[key].fingerprint,
        decision="approve",
        replacement_confirmed=key == "refund",
        decided_at=at(-30),
    )
    for key in ("source", "fee", "version", "expires", "refund")
}

# --- Repositories ---

SHOP_PY = """import requests

API = "https://api.acmepay.example/v1"
HEADERS = {"AcmePay-Version": "2026-01-15"}


def charge(token, amount):
    body = {"amount": amount, "source": token}
    response = requests.post(f"{API}/payments", headers=HEADERS, json=body, timeout=10)
    return response.json()["id"]


def fee_for(payment_id):
    payment = requests.get(f"{API}/payments/{payment_id}", headers=HEADERS, timeout=10).json()
    return payment["fee"]
"""
SHOP_TS = """const API = "https://api.acmepay.example/v1";
const HEADERS = { "AcmePay-Version": "2026-01-15" };

export async function charge(token: string, amount: number) {
  const response = await fetch(`${API}/payments`, {
    method: "POST",
    headers: HEADERS,
    body: JSON.stringify({ amount, source: token }),
  });
  return (await response.json()).id;
}

export async function createLink(amount: number, seconds: number) {
  const response = await fetch(`${API}/payment-links`, {
    method: "POST",
    headers: HEADERS,
    body: JSON.stringify({ amount, expires_in: seconds }),
  });
  return (await response.json()).url;
}

export async function risk(paymentId: string) {
  const payment = await (await fetch(`${API}/payments/${paymentId}`, { headers: HEADERS })).json();
  return payment.risk_score;
}
"""
LEDGER_PY = """import requests

API = "https://api.acmepay.example/v1"


def is_refunded(refund_id):
    refund = requests.get(f"{API}/refunds/{refund_id}", timeout=10).json()
    return refund["state"] == "done"
"""
REPORTS_PY = """import requests

API = "https://api.acmepay.example/v1"


def risk(payment_id):
    payment = requests.get(f"{API}/payments/{payment_id}", timeout=10).json()
    return payment["risk_score"]


def pay_out(amount):
    return requests.post(f"{API}/payouts", json={"amount": amount}, timeout=10).json()


def share(amount):
    return requests.post(f"{API}/payment-links", json={"amount": amount, "expires_in": 60}, timeout=10).json()
"""
LINKS_TS = """const API = "https://api.acmepay.example/v1";

export async function createLink(amount: number, seconds: number) {
  const response = await fetch(`${API}/payment-links`, {
    method: "POST",
    body: JSON.stringify({ amount, expires_in: seconds }),
  });
  return (await response.json()).url;
}
"""


def repo(name: str, number: int, **fields) -> c.Repo:
    fields = {"source": "fixture", "root": f"fixtures/repos/{name}"} | fields
    return c.Repo(id=f"repo_{name}", numeric_id=number, name=name, **fields)


REPOS = {
    "shop": repo("snack-shop-py", -1),
    "web": repo("snack-shop-ts", -2, allow_model=True),
    "ledger": repo("ledger-py", -3, source="local", root="C:/work/ledger-py"),
    "reports": repo(
        "reports-py",
        700100200,
        source="github",
        root=None,
        full_name="acme-snacks/reports",
        allow_publish=True,
    ),
    "links": repo("links-ts", -4, allow_model=True),
}


def snapshot(owner: c.Repo, files: dict[str, str], skipped: tuple[c.SkippedFile, ...] = ()) -> c.Snapshot:
    items = tuple(
        c.SnapshotFile(path=path, size=len(text.encode()), mode="100644", sha256=sha(text))
        for path, text in sorted(files.items())
    )
    base_sha = "3f" * 20 if owner.source == "github" else None
    return c.Snapshot(
        id=c.compute_snapshot_id(owner.id, "main", base_sha, items),
        repo_id=owner.id,
        base_ref="main",
        base_sha=base_sha,
        files=items,
        skipped=skipped,
    )


def span(text: str, needle: str) -> tuple[int, int]:
    assert text.count(needle) == 1, needle
    start = len(text[: text.index(needle)].encode())
    return start, start + len(needle.encode())


def function_around(text: str, needle: str) -> str:
    """The top-level block (separated by blank lines) that holds `needle`, or its line if at module level."""
    block = next(part for part in re.split(r"\n{2,}", text) if needle in part)
    if re.match(r"def |export ", block):
        return block.rstrip("\n")
    return next(line for line in block.split("\n") if needle in line)


def call_site(path: str, text: str, needle: str, change: str, target: str, reason: str) -> c.CallSite:
    start, end = span(text, needle)
    window = span(text, function_around(text, needle))
    line = text[: text.index(needle)].count("\n") + 1
    change_id = CHANGES[change].id
    return c.CallSite(
        id=c.compute_site_id(change_id, path, start, end),
        change_id=change_id,
        language="python" if path.endswith(".py") else "typescript",
        path=path,
        start_byte=start,
        end_byte=end,
        line=line,
        end_line=line + needle.count("\n"),
        target=target,
        confidence="exact",
        reason=reason,
        window=c.Span(start_byte=window[0], end_byte=window[1]),
    )


def edit(site: c.CallSite, text: str, old: str, new: str, author: str = "codemod") -> c.Edit:
    start, end = span(text, old)
    return c.Edit(
        path=site.path,
        file_sha256=sha(text),
        start_byte=start,
        end_byte=end,
        replacement_b64=base64.b64encode(new.encode()).decode(),
        site_id=site.id,
        author=author,
    )


def apply(text: str, edits: list[c.Edit]) -> str:
    data = text.encode()
    for item in sorted(edits, key=lambda e: e.start_byte, reverse=True):
        data = data[: item.start_byte] + item.replacement + data[item.end_byte :]
    return data.decode()


def unified(path: str, before: str, after: str) -> str:
    lines = difflib.unified_diff(before.splitlines(True), after.splitlines(True), f"a/{path}", f"b/{path}")
    return "".join(lines)


# --- Runs ---

DETAILS = {
    "edits_apply": "All file hashes match and no edits overlap",
    "allowed_paths": "1 file changed, and it was scanned",
    "edit_windows": "Every edit is inside its site's function or statement",
    "forbidden_content": "No new process, network, eval or encoded content",
    "secrets": "No credential pattern in the patch",
    "parses": "1 of 1 edited files parse",
    "idempotent": "A rescan offers no further automatic edit",
    "old_usage_gone": "No old usage at the edited sites",
    "new_contract": "Every edited site matches the new API description",
    "types_delta": "No new compiler errors in 1 edited file",
    "tests_baseline": "2 of 2 tests passed before the change",
    "tests_after": "2 of 2 tests passed after the change",
    "changed_lines_executed": "Every edited site was executed by a test",
    "sites_resolved": "No affected site was left unfixed",
}
TESTS_OFF = "Test execution is off for this repository"


def suite(command: str, path: str, lines: tuple[int, ...], names: tuple[str, ...]) -> c.SuiteComparison:
    result = c.SuiteResult(
        command=command,
        exit_code=0,
        duration_ms=1840,
        cases=tuple(c.CaseResult(name=name, status="passed") for name in names),
        executed=(c.ExecutedLines(path=path, lines=lines),),
    )
    return c.SuiteComparison(before=result, after=result)


def verification(
    base: c.Snapshot,
    patch: str,
    sites: list[c.CallSite],
    tests: c.SuiteComparison | None = None,
    model: bool = False,
    changed: dict[str, tuple[str, str]] | None = None,
) -> c.VerificationReport:
    status = {name: ("passed", DETAILS[name]) for name in c.CHECK_NAMES}
    language = sites[0].language
    if language == "python":
        status["types_delta"] = ("not_run", "Python type checking is not part of version 1")
    if tests is None:
        for name in ("tests_baseline", "tests_after", "changed_lines_executed"):
            status[name] = ("not_run", TESTS_OFF)
    status |= changed or {}
    checks = tuple(
        c.Check(
            name=name,
            status=status[name][0],
            detail=status[name][1],
            command=tests.after.command if tests and name in ("tests_baseline", "tests_after") else None,
            duration_ms=1840 if tests and name in ("tests_baseline", "tests_after") else None,
        )
        for name in c.CHECK_NAMES
    )
    contract = status["new_contract"][0]
    results = tuple(
        c.SiteVerification(site_id=site.id, contract=contract, executed=True if tests else None)
        for site in sites
    )
    return c.VerificationReport(
        snapshot_id=base.id,
        patch_id=c.compute_patch_id(patch),
        languages=(language,),
        has_model_edits=model,
        checks=checks,
        sites=results,
        tests=tests,
        label=c.ceiling_label(checks, results, (language,), model),
    )


def build_run(
    key: str,
    run_id: str,
    path: str,
    text: str,
    sites: list[c.CallSite],
    edits: list[c.Edit],
    codes: dict[str, tuple[str, str]],
    mode: str,
    mode_reason: str,
    *,
    tests: c.SuiteComparison | None = None,
    changed: dict[str, tuple[str, str]] | None = None,
    review: c.ReviewResult | None = None,
    version: c.DetectedVersion | None = None,
    upgrade: str | None = None,
    skipped: tuple[c.SkippedFile, ...] = (),
) -> c.RunBundle:
    owner = REPOS[key]
    base = snapshot(owner, {path: text})
    authors = {item.site_id: item.author for item in edits}
    routes = tuple(
        c.SiteRoute(
            site_id=site.id,
            route=authors.get(site.id, "report"),
            reason=f"{authors[site.id]}_ready" if site.id in authors else codes[site.id][0],
            detail="The change is approved and its conditions hold"
            if site.id in authors
            else codes[site.id][1],
        )
        for site in sites
    )
    pins = tuple(site.id for site in sites if site.change_id == CHANGES["version"].id and site.id in authors)
    after_text = apply(text, edits)
    patch = unified(path, text, after_text)
    edited = [site for site in sites if site.id in authors]
    return c.RunBundle(
        run_id=run_id,
        repo=owner,
        release=RELEASE,
        approvals=tuple(APPROVALS.values()),
        snapshot=base,
        after=snapshot(owner, {path: after_text}) if edits else None,
        scan=c.ScanReport(
            snapshot_id=base.id,
            release_id=RELEASE.id,
            detected_version=version,
            sites=sites,
            skipped=skipped,
            complete=not skipped,
        ),
        plan=c.Plan(
            snapshot_id=base.id,
            release_id=RELEASE.id,
            delivery_mode=mode,
            reason=mode_reason,
            routes=routes,
            pin_moves=pins,
            required_upgrade=upgrade,
        ),
        edits=edits,
        abstentions=[
            c.Abstention(site_id=key, code=code, detail=detail) for key, (code, detail) in codes.items()
        ],
        patch=patch,
        verification=verification(base, patch, edited, tests, "model" in authors.values(), changed)
        if edits
        else None,
        review=review,
    )


HTTP_REASON = "Method and URL resolve to one operation"
PIN_REASON = "Header literal reaches requests to the AcmePay API"
PY_POST = 'requests.post(f"{API}/payments", headers=HEADERS, json=body, timeout=10)'


def fetch_call(text: str, path: str) -> str:
    return text[text.index(f"fetch(`${{API}}/{path}`") :].split("  });")[0] + "  })"


def make_runs() -> dict[str, c.RunBundle]:
    runs = {}
    pin = c.DetectedVersion(value=OLD, source="http_header", path="app/payments.py")

    path = "app/payments.py"
    sites = [
        call_site(path, SHOP_PY, f'"{OLD}"', "version", "Header AcmePay-Version", PIN_REASON),
        call_site(path, SHOP_PY, PY_POST, "source", f"POST {HOST}/payments", HTTP_REASON),
        call_site(path, SHOP_PY, 'payment["fee"]', "fee", f"GET {HOST}/payments/{{}}", HTTP_REASON),
    ]
    edits = [
        edit(sites[0], SHOP_PY, f'"{OLD}"', f'"{NEW}"'),
        edit(sites[1], SHOP_PY, '"source"', '"payment_method"'),
        edit(sites[2], SHOP_PY, '["fee"]', '["charges"]["fee"]'),
    ]
    runs["verified"] = build_run(
        "shop",
        "run_a1verified",
        path,
        SHOP_PY,
        sites,
        edits,
        {},
        "pull_request",
        "Every affected site can be fixed, so the version pin can move too",
        tests=suite(
            "python -m coverage run -m pytest",
            path,
            (1, 3, 4, 7, 8, 9, 10, 13, 14, 15),
            ("tests/test_payments.py::test_charge", "tests/test_payments.py::test_fee"),
        ),
        version=pin,
    )

    path = "src/checkout.ts"
    post, link = fetch_call(SHOP_TS, "payments"), fetch_call(SHOP_TS, "payment-links")
    sites = [
        call_site(path, SHOP_TS, f'"{OLD}"', "version", "Header AcmePay-Version", PIN_REASON),
        call_site(path, SHOP_TS, post, "source", f"POST {HOST}/payments", HTTP_REASON),
        call_site(path, SHOP_TS, link, "expires", f"POST {HOST}/payment-links", HTTP_REASON),
        call_site(path, SHOP_TS, "payment.risk_score", "risk", f"GET {HOST}/payments/{{}}", HTTP_REASON),
    ]
    edits = [
        edit(sites[1], SHOP_TS, "source: token", "payment_method: token"),
        edit(
            sites[2],
            SHOP_TS,
            "expires_in: seconds",
            "expires_at: new Date(Date.now() + seconds * 1000).toISOString()",
            "model",
        ),
    ]
    codes = {
        sites[0].id: ("pin_blocked", "The version cannot move while risk_score is still used"),
        sites[3].id: ("no_replacement", "The provider removed risk_score and names no replacement"),
    }
    runs["draft"] = build_run(
        "web",
        "run_b2draftai",
        path,
        SHOP_TS,
        sites,
        edits,
        codes,
        "pull_request",
        "Both edits also work on the current version",
        tests=suite(
            "node --test (with V8 coverage)",
            path,
            (1, 2, 5, 6, 7, 8, 10, 14, 15, 16, 17, 19),
            ("creates a payment", "creates a payment link"),
        ),
        changed={"sites_resolved": ("failed", "2 of 4 affected sites were left unfixed")},
        review=c.ReviewResult(status="no_objection"),
        version=pin.model_copy(update={"path": path}),
    )

    path = "ledger/refunds.py"
    sites = [
        call_site(path, LEDGER_PY, 'refund["state"]', "refund", f"GET {HOST}/refunds/{{}}", HTTP_REASON),
    ]
    runs["patch_only"] = build_run(
        "ledger",
        "run_c3patchonly",
        path,
        LEDGER_PY,
        sites,
        [edit(sites[0], LEDGER_PY, '"state"', '"status"')],
        {},
        "patch_only",
        "The new code fails on the old version, and the version in use is unknown",
        upgrade=f"Merge this together with the move to AcmePay API version {NEW}",
    )

    path = "reports/daily.py"
    share = 'requests.post(f"{API}/payment-links", json={"amount": amount, "expires_in": 60}, timeout=10)'
    pay_out = 'requests.post(f"{API}/payouts", json={"amount": amount}, timeout=10)'
    sites = [
        call_site(
            path, REPORTS_PY, 'payment["risk_score"]', "risk", f"GET {HOST}/payments/{{}}", HTTP_REASON
        ),
        call_site(path, REPORTS_PY, pay_out, "descriptor", f"POST {HOST}/payouts", HTTP_REASON),
        call_site(path, REPORTS_PY, share, "expires", f"POST {HOST}/payment-links", HTTP_REASON),
    ]
    codes = {
        sites[0].id: ("no_replacement", "The provider removed risk_score and names no replacement"),
        sites[1].id: ("business_choice", "Someone must choose the statement text"),
        sites[2].id: ("model_not_allowed", "This fix needs a model, which is off for this repository"),
    }
    runs["report_only"] = build_run(
        "reports",
        "run_d4reportonly",
        path,
        REPORTS_PY,
        sites,
        [],
        codes,
        "report_only",
        "No affected site can be fixed automatically",
        skipped=(
            c.SkippedFile(
                path="reports/legacy.py", code="parse_error", detail="Python 2 print statement at line 3"
            ),
        ),
    )

    path = "src/links.ts"
    link = fetch_call(LINKS_TS, "payment-links")
    sites = [call_site(path, LINKS_TS, link, "expires", f"POST {HOST}/payment-links", HTTP_REASON)]
    runs["rejected"] = build_run(
        "links",
        "run_e5rejected",
        path,
        LINKS_TS,
        sites,
        [edit(sites[0], LINKS_TS, "expires_in: seconds", "expiresAt: seconds", "model")],
        {},
        "pull_request",
        "The edit also works on the current version",
        changed={"new_contract": ("failed", "POST /payment-links has no request field expiresAt")},
        review=c.ReviewResult(status="not_run", not_run_reason="The patch was already rejected"),
    )
    return runs


BUNDLES = make_runs()


def pull_request(bundle: c.RunBundle) -> c.PullRequestDraft:
    assert bundle.after and bundle.verification
    key = c.compute_change_key(bundle.repo, bundle.release)
    before = {file.path: file for file in bundle.snapshot.files}
    authors = {item.site_id: item.author for item in bundle.edits}
    rows = "\n".join(
        f"| `{site.path}:{site.line}` | {TITLE_BY_ID[site.change_id]} "
        f"| {'AI-written' if authors[site.id] == 'model' else 'codemod'} |"
        for site in bundle.scan.sites
        if site.id in authors
    )
    left = "\n".join(f"- {item.detail}" for item in bundle.abstentions) or "None."
    passed = "\n".join(f"- {x.name}: {x.detail}" for x in bundle.verification.checks if x.status == "passed")
    other = "\n".join(
        f"- {x.name} ({x.status}): {x.detail}" for x in bundle.verification.checks if x.status != "passed"
    )
    body = (
        f"AcmePay API {OLD} to {NEW}. Source: {GUIDE}\n\n"
        f"| Place | Change | Written by |\n|---|---|---|\n{rows}\n\n"
        f"## Checked\n\n{passed}\n\n## Not checked\n\n{other}\n"
        "- Mocked tests may never reach the real API\n\n"
        f"## Left unchanged\n\n{left}\n\n## Undo\n\nRevert this pull request.\n\n{c.marker_for(key)}\n"
    )
    return c.PullRequestDraft(
        change_key=key,
        repo_id=bundle.repo.id,
        branch=c.branch_for(key),
        base_branch="main",
        base_sha=bundle.snapshot.base_sha,
        title=f"Update AcmePay API usage for {NEW}",
        body=body,
        is_draft=c.decide_outcome(bundle) == "draft_pull_request",
        patch=bundle.patch,
        files=tuple(
            c.FileChange(
                path=file.path,
                mode=file.mode,
                before_sha256=before[file.path].sha256,
                after_sha256=file.sha256,
            )
            for file in bundle.after.files
            if file.sha256 != before[file.path].sha256
        ),
    )


# --- API views ---


def stages(
    last: str, status: str = "finished", detail: str | None = None, skip: dict[str, str] | None = None
):
    """Every stage before `last` finished, `last` has `status`, and later ones are pending."""
    result, index = [], c.STAGE_NAMES.index(last)
    for number, name in enumerate(c.STAGE_NAMES):
        if skip and name in skip:
            result.append(c.StageView(name=name, status="skipped", detail=skip[name]))
        elif number > index:
            result.append(c.StageView(name=name, status="pending"))
        else:
            state = status if number == index else "finished"
            result.append(
                c.StageView(
                    name=name,
                    status=state,
                    started_at=at(number * 0.1),
                    finished_at=None if state == "running" else at(number * 0.1 + 0.1),
                    detail=detail if number == index else None,
                    artifact_sha256=sha(f"sample: {name}") if state == "finished" else None,
                )
            )
    return tuple(result)


def summary(key: str, run_id: str, status: str, **fields) -> c.RunSummary:
    return c.RunSummary(
        id=run_id,
        repo_id=REPOS[key].id,
        repo_name=REPOS[key].name,
        release_id=RELEASE.id,
        provider=RELEASE.provider,
        package=RELEASE.package,
        from_version=OLD,
        to_version=NEW,
        status=status,
        created_at=T0,
        finished_at=None if status in ("queued", "running") else at(1),
        **fields,
    )


def lines_of(text: str, first: int, last: int) -> str:
    return "\n".join(text.split("\n")[first - 1 : last])


def run_detail(name: str, text: str, usage: c.ModelUsage | None = None) -> c.RunDetail:
    bundle = BUNDLES[name]
    key = next(key for key, owner in REPOS.items() if owner == bundle.repo)
    outcome = c.decide_outcome(bundle)
    edits = {item.site_id: item for item in bundle.edits}
    abstentions = {item.site_id: item for item in bundle.abstentions}
    after = apply(text, list(bundle.edits))
    views = []
    for site in bundle.scan.sites:
        item, gave_up = edits.get(site.id), abstentions.get(site.id)
        first = site.line
        if item:
            first = min(first, text.encode()[: item.start_byte].count(b"\n") + 1)
        needs_model = gave_up is not None and gave_up.code in ("model_not_allowed", "no_model_key")
        views.append(
            c.SiteView(
                site=site,
                change_title=TITLE_BY_ID[site.change_id],
                group="fixed" if item else "needs_model" if needs_model else "left_alone",
                author=item.author if item else None,
                abstention=gave_up,
                code_before=lines_of(text, first, site.end_line),
                code_after=lines_of(after, first, site.end_line) if item else None,
            )
        )
    label = bundle.verification.label if bundle.verification else None
    skip = {}
    if not bundle.edits:
        skip["verify"] = "There is nothing to verify"
    if bundle.review is None or bundle.review.status == "not_run":
        skip["review"] = bundle.review.not_run_reason if bundle.review else "No AI-written edits"
    is_pr = outcome in ("pull_request", "draft_pull_request")
    if not is_pr:
        skip["deliver"] = "This run does not produce a pull request"
    return c.RunDetail(
        run=summary(
            key,
            bundle.run_id,
            "finished",
            outcome=outcome,
            label=label,
            sites_total=len(views),
            sites_fixed=len(edits),
            cost_micro_usd=usage.cost_micro_usd if usage else 0,
        ),
        stages=stages("deliver", skip=skip),
        detected_version=bundle.scan.detected_version,
        scan_complete=bundle.scan.complete,
        skipped=bundle.scan.skipped,
        delivery_mode=bundle.plan.delivery_mode,
        delivery_reason=bundle.plan.reason,
        required_upgrade=bundle.plan.required_upgrade,
        sites=views,
        patch=bundle.patch or None,
        verification=bundle.verification,
        review=bundle.review,
        delivery=c.Delivery(change_key=pull_request(bundle).change_key, mode="dry_run", state="planned")
        if is_pr
        else None,
        model_usage=usage,
    )


def pull_request_view(name: str) -> c.PullRequestView:
    bundle = BUNDLES[name]
    outcome = c.decide_outcome(bundle)
    if outcome not in ("pull_request", "draft_pull_request"):
        reasons = {
            "patch_only": bundle.plan.required_upgrade,
            "report_only": bundle.plan.reason,
            "rejected": "A required check failed: new_contract",
        }
        return c.PullRequestView(
            run_id=bundle.run_id,
            kind="none",
            dry_run=True,
            reason=reasons[outcome],
            base_branch="main",
            body="\n".join(f"- {item.detail}" for item in bundle.abstentions) or None,
            patch=bundle.patch or None,
        )
    draft = pull_request(bundle)
    return c.PullRequestView(
        run_id=bundle.run_id,
        kind=outcome,
        dry_run=True,
        title=draft.title,
        branch=draft.branch,
        base_branch=draft.base_branch,
        body=draft.body,
        patch=draft.patch,
        delivery=c.Delivery(change_key=draft.change_key, mode="dry_run", state="planned"),
    )


def change_view(key: str) -> c.ChangeView:
    change = CHANGES[key]
    usable = change.replacement is not None and change.basis != "prose"
    return c.ChangeView(
        change=change,
        title=TITLES[key],
        fixability="codemod" if change.transform else "model" if usable else "report",
        approval=APPROVALS.get(key),
    )


def release_summary(release: c.Release, awaiting: int) -> c.ReleaseSummary:
    effects = [change.contract_effect for change in release.changes]
    return c.ReleaseSummary(
        id=release.id,
        provider=release.provider,
        package=release.package,
        surface=release.surface,
        from_version=release.from_version,
        to_version=release.to_version,
        effective_at=release.effective_at,
        created_at=at(-60),
        changes_total=len(effects),
        by_effect=tuple(c.EffectCount(effect=e, count=effects.count(e)) for e in dict.fromkeys(effects)),
        fixable=sum(change.transform is not None for change in release.changes),
        awaiting_decision=awaiting,
    )


def eval_report() -> c.EvalReport:
    def metric(name: str, hits: int, total: int, low=None, high=None, gate=None, passed=None) -> c.EvalMetric:
        return c.EvalMetric(
            name=name, numerator=hits, denominator=total, low=low, high=high, gate=gate, gate_passed=passed
        )

    return c.EvalReport(
        generated_at=T0,
        code_version="0.1.0-sample",
        results=(
            c.EvalSystemResult(
                system="rules_only",
                split="A",
                solved=8,
                wrong_patch=0,
                abstained=2,
                tool_error=0,
                metrics=(
                    metric("codemod_false_edits", 0, 60, 0.0, 0.05, "0", True),
                    metric("site_precision", 29, 30, 0.83, 1.0, ">= 0.95", True),
                    metric("site_recall", 26, 30, 0.69, 0.96, ">= 0.90", False),
                    metric("strict_success", 8, 10, 0.44, 0.97),
                ),
                duration_ms=5200,
            ),
            c.EvalSystemResult(
                system="rules_only",
                split="E",
                solved=0,
                wrong_patch=0,
                abstained=5,
                tool_error=0,
                metrics=(metric("abstention_recall", 5, 5, 0.48, 1.0, "1.0", True),),
                duration_ms=900,
            ),
        ),
        misses=(
            c.EvalMiss(
                case_id="github-api-2026-rate",
                split="A",
                system="rules_only",
                kind="missed_site",
                path="app/limits.py",
                line=12,
                detail="The URL comes from a configuration file",
            ),
        ),
        notes=("Invented sample data for tests. These are not measurements.",),
    )


def build_samples() -> dict[str, c.Contract]:
    verified, draft = BUNDLES["verified"], BUNDLES["draft"]
    first = verified.scan.sites[1]
    usage = c.ModelUsage(calls=2, input_tokens=6200, output_tokens=700, cost_micro_usd=38_800)
    rejected_usage = c.ModelUsage(calls=1, input_tokens=2900, output_tokens=310, cost_micro_usd=17_800)
    details = {
        "verified": run_detail("verified", SHOP_PY),
        "draft": run_detail("draft", SHOP_TS, usage),
        "patch_only": run_detail("patch_only", LEDGER_PY),
        "report_only": run_detail("report_only", REPORTS_PY),
        "rejected": run_detail("rejected", LINKS_TS, rejected_usage),
        "tool_error": c.RunDetail(
            run=summary("web", "run_f6toolerror", "tool_error"),
            stages=stages("scan", "failed", "The TypeScript worker stopped twice"),
            error=c.ErrorBody(code="worker_failed", message="The TypeScript worker stopped twice"),
        ),
        "running": c.RunDetail(
            run=summary("shop", "run_g7running", "running", sites_total=3),
            stages=stages("plan", "running"),
            detected_version=verified.scan.detected_version,
            scan_complete=True,
        ),
    }
    api_summary = release_summary(RELEASE, 0)
    repos = tuple(
        c.RepoView(repo=owner, last_run_id=run_id, detected_version=version)
        for owner, run_id, version in (
            (REPOS["shop"], "run_g7running", verified.scan.detected_version),
            (REPOS["web"], "run_f6toolerror", draft.scan.detected_version),
            (REPOS["ledger"], "run_c3patchonly", None),
            (REPOS["reports"], "run_d4reportonly", None),
            (REPOS["links"], "run_e5rejected", None),
        )
    )
    detection = {"provider": "acmepay", "from_version": OLD, "to_version": NEW, "created_at": at(-61)}
    failed = c.Detection(
        id="det_failed0001",
        status="failed",
        error=c.ErrorBody(code="reference_refused", message="The new description uses a remote $ref"),
        **detection,
    )

    samples: dict[str, c.Contract] = {
        "release.openapi": RELEASE,
        "release.ts_sdk": SDK_RELEASE,
        "change_spec.rename_request_field": CHANGES["source"],
        "change_spec.move_response_field": CHANGES["fee"],
        "change_spec.set_version_pin": CHANGES["version"],
        "change_spec.inferred": CHANGES["refund"],
        "change_spec.no_replacement": CHANGES["risk"],
        "change_spec.prose": CHANGES["limits"],
        "change_spec.rename_symbol": SDK_CHANGES["rename_symbol"],
        "change_spec.rewrite_args": SDK_CHANGES["rewrite_args"],
        "approval.approved": APPROVALS["source"],
        "approval.inferred_confirmed": APPROVALS["refund"],
        "repo.fixture": REPOS["shop"],
        "repo.github": REPOS["reports"],
        "repo_archive.github": c.RepoArchive(sha256=sha("sample: tarball"), base_sha="3f" * 20),
        "snapshot.fixture": verified.snapshot,
        "snapshot.with_skipped": snapshot(
            REPOS["reports"],
            {"reports/daily.py": REPORTS_PY},
            (
                c.SkippedFile(path=".env", code="secret_file", detail="Environment files are never read"),
                c.SkippedFile(path="data/dump.py", code="too_large", detail="2.4 MB; the limit is 1 MB"),
            ),
        ),
        "call_site.http": first,
        "scan_report.complete": verified.scan,
        "scan_report.incomplete": BUNDLES["report_only"].scan,
        "site_contract.passed": c.SiteContract(
            site_id=first.id, status="passed", detail="POST /payments accepts amount and payment_method"
        ),
        "plan.pull_request": verified.plan,
        "plan.patch_only": BUNDLES["patch_only"].plan,
        "plan.report_only": BUNDLES["report_only"].plan,
        "plan.no_action": c.Plan(
            snapshot_id=verified.snapshot.id,
            release_id=SDK_RELEASE.id,
            delivery_mode="no_action",
            reason="The scan is complete and found no affected site",
        ),
        "edit.codemod": verified.edits[1],
        "edit.model": draft.edits[1],
        "abstention.no_replacement": draft.abstentions[1],
        "check.passed": verified.verification.checks[0],
        "check.not_run": verified.verification.checks[9],
        "suite_result.passed": verified.verification.tests.after,
        "review_result.no_objection": draft.review,
        "review_result.not_run": BUNDLES["rejected"].review,
        "review_result.objections": c.ReviewResult(
            status="objections",
            objections=(
                c.Objection(
                    site_id=draft.scan.sites[2].id, code="wrong_value", detail="The value is still in seconds"
                ),
            ),
        ),
        "pull_request_draft.verified": pull_request(verified),
        "pull_request_draft.draft": pull_request(draft),
        "delivery_target.dry_run": c.DeliveryTarget(
            mode="dry_run", repo=REPOS["shop"], out_dir=".sma/runs/run_a1verified"
        ),
        "delivery_target.github": c.DeliveryTarget(mode="github", repo=REPOS["reports"]),
        "delivery.dry_run": details["verified"].delivery,
        "delivery.open": c.Delivery(
            change_key=c.compute_change_key(REPOS["reports"], RELEASE),
            mode="github",
            state="open",
            url="https://github.com/acme-snacks/reports/pull/12",
        ),
        "status_response.offline": c.StatusResponse(
            app_version="0.1.0",
            model=c.ModelStatus(
                available=False,
                model_id=MODEL,
                detail="No API key. Sites that need a model are listed, not fixed",
            ),
            publish=c.PublishStatus(mode="dry_run", detail="Dry run. Nothing is sent to GitHub"),
            test_execution="off",
            network=c.NetworkStatus(offline=True, files_fetched_at=at(-600)),
            kill_switch=c.KillSwitchState(engaged=False),
            tools=(
                c.ToolStatus(name="node", available=True, version="24.4.0"),
                c.ToolStatus(
                    name="oasdiff", available=False, detail="Blocked by Windows; used as a cross-check only"
                ),
            ),
        ),
        "status_response.ready": c.StatusResponse(
            app_version="0.1.0",
            model=c.ModelStatus(
                available=True, model_id=MODEL, detail="Used only where a repository allows it"
            ),
            publish=c.PublishStatus(mode="dry_run", detail="Dry run. Nothing is sent to GitHub"),
            test_execution="fixtures",
            network=c.NetworkStatus(offline=False),
            kill_switch=c.KillSwitchState(engaged=True, changed_at=T0),
            tools=(c.ToolStatus(name="node", available=True, version="24.4.0"),),
            active_run_id="run_g7running",
        ),
        "release_list_response.items": c.ReleaseListResponse(
            releases=(api_summary, release_summary(SDK_RELEASE, 2)), detections=(failed,)
        ),
        "release_list_response.outdated": c.ReleaseListResponse(
            releases=(api_summary,),
            outdated=(
                c.OutdatedRelease(
                    id="rel_" + "0" * 16,
                    provider="acmepay",
                    package="acmepay-api",
                    from_version=OLD,
                    to_version=NEW,
                    created_at=at(-60),
                    compared_again=False,
                ),
            ),
        ),
        "release_list_response.empty": c.ReleaseListResponse(releases=()),
        "release_detail.acmepay": c.ReleaseDetail(
            summary=api_summary,
            from_identity=RELEASE.from_identity,
            to_identity=RELEASE.to_identity,
            crosscheck_notes=RELEASE.crosscheck_notes,
            changes=tuple(change_view(key) for key in CHANGES),
        ),
        "detect_request.acmepay": c.DetectRequest(provider="acmepay", from_version=OLD, to_version=NEW),
        "detection.queued": c.Detection(id="det_queued0001", status="queued", **detection),
        "detection.finished": c.Detection(
            id="det_finished01", status="finished", release_id=RELEASE.id, **detection
        ),
        "detection.failed": failed,
        "decision_request.approve": c.DecisionRequest(
            decision="approve", fingerprint=CHANGES["refund"].fingerprint, confirm_replacement=True
        ),
        "change_view.approved": change_view("source"),
        "repo_list_response.items": c.RepoListResponse(repos=repos),
        "repo_list_response.empty": c.RepoListResponse(repos=()),
        "repo_patch.allow_model": c.RepoPatch(allow_model=True),
        "repo_view.fixture": repos[0],
        "run_create_request.shop": c.RunCreateRequest(repo_id=REPOS["shop"].id, release_id=RELEASE.id),
        "run_summary.queued": summary("shop", "run_h8queued00", "queued"),
        "run_list_response.items": c.RunListResponse(runs=tuple(item.run for item in details.values())),
        "run_list_response.empty": c.RunListResponse(runs=()),
        "eval_response.items": c.EvalResponse(latest=eval_report()),
        "eval_response.empty": c.EvalResponse(latest=None),
        "kill_switch_request.engage": c.KillSwitchRequest(engaged=True),
        "kill_switch_state.engaged": c.KillSwitchState(engaged=True, changed_at=T0),
        "error_response.stale_fingerprint": c.ErrorResponse(
            error=c.ErrorBody(code="stale_fingerprint", message="This change was edited. Review it again")
        ),
    }
    for name, bundle in BUNDLES.items():
        samples[f"run_bundle.{name}"] = bundle
        samples[f"pull_request_view.{name}"] = pull_request_view(name)
        if bundle.verification:
            samples[f"verification_report.{name}"] = bundle.verification
    samples |= {f"run_detail.{name}": detail for name, detail in details.items()}
    return samples


def render(model: c.Contract) -> str:
    return model.model_dump_json(indent=2) + "\n"


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    samples = build_samples()
    for name, model in samples.items():
        (OUT / f"{name}.json").write_text(render(model), encoding="utf-8", newline="\n")
    for path in OUT.glob("*.json"):
        if path.stem not in samples:
            path.unlink()
    print(f"wrote {len(samples)} files to {OUT}")


if __name__ == "__main__":
    main()
