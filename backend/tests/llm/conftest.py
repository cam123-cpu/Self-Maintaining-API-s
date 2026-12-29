"""A stub of the HTTP layer under the real SDK, so requests, parsing and errors are the real ones."""

import json
from collections.abc import Callable, Iterator
from typing import Any

import httpx2
import pytest

from sma import config, contracts
from sma.db import Database
from sma.llm import client
from sma.llm.budget import CallInfo, RunBudget

# Built from parts, so secret scanners do not mistake it for a real key.
FAKE_KEY = "-".join(["sk", "ant", "test", "x" * 12])

SOURCE = """import requests

API = "https://api.acmepay.example/v1"


def charge(token, amount):
    body = {"source": token, "amount": amount}
    return requests.post(f"{API}/payments", json=body, timeout=10).json()


def other():
    return {"source": "elsewhere"}
"""


def message(text: str, stop_reason: str = "end_turn", **usage: int) -> httpx2.Response:
    return httpx2.Response(
        200,
        json={
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": "claude-opus-5-6",
            "content": [{"type": "text", "text": text}] if text else [],
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": {"input_tokens": 1000, "output_tokens": 100} | usage,
        },
    )


def api_error(status: int, kind: str = "api_error", headers: dict[str, str] | None = None, **details: Any):
    body = {"type": "error", "error": {"type": kind, "message": "echo of secret prompt", **details}}
    return httpx2.Response(status, json=body, headers=headers)


class StubModel:
    """Answers each request with the next item: a response, an exception, or a function of the request."""

    def __init__(self) -> None:
        self.replies: list[Any] = []
        self.requests: list[dict[str, Any]] = []
        self.waits: list[float] = []
        self.always: Callable[[dict[str, Any]], Any] | None = None

    def reply(self, *items: Any) -> None:
        self.replies.extend(items)

    def handle_all(self, answer: Callable[[dict[str, Any]], Any]) -> None:
        self.always = answer

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        assert request.url == "https://api.anthropic.com/v1/messages"
        self.requests.append(json.loads(request.content))
        item = self.always if self.always is not None else self.replies.pop(0)
        if isinstance(item, Exception):
            raise item
        if callable(item):
            item = item(self.requests[-1])
        return message(json.dumps(item)) if isinstance(item, dict) else item

    def data(self, index: int = -1) -> dict[str, Any]:
        return json.loads(self.requests[index]["messages"][0]["content"])


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch, store) -> Iterator[StubModel]:
    stub = StubModel()
    monkeypatch.setattr(client, "_transport", httpx2.MockTransport(stub.handle))
    monkeypatch.setattr(client, "_sleep", stub.waits.append)
    config.set_settings(config.Settings(anthropic_api_key=FAKE_KEY))
    yield stub
    config.set_settings(None)


class ListLedger:
    def __init__(self) -> None:
        self.costs: dict[str, int] = {}
        self.calls: list[CallInfo] = []

    def reserve(self, call_id: str, worst_case_micro_usd: int) -> None:
        self.costs[call_id] = worst_case_micro_usd

    def settle(self, call_id: str, actual_micro_usd: int) -> None:
        self.costs[call_id] = actual_micro_usd

    def describe(self, call_id: str, info: CallInfo) -> None:
        self.calls.append(info)


@pytest.fixture
def ledger() -> ListLedger:
    return ListLedger()


@pytest.fixture
def budget(ledger: ListLedger) -> RunBudget:
    return RunBudget(1_000_000, ledger=ledger)


@pytest.fixture
def change(samples_dir) -> contracts.ChangeSpec:
    text = (samples_dir / "change_spec.rename_request_field.json").read_text("utf-8")
    return contracts.ChangeSpec.model_validate_json(text)


@pytest.fixture
def make_case(store, change) -> Callable[..., tuple[contracts.Snapshot, contracts.CallSite]]:
    """A one-file snapshot and the site of the `requests.post` call in it."""

    def make(source: str = SOURCE, path: str = "shop.py", language: str = "python"):
        raw = source.encode()
        file = contracts.SnapshotFile(path=path, size=len(raw), mode="100644", sha256=store.put(raw))
        snapshot = contracts.Snapshot(
            id=contracts.compute_snapshot_id("repo_shop", "main", None, [file]),
            repo_id="repo_shop",
            base_ref="main",
            files=(file,),
        )
        start = raw.index(b"requests.post(")
        end = raw.index(b".json()", start)
        newline = b"\r\n" if b"\r\n" in raw else b"\n"
        site = contracts.CallSite(
            id=contracts.compute_site_id(change.id, path, start, end),
            change_id=change.id,
            language=language,
            path=path,
            start_byte=start,
            end_byte=end,
            line=8,
            end_line=8,
            target="POST https://api.acmepay.example/v1/payments",
            confidence="exact",
            reason="Method and URL resolve to one operation",
            window=contracts.Span(
                start_byte=raw.index(b"def charge"), end_byte=raw.index(newline * 3 + b"def other")
            ),
        )
        return snapshot, site

    return make


@pytest.fixture
def settings(tmp_path) -> config.Settings:
    return config.Settings(root=tmp_path, data_dir=tmp_path / "data", anthropic_api_key=FAKE_KEY)


@pytest.fixture
def db(settings, model) -> Iterator[Database]:
    """After `model`, whose in-memory artifact store it also uses."""
    database = Database(settings.data_dir / "sma.db")
    yield database
    database.close()
