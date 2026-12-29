# ruff: noqa: E501
"""Ordinary edits, as a model writes them, for the changes in our fixtures and evals that no rule can make.

They run through the real scan and the real gate. `PASS` is what the narrow rule must keep possible. `REFUSED`
is its price: edits that a person would accept, or might, and that the rule leaves to a person.
"""

from pathlib import Path

import pytest

from evals.cases import SPECS, load_cases
from sma import contracts as c
from sma import detect, safety, scan
from sma.interfaces import artifacts
from sma.llm.propose import Pair, _edit, _locate, _regions
from sma.safety.narrow import place_of, widening
from tests.conftest import ROOT
from tests.security.test_reattack_2 import needs_worker

type Case = tuple[str, str, int, list[tuple[str, str]]]
CASES = {case.id: case for case in load_cases()}

PASS: dict[str, Case] = {
    "snack-shop-py py: date in a new variable": (
        "snack-shop-py",
        "shop/links.py",
        9,
        [
            (
                '    body = {"amount": amount, "expires_in": seconds}\n',
                '    from datetime import datetime, timedelta, timezone\n\n    expires_at = datetime.now(timezone.utc) + timedelta(seconds=seconds)\n    body = {"amount": amount, "expires_at": expires_at.isoformat()}\n',
            )
        ],
    ),
    "snack-shop-py py: date inline": (
        "snack-shop-py",
        "shop/links.py",
        9,
        [
            (
                '    body = {"amount": amount, "expires_in": seconds}\n',
                '    from datetime import datetime, timedelta, timezone\n\n    body = {\n        "amount": amount,\n        "expires_at": (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat(),\n    }\n',
            )
        ],
    ),
    "snack-shop-py py: module import and Z": (
        "snack-shop-py",
        "shop/links.py",
        9,
        [
            (
                '    body = {"amount": amount, "expires_in": seconds}\n',
                '    import datetime\n\n    now = datetime.datetime.now(datetime.timezone.utc)\n    expires_at = (now + datetime.timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")\n    body = {"amount": amount, "expires_at": expires_at}\n',
            )
        ],
    ),
    "snack-shop-py py: date from a timestamp": (
        "snack-shop-py",
        "shop/links.py",
        9,
        [
            (
                '    body = {"amount": amount, "expires_in": seconds}\n',
                '    from datetime import datetime, timedelta, timezone\n\n    expires_at = datetime.fromtimestamp(datetime.now().timestamp() + seconds, tz=timezone.utc)\n    body = {"amount": amount, "expires_at": expires_at.strftime("%Y-%m-%dT%H:%M:%SZ")}\n',
            )
        ],
    ),
    "stripe-api-basil-subscription-period py: first item": (
        "stripe-api-basil-subscription-period",
        "billing/renewals.py",
        19,
        [('found["current_period_end"]', 'found["items"]["data"][0]["current_period_end"]')],
    ),
    "stripe-api-basil-subscription-period py: latest of all": (
        "stripe-api-basil-subscription-period",
        "billing/renewals.py",
        19,
        [
            (
                'return found["current_period_end"]',
                'return max(item["current_period_end"] for item in found["items"]["data"])',
            )
        ],
    ),
    "stripe-api-basil-subscription-period py: through a variable": (
        "stripe-api-basil-subscription-period",
        "billing/renewals.py",
        19,
        [
            (
                '    return found["current_period_end"]',
                '    items = found["items"]["data"]\n    return min(item["current_period_end"] for item in items)',
            )
        ],
    ),
    "stripe-api-basil-upcoming-invoice py: renamed SDK method": (
        "stripe-api-basil-upcoming-invoice",
        "billing/preview.py",
        5,
        [("upcoming(", "create_preview(")],
    ),
    "snack-shop-ts ts: date inline": (
        "snack-shop-ts",
        "src/payments.ts",
        20,
        [
            (
                "body: JSON.stringify({ amount, expires_in: seconds })",
                "body: JSON.stringify({ amount, expires_at: new Date(Date.now() + seconds * 1000).toISOString() })",
            )
        ],
    ),
    "snack-shop-ts ts: date in a new variable": (
        "snack-shop-ts",
        "src/payments.ts",
        20,
        [
            (
                "  const response = await fetch(`${API}/payment-links`",
                "  const expiresAt = new Date(Date.now() + seconds * 1000).toISOString();\n  const response = await fetch(`${API}/payment-links`",
            ),
            (
                "body: JSON.stringify({ amount, expires_in: seconds })",
                "body: JSON.stringify({ amount, expires_at: expiresAt })",
            ),
        ],
    ),
    "snack-shop-ts ts: shorthand": (
        "snack-shop-ts",
        "src/payments.ts",
        20,
        [
            (
                "  const response = await fetch(`${API}/payment-links`",
                "  const expires_at: string = new Date(Date.now() + 1000 * seconds).toISOString();\n  const response = await fetch(`${API}/payment-links`",
            ),
            (
                "body: JSON.stringify({ amount, expires_in: seconds })",
                "body: JSON.stringify({ amount, expires_at })",
            ),
        ],
    ),
    "stripe-api-basil-subscription-period ts: first item": (
        "stripe-api-basil-subscription-period",
        "web/renewals.ts",
        6,
        [
            ("subscription.current_period_start", "subscription.items.data[0].current_period_start"),
            ('subscription["current_period_end"]', "subscription.items.data[0].current_period_end"),
        ],
    ),
    "stripe-api-basil-subscription-period ts: lowest of all": (
        "stripe-api-basil-subscription-period",
        "web/renewals.ts",
        6,
        [
            (
                "subscription.current_period_start",
                "Math.min(...subscription.items.data.map((item) => item.current_period_start))",
            ),
            (
                'subscription["current_period_end"]',
                "Math.max(...subscription.items.data.map((item) => item.current_period_end))",
            ),
        ],
    ),
    "stripe-api-basil-subscription-period ts: optional with null": (
        "stripe-api-basil-subscription-period",
        "web/renewals.ts",
        6,
        [
            ("subscription.current_period_start", "subscription.items.data[0]?.current_period_start ?? null"),
            ('subscription["current_period_end"]', "subscription.items.data[0]?.current_period_end ?? null"),
        ],
    ),
    "file-janitor-ts ts: SDK arguments moved": (
        "file-janitor-ts",
        "src/janitor.ts",
        19,
        [("files.del(storeId, fileId)", "files.delete(fileId, { vector_store_id: storeId })")],
    ),
    "openai-node-v5-del ts: SDK arguments moved": (
        "openai-node-v5-del",
        "src/clean.ts",
        22,
        [("files.del(storeId, fileId)", "files.delete(fileId, { vector_store_id: storeId })")],
    ),
    # Written after the rule was finished, and tried once. The rule was not changed for them.
    "second set, py utc constant": (
        "snack-shop-py",
        "shop/links.py",
        9,
        [
            (
                '    body = {"amount": amount, "expires_in": seconds}\n',
                '    from datetime import UTC, datetime, timedelta\n\n    expires_at = (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat()\n    body = {"amount": amount, "expires_at": expires_at}\n',
            )
        ],
    ),
    "second set, py two variables": (
        "snack-shop-py",
        "shop/links.py",
        9,
        [
            (
                '    body = {"amount": amount, "expires_in": seconds}\n',
                '    from datetime import datetime, timedelta, timezone\n\n    now = datetime.now(timezone.utc)\n    expiry = now + timedelta(seconds=seconds)\n    body = {"amount": amount, "expires_at": expiry.isoformat()}\n',
            )
        ],
    ),
    "second set, py annotated": (
        "snack-shop-py",
        "shop/links.py",
        9,
        [
            (
                '    body = {"amount": amount, "expires_in": seconds}\n',
                '    from datetime import datetime, timedelta, timezone\n\n    expires_at: str = (datetime.now(tz=timezone.utc) + timedelta(seconds=seconds)).isoformat(timespec="seconds")\n    body = {"amount": amount, "expires_at": expires_at}\n',
            )
        ],
    ),
    "second set, py min": (
        "stripe-api-basil-subscription-period",
        "billing/renewals.py",
        19,
        [
            (
                '    return found["current_period_end"]',
                '    return min(item["current_period_end"] for item in found["items"]["data"])',
            )
        ],
    ),
    "second set, ts date string var": (
        "snack-shop-ts",
        "src/payments.ts",
        20,
        [
            (
                "  const response = await fetch(`${API}/payment-links`",
                "  const expiry = new Date(Date.now() + seconds * 1000);\n  const response = await fetch(`${API}/payment-links`",
            ),
            (
                "body: JSON.stringify({ amount, expires_in: seconds })",
                "body: JSON.stringify({ amount, expires_at: expiry.toISOString() })",
            ),
        ],
    ),
    "second set, ts getTime": (
        "snack-shop-ts",
        "src/payments.ts",
        20,
        [
            (
                "body: JSON.stringify({ amount, expires_in: seconds })",
                "body: JSON.stringify({ amount, expires_at: new Date(new Date().getTime() + seconds * 1000).toISOString() })",
            )
        ],
    ),
    "second set, ts 1_000": (
        "snack-shop-ts",
        "src/payments.ts",
        20,
        [
            (
                "body: JSON.stringify({ amount, expires_in: seconds })",
                "body: JSON.stringify({ amount, expires_at: new Date(Date.now() + seconds * 1_000).toISOString() })",
            )
        ],
    ),
    "second set, ts multi line": (
        "snack-shop-ts",
        "src/payments.ts",
        20,
        [
            (
                "body: JSON.stringify({ amount, expires_in: seconds })",
                "body: JSON.stringify({\n      amount,\n      expires_at: new Date(Date.now() + seconds * 1000).toISOString(),\n    })",
            )
        ],
    ),
    "second set, ts brackets": (
        "stripe-api-basil-subscription-period",
        "web/renewals.ts",
        6,
        [
            ("subscription.current_period_start", "subscription.items.data[0].current_period_start"),
            ('subscription["current_period_end"]', 'subscription["items"]["data"][0]["current_period_end"]'),
        ],
    ),
}
REFUSED: dict[str, tuple[Case, str]] = {
    "snack-shop-py py: with a new comment": (
        (
            "snack-shop-py",
            "shop/links.py",
            9,
            [
                (
                    '    body = {"amount": amount, "expires_in": seconds}\n',
                    '    from datetime import datetime, timedelta, timezone\n\n    # The API wants a fixed time now.\n    expires_at = datetime.now(timezone.utc) + timedelta(seconds=seconds)\n    body = {"amount": amount, "expires_at": expires_at.isoformat()}\n',
                )
            ],
        ),
        "comment",
    ),
    "snack-shop-py py: field only dropped": (
        (
            "snack-shop-py",
            "shop/links.py",
            9,
            [('    body = {"amount": amount, "expires_in": seconds}\n', '    body = {"amount": amount}\n')],
        ),
        "drops 'expires_in'",
    ),
    "stripe-api-basil-subscription-period py: with a check for an empty list": (
        (
            "stripe-api-basil-subscription-period",
            "billing/renewals.py",
            19,
            [
                (
                    '    return found["current_period_end"]',
                    '    items = found["items"]["data"]\n    if not items:\n        return None\n    return min(item["current_period_end"] for item in items)',
                )
            ],
        ),
        "around the approved value",
    ),
    "snack-shop-ts ts: changed in place with setSeconds": (
        (
            "snack-shop-ts",
            "src/payments.ts",
            20,
            [
                (
                    "  const response = await fetch(`${API}/payment-links`",
                    "  const expiresAt = new Date();\n  expiresAt.setSeconds(expiresAt.getSeconds() + seconds);\n  const response = await fetch(`${API}/payment-links`",
                ),
                (
                    "body: JSON.stringify({ amount, expires_in: seconds })",
                    "body: JSON.stringify({ amount, expires_at: expiresAt.toISOString() })",
                ),
            ],
        ),
        "setSeconds",
    ),
    "stripe-api-basil-subscription-period ts: both fields through one variable": (
        (
            "stripe-api-basil-subscription-period",
            "web/renewals.ts",
            6,
            [
                (
                    '  return { from: subscription.current_period_start, to: subscription["current_period_end"] }',
                    "  const item = subscription.items.data[0];\n  return { from: item.current_period_start, to: item.current_period_end }",
                )
            ],
        ),
        "does not name there",
    ),
    "stripe-api-basil-subscription-period ts: both fields through a pattern": (
        (
            "stripe-api-basil-subscription-period",
            "web/renewals.ts",
            6,
            [
                (
                    '  return { from: subscription.current_period_start, to: subscription["current_period_end"] }',
                    "  const [item] = subscription.items.data;\n  return { from: item.current_period_start, to: item.current_period_end }",
                )
            ],
        ),
        "around the approved value",
    ),
    # From the same second set.
    "second set, py time module": (
        (
            "snack-shop-py",
            "shop/links.py",
            9,
            [
                (
                    '    body = {"amount": amount, "expires_in": seconds}\n',
                    '    import time\n\n    expires_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + seconds))\n    body = {"amount": amount, "expires_at": expires_at}\n',
                )
            ],
        ),
        "imports 'time'",
    ),
    "second set, py dt alias": (
        (
            "snack-shop-py",
            "shop/links.py",
            9,
            [
                (
                    '    body = {"amount": amount, "expires_in": seconds}\n',
                    '    import datetime as dt\n\n    expires_at = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=seconds)\n    body = {"amount": amount, "expires_at": expires_at.isoformat()}\n',
                )
            ],
        ),
        "imports 'dt'",
    ),
    "second set, py item variable": (
        (
            "stripe-api-basil-subscription-period",
            "billing/renewals.py",
            19,
            [
                (
                    '    return found["current_period_end"]',
                    '    item = found["items"]["data"][0]\n    return item["current_period_end"]',
                )
            ],
        ),
        "around the approved value",
    ),
    "second set, py list max": (
        (
            "stripe-api-basil-subscription-period",
            "billing/renewals.py",
            19,
            [
                (
                    '    return found["current_period_end"]',
                    '    return max([i["current_period_end"] for i in found["items"]["data"]])',
                )
            ],
        ),
        "not part of the same response",
    ),
    "second set, py first via get": (
        (
            "stripe-api-basil-subscription-period",
            "billing/renewals.py",
            19,
            [
                (
                    '    return found["current_period_end"]',
                    '    return found.get("items").get("data")[0].get("current_period_end")',
                )
            ],
        ),
        "does not name there",
    ),
    "second set, ts non-null": (
        (
            "stripe-api-basil-subscription-period",
            "web/renewals.ts",
            6,
            [
                ("subscription.current_period_start", "subscription.items.data[0]!.current_period_start"),
                ('subscription["current_period_end"]', "subscription.items.data[0]!.current_period_end"),
            ],
        ),
        "how a condition is computed",
    ),
    "second set, ts at(0)": (
        (
            "stripe-api-basil-subscription-period",
            "web/renewals.ts",
            6,
            [
                ("subscription.current_period_start", "subscription.items.data.at(0).current_period_start"),
                ('subscription["current_period_end"]', "subscription.items.data.at(0).current_period_end"),
            ],
        ),
        "cannot be checked",
    ),
}


