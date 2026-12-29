import base64
import json
import re
from pathlib import Path

import make_samples
import pytest
from pydantic import ValidationError

from sma import contracts as c

ROOT = Path(__file__).resolve().parents[3]
SAMPLES = make_samples.build_samples()
SHA = "a" * 64
URL = "https://example.com/changelog"


def model_for(stem: str) -> type[c.Contract]:
    return getattr(c, "".join(part.capitalize() for part in stem.split(".")[0].split("_")))


def changed(sample: str, **fields) -> dict:
    """A sample as plain data, with some top-level fields replaced."""
    return SAMPLES[sample].model_dump(mode="json") | fields


def rejects(model: type[c.Contract], data: dict, message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        model.model_validate(data)


# --- Samples ---


@pytest.mark.parametrize("name", sorted(SAMPLES))
def test_sample_file_validates_and_round_trips(name: str, samples_dir: Path) -> None:
    text = (samples_dir / f"{name}.json").read_bytes().decode("utf-8")
    model = model_for(name).model_validate_json(text)
    assert model == SAMPLES[name]
    assert make_samples.render(model) == text, "run python scripts/make_samples.py"
    assert "\r" not in text


def test_no_extra_sample_files(samples_dir: Path) -> None:
    assert {path.stem for path in samples_dir.glob("*.json")} == set(SAMPLES)


def test_every_contract_appears_in_a_sample() -> None:
    seen: set[type] = set()

    def walk(value: object) -> None:
        if isinstance(value, c.Contract):
            seen.add(type(value))
            for name in type(value).model_fields:
                walk(getattr(value, name))
        elif isinstance(value, tuple):
            for item in value:
                walk(item)

    for sample in SAMPLES.values():
        walk(sample)
    every = {
        value for value in vars(c).values() if isinstance(value, type) and issubclass(value, c.Contract)
    } - {c.Contract, c.ChangeBody}
    # `undefined` arguments are covered by the Stripe case below.
    assert {model.__name__ for model in every - seen} == {"UndefinedArg"}


def test_story_has_every_kind_of_run() -> None:
    outcomes = {name: c.decide_outcome(bundle) for name, bundle in make_samples.BUNDLES.items()}
    assert outcomes == {
        "verified": "pull_request",
        "draft": "draft_pull_request",
        "patch_only": "patch_only",
        "report_only": "report_only",
        "rejected": "rejected",
    }
    labels = {name: b.verification.label for name, b in make_samples.BUNDLES.items() if b.verification}
    assert labels == {
        "verified": "verified",
        "draft": "partly_verified",
        "patch_only": "not_verified",
        "rejected": "rejected",
    }


def test_sample_offsets_point_at_the_code() -> None:
    texts = {
        "app/payments.py": make_samples.SHOP_PY,
        "src/checkout.ts": make_samples.SHOP_TS,
        "ledger/refunds.py": make_samples.LEDGER_PY,
        "reports/daily.py": make_samples.REPORTS_PY,
        "src/links.ts": make_samples.LINKS_TS,
    }
    for bundle in make_samples.BUNDLES.values():
        for site in bundle.scan.sites:
            data = texts[site.path].encode()
            assert data[: site.start_byte].count(b"\n") + 1 == site.line
            assert data[: site.end_byte].count(b"\n") + 1 == site.end_line
        for edit in bundle.edits:
            site = next(site for site in bundle.scan.sites if site.id == edit.site_id)
            assert site.window.start_byte <= edit.start_byte <= edit.end_byte <= site.window.end_byte


def test_fixed_sites_show_the_change() -> None:
    for sample in SAMPLES.values():
        if isinstance(sample, c.RunDetail):
            assert all(site.code_before != site.code_after for site in sample.sites)


# --- The ten deterministic cases of section 11 ---


def sdk_case(surface: str, kind: str, symbol: tuple, transform: c.Contract) -> c.ChangeBody:
    module, name, symbol_kind, access = symbol
    return c.ChangeBody(
        release_id="rel_" + "0" * 16,
        surface=surface,
        kind=kind,
        location=c.ChangeLocation(
            symbol=c.SymbolRef(module=module, name=name, kind=symbol_kind, access=(access,))
        ),
        contract_effect="breaking",
        basis="reviewed_pack",
        replacement=c.Replacement(target="see the guide", basis="reviewed_pack", source_url=URL),
        transform=transform,
        works_on="new_only",
        evidence=(c.Evidence(source="pack", sha256=SHA),),
    )


def github_case(kind: str, transform: c.Contract, **location) -> c.ChangeBody:
    return c.ChangeBody(
        release_id="rel_" + "0" * 16,
        surface="openapi",
        kind=kind,
        location=c.ChangeLocation(**location),
        contract_effect="conditional",
        basis="diff",
        replacement=c.Replacement(
            target="see the guide", basis="provider_quote", quote="use it", source_url=URL
        ),
        transform=transform,
        works_on="new_only" if isinstance(transform, c.SetVersionPin) else "both",
        evidence=(c.Evidence(source="new_spec", sha256=SHA),),
    )


RENAMED, SIGNATURE = "sdk.symbol_removed_or_renamed", "sdk.signature_changed"
TEN_CASES: dict[str, list[c.ChangeBody]] = {
    "github-api-2026-assignee": [
        github_case(
            "request.field_removed",
            c.RenameRequestField(old_name="assignee", new_name="assignees", wrap="list"),
            method="POST",
            path="/repos/{owner}/{repo}/issues",
            pointer="/assignee",
            direction="request",
        ),
        github_case(
            "server.changed",
            c.SetVersionPin(
                pin="http_header",
                name="X-GitHub-Api-Version",
                from_values=("2022-11-28",),
                to_value="2026-03-10",
            ),
        ),
    ],
    "github-api-2026-rate": [
        github_case(
            "response.field_removed",
            c.MoveResponseField(from_path=("rate",), to_path=("resources", "core")),
            method="GET",
            path="/rate_limit",
            pointer="/rate",
            direction="response",
        )
    ],
    "stripe-py-v16-reversal-rename": [
        sdk_case(
            "python_sdk",
            RENAMED,
            ("stripe", "Reversal", "class", "stripe:Reversal"),
            c.RenameSymbol(new_name="TransferReversal"),
        )
    ],
    "stripe-py-v16-positional-path": [
        sdk_case(
            "python_sdk",
            SIGNATURE,
            (
                "stripe",
                "CustomerService.retrieve",
                "method",
                "stripe:StripeClient().v1.customers.retrieve",
            ),
            c.RewriteArgs(
                old_args=(c.OldArg(ref="customer", keyword="customer"),),
                new_args=(c.PassArg(ref="customer"),),
                keep_keywords=("params", "options"),
            ),
        )
    ],
    "twilio-py-v8-ssml": [
        sdk_case(
            "python_sdk",
            RENAMED,
            (
                "twilio.twiml.voice_response",
                f"Say.{old}",
                "method",
                f"twilio.twiml.voice_response:VoiceResponse().say().{old}",
            ),
            c.RenameSymbol(new_name=new),
        )
        for old, new in (("ssml_emphasis", "emphasis"), ("ssml_break", "break_"))
    ],
    "openai-node-v5-del": [
        sdk_case(
            "ts_sdk",
            RENAMED,
            ("openai/resources/files", "Files.del", "method", "openai:default().files.del"),
            c.RenameSymbol(new_name="delete"),
        )
    ],
    "openai-node-v5-path-params": [
        sdk_case(
            "ts_sdk",
            SIGNATURE,
            (
                "openai/resources/vector-stores/files",
                "Files.retrieve",
                "method",
                "openai:default().vectorStores.files.retrieve",
            ),
            c.RewriteArgs(
                old_args=(
                    c.OldArg(ref="store", position=0, value="string"),
                    c.OldArg(ref="file", position=1, value="string"),
                    c.OldArg(ref="options", position=2, required=False),
                ),
                new_args=(
                    c.PassArg(ref="file"),
                    c.ObjectArg(entries=(c.ObjectEntry(key="vector_store_id", ref="store"),)),
                    c.PassArg(ref="options"),
                ),
            ),
        )
    ],
    "stripe-node-v22-options-last": [
        sdk_case(
            "ts_sdk",
            SIGNATURE,
            ("stripe", "Stripe.CustomersResource.retrieve", "method", "stripe:default().customers.retrieve"),
            c.RewriteArgs(
                old_args=(
                    c.OldArg(ref="id", position=0, value="string"),
                    c.OldArg(
                        ref="options",
                        position=1,
                        value="object",
                        object_keys=("apiKey", "idempotencyKey", "stripeAccount", "timeout"),
                    ),
                ),
                new_args=(c.PassArg(ref="id"), c.UndefinedArg(), c.PassArg(ref="options")),
            ),
        )
    ],
    "stripe-node-v23-error-type": [
        sdk_case(
            "ts_sdk",
            RENAMED,
            ("stripe", "Stripe.ErrorType", "namespace", "stripe:default.ErrorType"),
            c.RenameSymbol(new_name="errors"),
        )
    ],
    "twilio-node-v4-ssml": [
        sdk_case(
            "ts_sdk",
            RENAMED,
            (
                "twilio/lib/twiml/VoiceResponse",
                "Say.ssmlEmphasis",
                "method",
                "twilio:default.twiml.VoiceResponse().say().ssmlEmphasis",
            ),
            c.RenameSymbol(new_name="emphasis"),
        )
    ],
}


def test_the_ten_cases_are_expressible() -> None:
    cases = json.loads((ROOT / "docs/research/change_cases.json").read_text(encoding="utf-8"))
    by_id = {case["id"]: case for case in cases}
    assert len(TEN_CASES) == 10
    for case_id, bodies in TEN_CASES.items():
        case = by_id[case_id]
        assert case["deterministic"]
        for body in bodies:
            change = c.make_change(body)
            assert c.ChangeSpec.model_validate_json(change.model_dump_json()) == change
        # Every name the transform needs is in the documented old and new code.
        transform = bodies[0].transform
        if isinstance(transform, c.RenameSymbol):
            assert bodies[0].location.symbol.name.split(".")[-1] in case["old"]
            assert transform.new_name in case["new"]
        elif isinstance(transform, c.RenameRequestField):
            assert transform.old_name in case["old"] and transform.new_name in case["new"]
        elif isinstance(transform, c.MoveResponseField):
            assert all(f"['{key}']" in case["new"] for key in transform.to_path)


# --- Invariants ---


def test_models_are_frozen_and_closed() -> None:
    edit = SAMPLES["edit.codemod"]
    with pytest.raises(ValidationError):
        edit.path = "other.py"
    rejects(c.Edit, changed("edit.codemod", surprise=1), "Extra inputs")


@pytest.mark.parametrize(
    "path", ["", "/etc/x", "../x", "a/../b", "a//b", "./a", "a\\b", "C:/x", "a.py:stream", "a\nb"]
)
def test_unsafe_paths(path: str) -> None:
    rejects(c.Edit, changed("edit.codemod", path=path), "path")


@pytest.mark.parametrize("value", ["", "A" * 64, "a" * 63, "g" * 64, "a" * 64 + "\n"])
def test_sha256_format(value: str) -> None:
    rejects(c.Edit, changed("edit.codemod", file_sha256=value), "file_sha256")


def test_spans() -> None:
    rejects(c.Span, {"start_byte": 5, "end_byte": 4}, "after end_byte")
    rejects(c.Span, {"start_byte": -1, "end_byte": 4}, "start_byte")
    site = SAMPLES["call_site.http"]
    rejects(c.CallSite, changed("call_site.http", end_byte=site.start_byte), "empty")
    rejects(c.CallSite, changed("call_site.http", end_line=1), "end_line")
    small = {"start_byte": site.start_byte + 1, "end_byte": site.end_byte}
    rejects(c.CallSite, changed("call_site.http", window=small), "enclose")


def test_edit_replacement() -> None:
    assert SAMPLES["edit.codemod"].replacement == b'"payment_method"'
    rejects(c.Edit, changed("edit.codemod", replacement_b64="not base64!"), "base64")
    rejects(c.Edit, changed("edit.codemod", replacement_b64="YR=="), "canonical")
    rejects(c.Edit, changed("edit.codemod", start_byte=1, end_byte=1, replacement_b64=""), "nothing")
    text = "é\r\n😀".encode()
    assert base64.b64decode(c.encode_replacement(text)) == text


def test_replacement_fields() -> None:
    rejects(c.Replacement, {"target": "x", "basis": "provider_quote", "source_url": URL}, "quote")
    rejects(
        c.Replacement, {"target": "x", "basis": "provider_quote", "quote": " ", "source_url": URL}, "quote"
    )
    rejects(c.Replacement, {"target": "x", "basis": "reviewed_pack"}, "source_url")
    rejects(c.Replacement, {"target": "x", "basis": "inferred", "quote": "we think"}, "inferred")
    rejects(
        c.Replacement,
        {"target": "x", "basis": "reviewed_pack", "source_url": "http://example.com"},
        "source_url",
    )


def body_with(sample: str, **fields) -> dict:
    data = changed(sample, **fields)
    del data["id"], data["fingerprint"]
    return data


@pytest.mark.parametrize(
    ("sample", "fields", "message"),
    [
        ("rename_request_field", {"basis": "prose"}, "prose"),
        ("rename_request_field", {"replacement": None}, "stated replacement"),
        ("rename_request_field", {"contract_effect": "unknown"}, "effect"),
        ("rename_request_field", {"kind": "auth.changed"}, "does not apply"),
        ("rename_request_field", {"evidence": []}, "evidence"),
        ("rename_request_field", {"location": {"method": "POST", "path": "/x"}}, "direction"),
        ("move_response_field", {"location": {"direction": "response"}}, "method and path"),
        ("rename_symbol", {"location": {}}, "location.symbol"),
        ("rename_symbol", {"surface": "openapi"}, "no symbol"),
        ("rename_symbol", {"transform": {"type": "rename_symbol", "new_name": "del"}}, "equals the old"),
        ("rewrite_args", {"surface": "python_sdk"}, "only in TypeScript"),
        ("set_version_pin", {"works_on": "both"}, "new_only"),
        ("set_version_pin", {"transform": {"type": "run_shell"}}, "union_tag|does not match any"),
    ],
)
def test_change_rules(sample: str, fields: dict, message: str) -> None:
    rejects(c.ChangeBody, body_with(f"change_spec.{sample}", **fields), message)


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"new_args": [{"type": "pass", "ref": "payment"}]}, "exactly once"),
        (
            {"new_args": [{"type": "pass", "ref": "other"}, {"type": "pass", "ref": "payment"}]},
            "exactly once",
        ),
        ({"old_args": [{"ref": "payment"}]}, "position or a keyword"),
        ({"old_args": [{"ref": "payment", "position": 0, "value": "object"}]}, "object_keys"),
        ({"old_args": [{"ref": "a", "position": 0}, {"ref": "b", "position": 0}]}, "position"),
    ],
)
def test_rewrite_args_rules(fields: dict, message: str) -> None:
    transform = SAMPLES["change_spec.rewrite_args"].transform.model_dump(mode="json")
    rejects(c.RewriteArgs, transform | fields, message)


