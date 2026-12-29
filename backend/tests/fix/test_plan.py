from collections.abc import Sequence
from datetime import timedelta
from typing import Any

import pytest

from sma.contracts import (
    Abstention,
    CallSite,
    DetectedVersion,
    MoveResponseField,
    Plan,
    Release,
    RenameRequestField,
    RenameSymbol,
    Replacement,
    ScanReport,
    SetVersionPin,
    Span,
    compute_site_id,
)
from sma.fix import plan
from tests.scan.builders import NOW, approve, header_pin, http, release, repo, symbol

FIELD = http("request.field_renamed", "POST", "/a", "/x", RenameRequestField(old_name="x", new_name="y"))
MOVE = http(
    "response.field_removed",
    "GET",
    "/a",
    "/x",
    MoveResponseField(from_path=("x",), to_path=("y",)),
    works_on="new_only",
)
MANUAL = http("request.field_removed", "POST", "/b", "/z")
PIN = header_pin("V", "1.0.0", "2.0.0")
SDK = symbol("acme", "Old", ["acme:Old"], RenameSymbol(new_name="New"), "class")
OPTION = symbol(
    "acme",
    "Client",
    ["acme:Client"],
    SetVersionPin(pin="client_option", name="version", from_values=("1",), to_value="2"),
    "class",
)
INFERRED = FIELD | {"replacement": Replacement(target="y", basis="inferred")}


def site(rel: Release, index: int, start: int, end: int, confidence: str = "exact") -> CallSite:
    change = rel.changes[index]
    return CallSite(
        id=compute_site_id(change.id, "a.py", start, end),
        change_id=change.id,
        language="python",
        path="a.py",
        start_byte=start,
        end_byte=end,
        line=1,
        end_line=1,
        target="x",
        confidence=confidence,  # type: ignore[arg-type]
        reason="r",
        window=Span(start_byte=0, end_byte=1000),
    )


def report(
    rel: Release, sites: Sequence[CallSite], version: str | None = None, complete: bool = True
) -> ScanReport:
    detected = DetectedVersion(value=version, source="manifest", path="m") if version else None
    return ScanReport(
        snapshot_id="snap_" + "0" * 16,
        release_id=rel.id,
        detected_version=detected,
        sites=tuple(sites),
        complete=complete,
    )


def make(
    changes: Sequence[dict[str, Any]],
    version: str | None = "1.0.0",
    complete: bool = True,
    surface: str = "openapi",
    confidence: str = "exact",
    abstain: Sequence[int] = (),
) -> Plan:
    rel = release(surface, changes)
    sites = [site(rel, index, index * 10, index * 10 + 5, confidence) for index in range(len(changes))]
    gave_up = [Abstention(site_id=sites[index].id, code="side_effects", detail="d") for index in abstain]
    return plan(
        report(rel, sites, version, complete), rel, [approve(c) for c in rel.changes], repo(), False, gave_up
    )


def reasons(result: Plan) -> list[str]:
    return [route.reason for route in result.routes]


