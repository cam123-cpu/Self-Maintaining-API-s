"""A small GitHub client. It can send only what `routes.py` lists, and it never retries by itself."""

import time
from collections.abc import Mapping
from types import TracebackType
from typing import Any, Self
from urllib.parse import urlsplit

import httpx2

from sma.errors import DeliveryError, RateLimited, RouteRefused
from sma.publish.routes import resolve
from sma.safety.escape import shorten, visible
from sma.safety.redact import redact

API = "https://api.github.com"
TARBALL_HOST = "codeload.github.com"
MAX_REPLY_BYTES = 50_000_000
MAX_TARBALL_BYTES = 300_000_000
_TIMEOUT = httpx2.Timeout(30.0, connect=10.0)


class Unanswered(DeliveryError):
    """No clear answer: the write may or may not have happened. Look before trying again."""


class Rejected(DeliveryError):
    """GitHub said no, so nothing was written."""

    def __init__(self, message: str, status: int, reason: str) -> None:
        super().__init__(message)
        self.status = status
        self.reason = reason  # GitHub's text, for matching only


class GitHub:
    def __init__(self, transport: httpx2.BaseTransport | None = None) -> None:
        # trust_env=False: no proxy and no .netrc credentials from the environment.
        self._http = httpx2.Client(
            transport=transport, timeout=_TIMEOUT, follow_redirects=False, trust_env=False
        )

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        self._http.close()

    def call(
        self,
        route: str,
        token: str,
        parameters: Mapping[str, str] | None = None,
        body: Mapping[str, Any] | None = None,
        query: Mapping[str, str] | None = None,
    ) -> Any:
        """The parsed reply, or None for an empty one."""
        method, path = resolve(route, parameters or {}, body, query or {})
        status, headers, content = self._send(route, method, API + path, token, body, query, MAX_REPLY_BYTES)
        if status not in (200, 201, 204):
            raise _failure(route, status, headers, _message(content, token))
        if not content:
            return None
        try:
            return httpx2.Response(200, content=content).json()
        except ValueError as error:
            raise Unanswered(f"GitHub sent an unreadable reply to {route}") from error

    def tarball(self, token: str, owner: str, name: str, sha: str) -> bytes:
        """The one place that follows a redirect: once, to GitHub's download host, without our token."""
        method, path = resolve("get_tarball", {"owner": owner, "name": name, "sha": sha}, None, {})
        status, headers, content = self._send(
            "get_tarball", method, API + path, token, None, None, MAX_REPLY_BYTES
        )
        if status not in (302, 307):
            raise _failure("get_tarball", status, headers, _message(content, token))
        location = headers.get("location", "")
        parts = urlsplit(location)
        if parts.scheme != "https" or parts.netloc != TARBALL_HOST:
            raise RouteRefused("GitHub redirected the download to an unexpected host")
        status, headers, content = self._send(
            "get_tarball", "GET", location, None, None, None, MAX_TARBALL_BYTES
        )
        if status != 200:
            raise _failure("get_tarball", status, headers, "")
        return content

    def _send(
        self,
        route: str,
        method: str,
        url: str,
        token: str | None,
        body: Mapping[str, Any] | None,
        query: Mapping[str, str] | None,
        limit: int,
    ) -> tuple[int, httpx2.Headers, bytes]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "sma",
        }
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        try:
            with self._http.stream(method, url, headers=headers, json=body, params=query) as response:
                chunks: list[bytes] = []
                size = 0
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > limit:
                        raise Unanswered(f"GitHub's reply to {route} is too large")
                    chunks.append(chunk)
                return response.status_code, response.headers, b"".join(chunks)
        except httpx2.HTTPError as error:
            # The original error may quote the request; only its type is safe to show.
            raise Unanswered(f"no answer from GitHub to {route} ({type(error).__name__})") from None


def _message(content: bytes, token: str) -> str:
    """GitHub's own words, including the per-field errors that explain a 422. The token we sent is taken out
    here by its value, because GitHub changes how tokens look."""
    try:
        reply = httpx2.Response(200, content=content).json()
    except ValueError:
        return ""
    if not isinstance(reply, dict):
        return ""
    parts = [str(reply.get("message", ""))]
    errors = reply.get("errors")
    for item in errors if isinstance(errors, list) else []:
        parts.append(str(item.get("message", item.get("code", ""))) if isinstance(item, dict) else str(item))
    return "; ".join(part for part in parts if part).replace(token, "[redacted]")


def _failure(route: str, status: int, headers: httpx2.Headers, reason: str) -> DeliveryError:
    shown = shorten(redact(visible(reason)), 200)
    text = f"GitHub answered {route} with status {status}" + (f": {shown}" if shown else "")
    limited = "retry-after" in headers or headers.get("x-ratelimit-remaining") == "0"
    if status == 429 or (status == 403 and (limited or "rate limit" in reason.lower())):
        return RateLimited(text, _wait_seconds(headers))
    if status >= 500 or status == 408:
        return Unanswered(text)
    return Rejected(text, status, reason)


def _wait_seconds(headers: httpx2.Headers) -> int:
    """GitHub's order: `retry-after`, then the reset time, otherwise at least a minute."""
    after, reset = headers.get("retry-after", ""), headers.get("x-ratelimit-reset", "")
    if after.isdecimal():
        return max(int(after), 1)
    if headers.get("x-ratelimit-remaining") == "0" and reset.isdecimal():
        return max(int(reset) - int(time.time()), 1)
    return 60