def test_response_move_takes_no_array_index() -> None:
    rejects(c.MoveResponseField, {"from_path": ["a"], "to_path": ["items", 0, "a"]}, "to_path")
    rejects(c.MoveResponseField, {"from_path": ["a"], "to_path": ["items", "*"]}, "container")


def test_fingerprint_binds_the_approval() -> None:
    change = SAMPLES["change_spec.rename_request_field"]
    approval = SAMPLES["approval.approved"]
    assert approval.permits(change)
    data = body_with("change_spec.rename_request_field")
    data["transform"]["new_name"] = "attacker_field"
    edited = c.make_change(c.ChangeBody.model_validate(data))
    assert edited.id == change.id
    assert edited.fingerprint != change.fingerprint
    assert not approval.permits(edited)
    rejects(c.ChangeSpec, data | {"id": change.id, "fingerprint": change.fingerprint}, "fingerprint")
    rejects(c.ChangeSpec, changed("change_spec.prose", id="chg_" + "0" * 16), "id does not match")


def test_approval_needs_confirmation_of_an_inferred_replacement() -> None:
    change = SAMPLES["change_spec.inferred"]
    approval = SAMPLES["approval.inferred_confirmed"]
    assert approval.permits(change)
    assert not approval.model_copy(update={"replacement_confirmed": False}).permits(change)
    assert not approval.model_copy(update={"decision": "reject"}).permits(change)