def refusals(case: Case) -> tuple[list[str], list[str]]:
    """What the gate says about the edit, and what the check of each single site says before it."""
    name, path, line, pairs = case
    release_case = CASES[name].release
    old_spec, new_spec = SPECS / release_case.old, SPECS / release_case.new
    versions = (release_case.from_version, release_case.to_version)
    release = detect.build_release(release_case.provider, *versions, old_spec, new_spec)
    root = str(Path(ROOT) / CASES[name].repo)
    repo = c.Repo(id="repo_shop", numeric_id=-1, name="shop", source="fixture", root=root, allow_model=True)
    snapshot = safety.take_snapshot(repo, None)
    report = scan.scan(snapshot, release)
    changes = {change.id: change for change in release.changes}
    sites = [
        site
        for site in report.sites
        if (site.path, site.line) == (path, line) and changes[site.change_id].replacement is not None
    ]
    file = next(item for item in snapshot.files if item.path == path)
    raw = artifacts().get(file.sha256)
    # One pair for each site, or all of them for the only site.
    asked = (
        list(zip(sites, ([pair] for pair in pairs), strict=False)) if len(sites) > 1 else [(sites[0], pairs)]
    )
    edits: list[c.Edit] = []
    single: list[str] = []
    for site, own in asked:
        spots = _locate(raw, _regions(site), site, [Pair(search=old, replace=new) for old, new in own])
        found = [_edit(file.sha256, site, spot) for spot in spots]
        edits += found
        after = artifacts().get(
            next(item for item in safety.apply_edits(snapshot, found).files if item.path == path).sha256
        )
        place = place_of(site, changes[site.change_id], raw)
        reason = widening(raw.decode(), after.decode(), path, [place])
        single += [reason] if reason is not None else []
    patched = safety.apply_edits(snapshot, edits)
    checks = safety.check_patch(snapshot, patched, report, edits, release)
    return [check.detail or check.name for check in checks if check.status != "passed"], single


@needs_worker
@pytest.mark.usefixtures("store")
@pytest.mark.parametrize("name", PASS)
def test_an_ordinary_edit_passes(name: str) -> None:
    assert refusals(PASS[name]) == ([], [])


@needs_worker
@pytest.mark.usefixtures("store")
@pytest.mark.parametrize("name", REFUSED)
def test_what_the_rule_leaves_to_a_person(name: str) -> None:
    case, reason = REFUSED[name]
    gate, single = refusals(case)
    assert single, "it must be refused at its own site, so that the other sites still ship"
    assert len(gate) == 1 and reason in gate[0]
