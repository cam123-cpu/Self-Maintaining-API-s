"""Reviewed packs load, belong to the catalog, and quote pages that say so."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from sma.detect.catalog import FETCH_HOSTS, PRODUCTS, find_product, find_sources
from sma.errors import UnknownProvider
from sma.packs import PackChange, all_packs, find_pack

SPECS = Path(__file__).resolve().parents[3] / "fixtures" / "specs"


def test_every_pack_belongs_to_one_product() -> None:
    packs = all_packs()
    keys = [(pack.provider, pack.surface, pack.from_version, pack.to_version) for pack in packs]
    assert len(packs) == 14 and len(set(keys)) == len(keys)
    for pack in packs:
        assert find_product(pack.provider, pack.surface).package == pack.package


def test_acmepay_quotes_are_in_the_changelog() -> None:
    page = (SPECS / "acmepay" / "changelog.md").read_text(encoding="utf-8")
    quotes = [
        change.replacement.quote
        for pack in all_packs()
        if pack.provider == "acmepay"
        for change in pack.changes
        if change.replacement and change.replacement.quote
    ]
    assert len(quotes) == 7
    assert [quote for quote in quotes if quote not in page] == []


def test_a_pack_is_used_only_for_its_exact_versions() -> None:
    assert find_pack("stripe", "python_sdk", "15.6.2", "16.0.0") is not None
    assert find_pack("stripe", "python_sdk", "15.6.2", "16.0.1") is None


def test_transform_and_pointer_must_agree() -> None:
    entry = {
        "kind": "request.field_renamed",
        "location": {"method": "POST", "path": "/a", "pointer": "/other", "direction": "request"},
        "contract_effect": "breaking",
        "works_on": "both",
        "transform": {"type": "rename_request_field", "old_name": "x", "new_name": "y"},
    }
    with pytest.raises(ValidationError, match="different fields"):
        PackChange.model_validate(entry)


def test_catalog_addresses_are_https_on_allowed_hosts() -> None:
    urls = [file.url for product in PRODUCTS for file in product.files if file.url]
    assert urls and all(url.split("/")[0] == "https:" and url.split("/")[2] in FETCH_HOSTS for url in urls)


def test_find_sources() -> None:
    assert find_sources("acmepay", "4.2.0", "5.0.0")[0].surface == "python_sdk"
    for wrong in (("nobody", "1", "2"), ("acmepay", "2026-01-15", "5.0.0"), ("github", "1", "2")):
        with pytest.raises(UnknownProvider):
            find_sources(*wrong)
