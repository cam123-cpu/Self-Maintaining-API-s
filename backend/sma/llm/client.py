"""One structured call to the Claude API: no tools, a reserved worst-case cost, and at most one retry."""

import json
import math
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import anthropic
import httpx2
from pydantic import BaseModel, ValidationError

from sma.config import get_settings
from sma.contracts import AbstentionCode, Budget, canonical_json, sha256_hex
from sma.errors import BudgetExceeded
from sma.llm.budget import CallInfo, DescribesCalls

API_URL = "https://api.anthropic.com"
MAX_OUTPUT_TOKENS = 12_000
TIMEOUT_S = 240.0
MAX_RETRY_WAIT_S = 20.0
RETRY_WAIT_S = 2.0

# Micro-dollars per token for claude-opus-5-6. We never ask for caching, so the reservation uses the input
# price. If the API reports cache writes anyway, they are settled at the dearer one-hour rate.
INPUT_PRICE = 4
CACHE_WRITE_PRICE = 8
OUTPUT_PRICE = 20
# Tokens the API adds around our text: message framing and the instructions for structured output.
OVERHEAD_TOKENS = 2_000


class ModelFailure(Exception):
    """A call that gave nothing usable. `retry` says whether another attempt can help."""

    def __init__(self, code: AbstentionCode, detail: str, *, retry: bool = False) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.retry = retry


@dataclass(frozen=True)
class Request[Reply: BaseModel]:
    role: str  # "propose", "review" or "extract"
    system: str  # our own instructions, never outside text
    data: Mapping[str, Any]  # everything from outside, sent as one JSON document
    reply: type[Reply]
    max_input_bytes: int


# Tests replace these two. The transport sits below the SDK, so tests cover the real request and parsing.
_transport: httpx2.BaseTransport | None = None
_sleep: Callable[[float], None] = time.sleep


def ask[Reply: BaseModel](request: Request[Reply], budget: Budget) -> Reply:
    """Raises ModelFailure for every expected failure, and RunCancelled from the budget's stop check."""
    settings = get_settings()
    if settings.anthropic_api_key is None:
        raise ModelFailure("no_model_key", "No API key is configured")
    user_text = json.dumps(request.data, ensure_ascii=False, sort_keys=True)
    sent = [request.system, user_text, json.dumps(request.reply.model_json_schema())]
    input_bytes = sum(len(part.encode("utf-8", "replace")) for part in sent)
    if input_bytes > request.max_input_bytes:
        raise ModelFailure(
            "model_error", f"The input is {input_bytes} bytes; the limit is {request.max_input_bytes}"
        )
    # A token is never shorter than one byte, so bytes bound the token count from above.
    worst_case = (input_bytes + OVERHEAD_TOKENS) * INPUT_PRICE + MAX_OUTPUT_TOKENS * OUTPUT_PRICE
    request_hash = sha256_hex(canonical_json([settings.model_id, settings.model_effort, *sent]))

    for attempt in range(2):
        call = _Call(budget, worst_case, request.role, settings.model_id, request_hash)
        try:
            return _send(request, user_text, settings.anthropic_api_key, settings.model_effort, call)
        except _Retryable as error:
            if attempt == 1:
                raise ModelFailure("model_error", f"The API failed twice: {error}") from None
            _sleep(error.wait_s)
    raise AssertionError("unreachable")


class _Retryable(Exception):
    def __init__(self, detail: str, wait_s: float) -> None:
        super().__init__(detail)
        self.wait_s = wait_s


