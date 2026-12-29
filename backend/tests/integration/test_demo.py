"""The real modules together: detect, scan, fix, verify and deliver, offline and without keys."""

import shutil
from collections.abc import Callable
from pathlib import Path

import pytest

from sma import __main__ as cli
from sma.config import load_settings
from sma.contracts import RunBundle, RunSummary
from sma.pipeline import load_state

FIXTURES = Path(__file__).parents[3] / "fixtures" / "repos"
LIVE_TEST = """import requests

from shop.payments import API, HEADERS


def test_live():
    assert requests.get(f"{API}/payments/pay_1", headers=HEADERS, timeout=10).json()["fee"] >= 0
"""

Sma = Callable[..., int]


@pytest.fixture
def sma(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Sma:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("SMA_DATA_DIR", str(tmp_path / "data"))
    return lambda *args: cli.main(list(args))


def _results() -> dict[str, tuple[RunSummary, RunBundle]]:
    with cli.open_app(load_settings(), jobs=False) as app:
        found = {}
        for record in app.db.runs():
            bundle = load_state(app.db, record).bundle()
            assert bundle is not None
            found[record.summary.repo_name] = (record.summary, bundle)
        return found


def test_the_demo_fixes_both_shops_and_leaves_one_call_to_a_person(sma: Sma) -> None:
    assert sma("demo") == 0
    results = _results()
    fixed = {name: {edit.path for edit in bundle.edits} for name, (_, bundle) in results.items()}
    assert fixed == {"snack-shop-py": {"shop/payments.py"}, "snack-shop-ts": {"src/payments.ts"}}
    for summary, bundle in results.values():
        assert summary.outcome == "draft_pull_request"
        assert summary.label == "not_verified"
        assert sorted(item.code for item in bundle.abstentions) == ["model_not_allowed", "pin_blocked"]


def test_an_affected_call_in_a_test_file_does_not_cost_the_whole_patch(sma: Sma, tmp_path: Path) -> None:
    shop = tmp_path / "shop"
    shutil.copytree(FIXTURES / "snack-shop-py", shop)
    (shop / "tests" / "test_live.py").write_text(LIVE_TEST, encoding="utf-8")
    assert sma("demo") == 0
    assert sma("repo", "add", "live", "--path", str(shop), "--allow-unverified-draft") == 0
    release_id = next(iter(_results().values()))[1].release.id
    assert sma("run", "repo_live", release_id) == 0
    summary, bundle = _results()["live"]
    assert summary.outcome == "draft_pull_request"
    assert {edit.path for edit in bundle.edits} == {"shop/payments.py"}
    sites = {site.id: site.path for site in bundle.scan.sites}
    left = {sites[item.site_id] for item in bundle.abstentions if "tests are never edited" in item.detail}
    assert left == {"tests/test_live.py"}