def test_change_key() -> None:
    repo, release = SAMPLES["repo.fixture"], SAMPLES["release.openapi"]
    key = c.compute_change_key(repo, release)
    assert re.fullmatch(r"[0-9a-f]{64}", key)
    assert key == c.compute_change_key(repo.model_copy(update={"name": "renamed"}), release)
    assert key != c.compute_change_key(repo.model_copy(update={"base_branch": "dev"}), release)
    assert key != c.compute_change_key(repo, release.model_copy(update={"to_version": "x"}))


def test_snapshot_rules() -> None:
    data = changed("snapshot.fixture")
    file = data["files"][0]
    rejects(c.Snapshot, data | {"files": [file | {"path": "b"}, file | {"path": "a"}]}, "sorted")
    rejects(c.Snapshot, data | {"files": [file | {"path": "A"}, file | {"path": "a"}]}, "ignoring case")
    rejects(c.Snapshot, data | {"files": [file | {"sha256": SHA}]}, "id does not match")


def test_scan_with_skipped_files_is_not_complete() -> None:
    rejects(c.ScanReport, changed("scan_report.incomplete", complete=True), "not complete")


def test_plan_rules() -> None:
    rejects(c.Plan, changed("plan.pull_request", delivery_mode="report_only"), "report_only")
    rejects(c.Plan, changed("plan.pull_request", delivery_mode="patch_only"), "required_upgrade")
    rejects(c.Plan, changed("plan.report_only", delivery_mode="no_action"), "no affected sites")
    rejects(c.Plan, changed("plan.report_only", delivery_mode="pull_request"), "at least one site")
    data = changed("plan.pull_request")
    data["routes"][1] |= {"route": "report", "reason": "side_effects"}
    rejects(c.Plan, data, "every site is fixed")
    rejects(c.SiteRoute, data["routes"][0] | {"route": "report"}, "reason")


