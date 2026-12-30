"""The detector's own output, read by both scanners. A name that one writes and the other does not
understand would be a silent miss: the scan would say "complete" and find nothing."""

import json
from pathlib import Path
from typing import Any

from sma import scan
from sma.detect import build_release
from tests.scan.builders import API, snapshot

TEXT = {"type": "string"}


def spec(
    path: Path,
    version: str,
    parameters: list[dict[str, Any]],
    fields: tuple[str, ...],
    extra: dict[str, Any],
) -> Path:
    item = {"type": "object", "properties": {name: TEXT for name in fields}}
    answer = {
        "type": "object",
        "properties": {
            "rates": {"type": "object", "additionalProperties": item},
            "data": {"type": "array", "items": item},
        },
    }
    responses = {"200": {"description": "ok", "content": {"application/json": {"schema": answer}}}}
    document = {
        "openapi": "3.0.3",
        "info": {"title": "AcmePay API", "version": version},
        "servers": [{"url": API}],
        "paths": {"/payments": {"get": {"parameters": parameters, "responses": responses}}} | extra,
    }
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def parameter(name: str, place: str, **fields: Any) -> dict[str, Any]:
    return {"name": name, "in": place, "schema": TEXT} | fields


PYTHON = f'''import requests

URL = "{API}/payments"


def old():
    page = requests.get(f"{{URL}}?limit=3", headers={{"X-Team": "a"}}, timeout=9).json()
    return page["rates"]["usd"]["fee"], page["data"][0]["fee"]


def new():
    return requests.get(f"{{URL}}?page=3", timeout=9).json()["data"][0]["net"]


def gone():
    return requests.get("{API}/gone", timeout=9)
'''
SCRIPT = f"""const URL = "{API}/payments";

export async function old() {{
  const page = await (await fetch(`${{URL}}?limit=3`, {{ headers: {{ "X-Team": "a" }} }})).json();
  return [page.rates.usd.fee, page.data[0].fee];
}}

export async function fresh() {{
  return (await (await fetch(`${{URL}}?page=3`)).json()).data[0].net;
}}

export const gone = () => fetch("{API}/gone");
"""


def test_every_kind_of_place_is_found_in_both_languages(store, tmp_path: Path) -> None:
    before = [parameter("limit", "query"), parameter("X-Team", "header")]
    after = [parameter("page", "query", required=True)]
    gone = {"/gone": {"get": {"responses": {"200": {"description": "ok"}}}}}
    release = build_release(
        "acmepay",
        "1.0",
        "2.0",
        spec(tmp_path / "old.json", "1.0", before, ("fee", "net"), gone),
        spec(tmp_path / "new.json", "2.0", after, ("net",), {}),
    )
    report = scan.scan(snapshot({"a.py": PYTHON, "a.ts": SCRIPT}), release)
    changes = {change.id: change for change in release.changes}
    found = {
        (site.path, site.line, changes[site.change_id].location.pointer, site.confidence)
        for site in report.sites
    }
    expected = {
        "a.py": {
            7: ["query:limit", "header:x-team", "query:page"],
            8: ["/rates/*/fee", "/data/*/fee"],
            16: [None],
        },
        "a.ts": {
            4: ["query:limit", "header:x-team", "query:page"],
            5: ["/rates/*/fee", "/data/*/fee"],
            12: [None],
        },
    }
    assert found == {
        (path, line, pointer, "exact")
        for path, lines in expected.items()
        for line, pointers in lines.items()
        for pointer in pointers
    }
    assert report.complete
