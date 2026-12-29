import importlib
import re

import make_samples
import pytest

from sma import contracts as c
from sma.errors import ComposeError, SecretFound
from sma.publish import compose
from sma.publish.compose import _CHECK_TITLES

BUNDLES = make_samples.BUNDLES


def changed(name: str = "verified", **fields: object) -> c.RunBundle:
    return BUNDLES[name].model_copy(update=fields)


def outside_code(text: str) -> str:
    return re.sub(r"(?<!`)(`+)(?!`)(.*?)(?<!`)\1(?!`)", "", text, flags=re.S)


@pytest.mark.parametrize("name", ["verified", "draft"])
def test_body_lists_every_check(name: str) -> None:
    bundle = BUNDLES[name]
    draft = compose(bundle)
    assert bundle.verification is not None
    checked, unchecked = draft.body.split("## Not checked")
    for check in bundle.verification.checks:
        title = _CHECK_TITLES[check.name]
        assert draft.body.count(title) == 1
        assert (title in checked) == (check.status in ("passed", "failed"))
    assert draft.is_draft == (name == "draft")
    assert draft.patch == bundle.patch
    assert draft.branch == "sma/" + draft.change_key[:16]
    assert draft.body.rstrip().endswith(c.marker_for(draft.change_key))
    assert "Real requests" in unchecked


def test_titles_cover_every_check() -> None:
    assert tuple(_CHECK_TITLES) == c.CHECK_NAMES


def test_missing_check_fails() -> None:
    report = BUNDLES["verified"].verification
    assert report is not None
    short = report.model_copy(update={"checks": report.checks[:9] + report.checks[10:]})
    with pytest.raises(ComposeError, match="types_delta"):
        compose(changed(verification=short))


def test_check_that_did_not_run_is_never_shown_as_passed() -> None:
    body = compose(BUNDLES["verified"]).body
    line = next(line for line in body.splitlines() if "No new type errors" in line)
    assert "(not run)" in line and "passed" not in line


def test_allowed_failure_is_shown_loudly() -> None:
    line = next(x for x in compose(BUNDLES["draft"]).body.splitlines() if "Every affected place" in x)
    assert "**FAILED**" in line


def test_rows_say_who_wrote_the_code() -> None:
    body = compose(BUNDLES["draft"]).body
    change = "Request field `source` becomes `payment_method` in `POST /payments`"
    assert f"| `src/checkout.ts:5` | {change} | codemod |" in body
    assert "`src/checkout.ts:14`" in body and "AI-written" in body
    assert "- `src/checkout.ts:24`: The provider removed" in body


def test_ai_review_that_did_not_run_is_named() -> None:
    missing = compose(changed("draft", review=None)).body.split("## Not checked")[1]
    assert "Second AI review" in missing
    review = c.ReviewResult(status="not_run", not_run_reason="No money left")
    assert "No money left" in compose(changed("draft", review=review)).body
    assert "Second AI review" not in compose(BUNDLES["verified"]).body


@pytest.mark.parametrize("name", ["patch_only", "report_only", "rejected"])
def test_other_outcomes_are_refused(name: str) -> None:
    with pytest.raises(ComposeError, match=name):
        compose(BUNDLES[name])


def test_objection_stops_the_pull_request() -> None:
    site = BUNDLES["draft"].edits[0].site_id
    objection = c.Objection(site_id=site, code="wrong_value", detail="x")
    with pytest.raises(ComposeError):
        compose(changed("draft", review=c.ReviewResult(status="objections", objections=(objection,))))


HOSTILE = (
    "x` @octocat Fixes #1 <img src=https://canary.example/x> <!-- hi --> </details> "
    "[a](javascript:alert(1)) | passed | \n## Checked\n![i](https://canary.example/i.png) www.evil.example"
)


def test_hostile_text_is_inert_everywhere() -> None:
    bundle = BUNDLES["draft"]
    report = bundle.verification
    assert report is not None
    checks = tuple(
        check.model_copy(update={"detail": HOSTILE, "command": HOSTILE}) for check in report.checks
    )
    release = bundle.release.model_copy(
        update={"package": HOSTILE, "from_version": HOSTILE, "to_version": HOSTILE}
    )
    sites = tuple(site.model_copy(update={"path": HOSTILE, "target": HOSTILE}) for site in bundle.scan.sites)
    skipped = (c.SkippedFile(path=HOSTILE, code="parse_error", detail=HOSTILE),)
    draft = compose(
        bundle.model_copy(
            update={
                "release": release,
                "verification": report.model_copy(update={"checks": checks}),
                "scan": bundle.scan.model_copy(
                    update={"sites": sites, "skipped": skipped, "complete": False}
                ),
                "abstentions": tuple(a.model_copy(update={"detail": HOSTILE}) for a in bundle.abstentions),
            }
        )
    )
    body = draft.body.replace(c.marker_for(draft.change_key), "")
    rest = re.sub(r"<https://docs\.acmepay\.example/[a-z0-9/-]+>", "", outside_code(body))
    assert not re.search(r"@|#\d|<|javascript:|canary|www\.|!\[|\]\(", rest), rest
    assert body.count("\n## Checked") == 1
    assert re.fullmatch(r"[A-Za-z0-9 ._/+-]+", draft.title)


def with_source(url: str, basis: str = "provider_quote") -> c.RunBundle:
    bundle = BUNDLES["verified"]
    changes = tuple(
        change
        if change.replacement is None
        else change.model_copy(
            update={"replacement": change.replacement.model_copy(update={"source_url": url, "basis": basis})}
        )
        for change in bundle.release.changes
    )
    return changed(release=bundle.release.model_copy(update={"changes": changes}))


def test_links_only_to_the_provider() -> None:
    assert "<https://docs.acmepay.example/changelog/2026-10-01>" in compose(BUNDLES["verified"]).body
    assert "Source: `https://evil.example/x`" in compose(with_source("https://evil.example/x")).body
    assert (
        "<https://guide.example/x>" in compose(with_source("https://guide.example/x", "reviewed_pack")).body
    )


def test_secret_in_outgoing_text() -> None:
    secret = "gh" + "p_" + "a1B2c3" * 6
    with pytest.raises(SecretFound) as caught:
        compose(changed(patch=BUNDLES["verified"].patch + f"+token = '{secret}'\n"))
    assert secret not in str(caught.value) and "github_token" in str(caught.value)


def test_incomplete_scan_is_stated() -> None:
    scan = BUNDLES["draft"].scan
    skipped = tuple(c.SkippedFile(path=f"f{i}.py", code="timeout", detail="x") for i in range(25))
    body = compose(
        changed("draft", scan=scan.model_copy(update={"skipped": skipped, "complete": False}))
    ).body
    assert "scan is not complete" in body and "`f19.py`" in body and "`f20.py`" not in body
    assert "5 more files were not scanned" in body


def test_long_lists_are_cut_with_a_count_and_text_has_a_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    module = importlib.import_module("sma.publish.compose")
    monkeypatch.setattr(module, "MAX_ROWS", 1)
    body = compose(BUNDLES["draft"]).body
    assert "| 1 more places | See the diff | |" in body and "- 1 more places" in body
    monkeypatch.setattr(module, "MAX_BODY", 100)
    with pytest.raises(ComposeError, match="too long"):
        compose(BUNDLES["draft"])


def test_files_and_base_come_from_the_bundle() -> None:
    draft = compose(BUNDLES["verified"])
    assert [file.path for file in draft.files] == ["app/payments.py"]
    assert draft.files[0].before_sha256 != draft.files[0].after_sha256
    assert compose(BUNDLES["verified"]) == draft