def test_abstention_needs_code_and_detail() -> None:
    rejects(c.Abstention, {"site_id": "site_" + "0" * 16, "detail": "x"}, "code")
    rejects(c.Abstention, changed("abstention.no_replacement", code=""), "code")
    rejects(c.Abstention, changed("abstention.no_replacement", detail="  "), "blank")


def test_check_needs_evidence() -> None:
    rejects(c.Check, {"name": "parses", "status": "passed", "detail": ""}, "detail")
    rejects(c.Check, {"name": "parses", "status": "passed", "detail": " \n"}, "blank")
    rejects(c.Check, {"name": "tests_after", "status": "passed", "detail": "ok"}, "command")
    rejects(c.Check, {"name": "vibes", "status": "passed", "detail": "ok"}, "name")


def report_with(name: str, sample: str = "verified", **check) -> dict:
    data = changed(f"verification_report.{sample}")
    for item in data["checks"]:
        if item["name"] == name:
            item |= check
    return data


def test_report_holds_every_check_once() -> None:
    data = changed("verification_report.verified")
    rejects(c.VerificationReport, data | {"checks": data["checks"][:-1]}, "CHECK_NAMES")
    rejects(c.VerificationReport, data | {"checks": [*data["checks"], data["checks"][0]]}, "CHECK_NAMES")