class _Call:
    """One reservation. It is settled exactly once, at the full amount unless the real cost is known."""

    def __init__(self, budget: Budget, worst_case: int, role: str, model: str, request_hash: str) -> None:
        self._budget, self._worst_case = budget, worst_case
        self._role, self.model, self._hash = role, model, request_hash
        try:
            self._id = budget.reserve(worst_case)
        except BudgetExceeded as error:
            raise ModelFailure(
                "budget_exhausted", f"The run's spending limit was reached: {error}"
            ) from error
        self.reply: dict[str, Any] = {}  # the raw JSON body of a 200 response

    def capture(self, response: httpx2.Response) -> None:
        """The SDK drops a message whose text does not parse, but its cost and stop reason count."""
        if response.status_code == 200:
            response.read()
            try:
                body = response.json()
            except ValueError:
                return
            self.reply = body if isinstance(body, dict) else {}

    @property
    def stop_reason(self) -> str:
        return str(self.reply.get("stop_reason") or "none")

    def settle_free(self, reason: str) -> None:
        self._settle(0, reason, 0, 0)

    def settle_reply(self) -> None:
        usage = self.reply.get("usage")
        counts: dict[str, Any] = usage if isinstance(usage, dict) else {}
        fresh: Any = counts.get("input_tokens")
        output: Any = counts.get("output_tokens")
        written: Any = counts.get("cache_creation_input_tokens") or 0
        read: Any = counts.get("cache_read_input_tokens") or 0
        if not all(isinstance(item, int) and item >= 0 for item in (fresh, output, written, read)):
            self._settle(self._worst_case, self.stop_reason, 0, 0)
            return
        cost = (fresh + read) * INPUT_PRICE + written * CACHE_WRITE_PRICE + output * OUTPUT_PRICE
        self._settle(cost, self.stop_reason, fresh + written + read, output)

    def _settle(self, cost: int, stop_reason: str, input_tokens: int, output_tokens: int) -> None:
        self._budget.settle(self._id, cost)
        if isinstance(self._budget, DescribesCalls):
            info = CallInfo(self._role, self.model, self._hash, stop_reason, input_tokens, output_tokens)
            self._budget.describe(self._id, info)


def _send[Reply: BaseModel](
    request: Request[Reply], user_text: str, api_key: str, effort: Any, call: _Call
) -> Reply:
    http_client = anthropic.DefaultHttpxClient(
        transport=_transport, event_hooks={"response": [call.capture]}, follow_redirects=False
    )
    with anthropic.Anthropic(
        api_key=api_key, base_url=API_URL, max_retries=0, timeout=TIMEOUT_S, http_client=http_client
    ) as client:
        try:
            message = client.messages.parse(
                model=call.model,
                max_tokens=MAX_OUTPUT_TOKENS,
                output_config={"effort": effort},
                system=request.system,
                messages=[{"role": "user", "content": user_text}],
                output_format=request.reply,
            )
        except anthropic.APIStatusError as error:
            call.settle_free(f"http_{error.status_code}")
            raise _status_failure(error) from None
        except (ValidationError, ValueError):
            call.settle_reply()
            raise _bad_stop(call.stop_reason) from None
        except anthropic.APIError:
            # A timeout or a broken connection: the call may have been billed in full.
            call.settle_reply()
            raise ModelFailure("model_error", "The connection to the API failed") from None
        except BaseException:
            call.settle_reply()
            raise
    call.settle_reply()
    if message.stop_reason != "end_turn" or message.parsed_output is None:
        raise _bad_stop(str(message.stop_reason))
    return message.parsed_output


def _bad_stop(stop_reason: str) -> ModelFailure:
    if stop_reason == "refusal":
        return ModelFailure("model_refused", "The model declined this request")
    if stop_reason == "end_turn":
        return ModelFailure("model_invalid_output", "The reply does not match the schema", retry=True)
    return ModelFailure("model_invalid_output", f"The reply stopped early ({stop_reason[:60]})", retry=True)


def _status_failure(error: anthropic.APIStatusError) -> Exception:
    """Messages from the API are not repeated: they can quote the request."""
    status = error.status_code
    if isinstance(error, anthropic.RateLimitError) and error.error_code == "enforced_spend_limit_reached":
        return ModelFailure("model_error", "The API account reached its monthly spending limit")
    if isinstance(error, anthropic.RateLimitError) or status >= 500:
        wait_s = _retry_wait(error.response.headers.get("retry-after"))
        if wait_s > MAX_RETRY_WAIT_S:
            return ModelFailure(
                "model_error", f"HTTP {status}: the API asked us to wait {wait_s:.0f} seconds"
            )
        return _Retryable(f"HTTP {status}", wait_s)
    if isinstance(error, anthropic.AuthenticationError | anthropic.PermissionDeniedError):
        return ModelFailure("model_error", f"The API refused the key (HTTP {status})")
    return ModelFailure("model_error", f"The API refused the request (HTTP {status})")


def _retry_wait(header: str | None) -> float:
    try:
        wanted = float(header) if header else RETRY_WAIT_S
    except ValueError:
        return RETRY_WAIT_S
    return max(wanted, 0.0) if math.isfinite(wanted) else RETRY_WAIT_S