@pytest.mark.parametrize(
    ("changes", "options", "mode", "expected"),
    [
        ([FIELD], {"version": None}, "pull_request", ["codemod_ready"]),
        ([MOVE], {}, "patch_only", ["codemod_ready"]),
        ([MOVE], {"version": None}, "patch_only", ["codemod_ready"]),
        ([MOVE], {"version": "2.0.0"}, "pull_request", ["codemod_ready"]),
        ([MOVE, PIN], {}, "pull_request", ["codemod_ready"] * 2),
        ([MOVE, PIN], {"version": None}, "patch_only", ["codemod_ready"] * 2),
        ([MOVE, PIN], {"complete": False}, "patch_only", ["codemod_ready", "pin_blocked"]),
        ([FIELD, PIN], {"complete": False}, "pull_request", ["codemod_ready", "pin_blocked"]),
        ([FIELD, PIN, MANUAL], {}, "pull_request", ["codemod_ready", "pin_blocked", "model_not_allowed"]),
        ([FIELD, PIN], {"abstain": [0]}, "report_only", ["side_effects", "pin_blocked"]),
        ([MOVE, PIN], {"abstain": [1]}, "patch_only", ["codemod_ready", "side_effects"]),
        ([SDK], {"surface": "python_sdk"}, "patch_only", ["codemod_ready"]),
        # Moving an option does not install the new package.
        ([SDK, OPTION], {"surface": "python_sdk"}, "patch_only", ["codemod_ready"] * 2),
        ([SDK], {"surface": "python_sdk", "version": "2.3.0"}, "pull_request", ["codemod_ready"]),
        ([FIELD], {"confidence": "possible"}, "report_only", ["low_confidence"]),
        ([PIN], {"confidence": "probable"}, "report_only", ["low_confidence"]),
        ([], {}, "no_action", []),
        ([], {"complete": False}, "report_only", []),
    ],
)
def test_merge_safety(store, changes, options: dict[str, Any], mode: str, expected: list[str]) -> None:
    result = make(changes, **options)
    assert (result.delivery_mode, reasons(result)) == (mode, expected)
    moved = {route.site_id for route in result.routes if route.reason == "codemod_ready"} & set(
        result.pin_moves
    )
    assert bool(moved) == (
        (PIN in changes or OPTION in changes)
        and "pin_blocked" not in expected
        and expected[-1] == "codemod_ready"
    )


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"replacement": None, "transform": None}, "no_replacement"),
        ({"replacement": None, "transform": None, "basis": "prose"}, "prose_only"),
        ({"kind": "request.field_required", "replacement": None, "transform": None}, "business_choice"),
        ({"kind": "auth.changed", "transform": None}, "auth_change"),
        ({"kind": "behavior.changed", "transform": None}, "business_choice"),
    ],
)
def test_changes_that_no_fixer_may_touch(store, fields: dict[str, Any], expected: str) -> None:
    assert reasons(make([FIELD | fields])) == [expected]


def test_approvals(store) -> None:
    rel = release("openapi", [FIELD])
    scan = report(rel, [site(rel, 0, 0, 5)])
    change = rel.changes[0]

    def reason(*approvals) -> str:
        return reasons(plan(scan, rel, approvals, repo(), False))[0]

    later = NOW + timedelta(hours=1)
    assert reason() == "not_approved"
    assert reason(approve(change)) == "codemod_ready"
    assert reason(approve(change).model_copy(update={"fingerprint": "0" * 64})) == "not_approved"
    assert reason(approve(change, decision="reject", decided_at=later), approve(change)) == "not_approved"
    assert reason(approve(change, decided_at=later), approve(change, decision="reject")) == "codemod_ready"


def test_an_inferred_replacement_needs_confirmation(store) -> None:
    rel = release("openapi", [INFERRED])
    scan = report(rel, [site(rel, 0, 0, 5)])
    change = rel.changes[0]
    assert reasons(plan(scan, rel, [approve(change)], repo(), False)) == ["replacement_unconfirmed"]
    confirmed = approve(change, replacement_confirmed=True)
    assert reasons(plan(scan, rel, [confirmed], repo(), False)) == ["codemod_ready"]


@pytest.mark.parametrize(
    ("allow", "key", "expected"),
    [(False, True, "model_not_allowed"), (True, False, "no_model_key"), (True, True, "model_ready")],
)
def test_model_route(store, allow: bool, key: bool, expected: str) -> None:
    rel = release("openapi", [MANUAL])
    scan = report(rel, [site(rel, 0, 0, 5, "probable")])
    result = plan(scan, rel, [approve(rel.changes[0])], repo(allow_model=allow), key)
    assert reasons(result) == [expected]


def test_overlapping_sites_of_one_transform_are_both_left_alone(store) -> None:
    deeper = MOVE | http(
        "response.field_removed", "GET", "/a", "/x/k", MoveResponseField(from_path=("x", "k"), to_path=("z",))
    )
    rel = release("openapi", [MOVE, deeper])
    sites = [site(rel, 0, 0, 5), site(rel, 1, 0, 9), site(rel, 0, 20, 25)]
    result = plan(report(rel, sites), rel, [approve(c) for c in rel.changes], repo(), False)
    assert reasons(result) == ["conditions_not_met", "conditions_not_met", "codemod_ready"]