@pytest.mark.parametrize("name", c.NO_PR_CHECKS)
def test_failed_blocking_check_is_always_rejected(name: str) -> None:
    for label in ("verified", "partly_verified", "not_verified"):
        rejects(c.VerificationReport, report_with(name, status="failed") | {"label": label}, "higher than")
    c.VerificationReport.model_validate(report_with(name, status="failed") | {"label": "rejected"})


@pytest.mark.parametrize("name", c.MUST_PASS_CHECKS)
@pytest.mark.parametrize("status", ["inconclusive", "not_run"])
def test_unfinished_gate_check_is_rejected(name: str, status: str) -> None:
    rejects(c.VerificationReport, report_with(name, status=status) | {"label": "not_verified"}, "higher than")


def test_label_never_exceeds_the_evidence() -> None:
    rejects(c.VerificationReport, changed("verification_report.draft", label="verified"), "higher than")
    rejects(
        c.VerificationReport, changed("verification_report.verified", has_model_edits=True), "higher than"
    )
    rejects(c.VerificationReport, report_with("sites_resolved", status="failed"), "higher than")
    rejects(c.VerificationReport, report_with("tests_after", status="not_run"), "higher than")
    # Lowering a label is always allowed.
    c.VerificationReport.model_validate(changed("verification_report.verified", label="not_verified"))


def test_test_evidence() -> None:
    data = changed("verification_report.verified")
    rejects(c.VerificationReport, data | {"tests": None}, "without test results")
    broken = changed("verification_report.verified")
    broken["tests"]["after"]["cases"][0]["status"] = "failed"
    rejects(c.VerificationReport, broken, "broke")
    fewer = changed("verification_report.verified")
    fewer["tests"]["after"]["cases"].pop()
    rejects(c.VerificationReport, fewer, "disappeared")
    empty = changed("verification_report.verified")
    empty["tests"]["before"]["cases"] = empty["tests"]["after"]["cases"] = []
    rejects(c.VerificationReport, empty, "zero passing")
    skipped = changed("verification_report.verified")
    skipped["sites"][0]["executed"] = False
    rejects(c.VerificationReport, skipped, "not executed")
    contract = changed("verification_report.verified")
    contract["sites"][0]["contract"] = "inconclusive"
    rejects(c.VerificationReport, contract, "new_contract")


def test_bundle_accounts_for_every_site() -> None:
    data = changed("run_bundle.draft")
    rejects(c.RunBundle, data | {"abstentions": data["abstentions"][:1]}, "every site")
    rejects(c.RunBundle, data | {"approvals": []}, "matching approval")
    rejects(c.RunBundle, data | {"repo": data["repo"] | {"allow_model": False}}, "allow_model")
    rejects(c.RunBundle, data | {"patch": data["patch"] + " "}, "another patch")
    rejects(c.RunBundle, data | {"verification": None}, "verification report")
    other = [data["abstentions"][0] | {"code": "side_effects"}, data["abstentions"][1]]
    rejects(c.RunBundle, data | {"abstentions": other}, "reason in the plan")


def test_codemod_edits_only_exact_sites() -> None:
    data = changed("run_bundle.verified")
    data["scan"]["sites"][1]["confidence"] = "probable"
    rejects(c.RunBundle, data, "only exact sites")


def test_objection_stops_the_pull_request() -> None:
    draft = make_samples.BUNDLES["draft"]
    objected = draft.model_copy(update={"review": SAMPLES["review_result.objections"]})
    assert c.decide_outcome(objected) == "report_only"


def test_unverified_patch_needs_opt_in_for_a_draft() -> None:
    bundle = make_samples.BUNDLES["verified"]
    report = bundle.verification.model_copy(update={"label": c.VerificationLabel.NOT_VERIFIED})
    bundle = bundle.model_copy(update={"verification": report})
    assert c.decide_outcome(bundle) == "patch_only"
    repo = bundle.repo.model_copy(update={"allow_unverified_draft": True})
    assert c.decide_outcome(bundle.model_copy(update={"repo": repo})) == "draft_pull_request"


def test_pull_request_and_delivery_rules() -> None:
    rejects(c.PullRequestDraft, changed("pull_request_draft.draft", branch="main"), "branch")
    rejects(c.PullRequestDraft, changed("pull_request_draft.draft", body="hello"), "marker")
    rejects(c.PullRequestDraft, changed("pull_request_draft.draft", title="a\nb"), "title")
    rejects(c.Delivery, changed("delivery.dry_run", state="open"), "dry run")
    rejects(c.Delivery, changed("delivery.open", url=None), "needs a URL")
    rejects(c.Delivery, changed("delivery.open", url="https://evil.example/pull/1"), "url")
    rejects(c.DeliveryTarget, {"mode": "github", "repo": changed("repo.fixture")}, "does not allow")


def test_web_api_cannot_widen_permissions() -> None:
    rejects(c.RepoPatch, {"allow_publish": True}, "Extra inputs")
    rejects(c.RepoPatch, {}, "nothing to change")
    rejects(c.Repo, changed("repo.fixture", allow_publish=True), "only a GitHub")
    rejects(c.Repo, changed("repo.fixture", numeric_id=5), "numeric_id")


def test_run_state_rules() -> None:
    rejects(c.RunDetail, changed("run_detail.tool_error", error=None), "tool_error")
    rejects(c.RunSummary, changed("run_summary.queued", status="finished"), "outcome")
    data = changed("run_detail.report_only")
    rejects(c.SiteView, data["sites"][0] | {"abstention": None}, "abstention")
    rejects(c.SiteView, data["sites"][2] | {"group": "left_alone"}, "needs_model")


# --- The Node worker's document ---


def test_worker_protocol_examples_match_the_contracts() -> None:
    text = (ROOT / "docs/TSWORKER_PROTOCOL.md").read_text(encoding="utf-8")
    blocks = {
        name: json.loads(body.replace("<sha256>", SHA))
        for name, body in re.findall(r"```json (\S+)\n(.*?)```", text, re.S)
    }
    assert set(blocks) == {
        "request",
        "reply",
        "scan-result",
        "codemod-result",
        "contract-result",
        "types-result",
    }
    first_scan = json.loads(re.search(r"```json scan-result\n(.*?)```", text, re.S)[1])
    for site in first_scan["sites"]:
        site_id = c.compute_site_id(site["change_id"], site["path"], site["start_byte"], site["end_byte"])
        c.CallSite.model_validate(site | {"id": site_id})
    for skipped in first_scan["skipped"]:
        c.SkippedFile.model_validate(skipped)
    for result in blocks["codemod-result"]["results"]:
        assert bool(result["edits"]) != bool(result["abstention"])
        for edit in result["edits"]:
            c.Edit.model_validate(edit)
        if result["abstention"]:
            c.Abstention.model_validate(result["abstention"])
