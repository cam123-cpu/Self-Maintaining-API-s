"""Request checks for a server without login: only this machine, and only our own page (threat T19)."""

import json
from collections.abc import Iterable

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from sma.config import Settings

CLIENT_HEADER = b"x-sma-client"
MAX_BODY_BYTES = 64 * 1024
SAFE_METHODS = frozenset({"GET", "HEAD"})

SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (
        b"content-security-policy",
        b"default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; "
        b"connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    ),
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"cross-origin-opener-policy", b"same-origin"),
    (b"cross-origin-resource-policy", b"same-origin"),
)


class LocalOnly:
    """ASGI middleware. A wrong `Host` stops DNS rebinding; a wrong `Origin` or a missing client header stops
    other web pages from calling us, since a browser asks first before it sends a custom header."""

    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        self._app = app
        self._hosts = {f"{name}:{settings.port}" for name in ("127.0.0.1", "localhost", "[::1]")}
        self._origins = {f"http://{host}" for host in self._hosts}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self._app(scope, receive, send)
            return
        if scope["type"] != "http":
            return  # no web sockets

        started = False

        async def send_with_headers(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                extra = list(SECURITY_HEADERS)
                if scope["path"].startswith("/api"):
                    extra.append((b"cache-control", b"no-store"))
                message = {**message, "headers": [*message.get("headers", []), *extra]}
            await send(message)

        problem = self._problem(scope)
        body: list[Message] = []
        if problem is None and scope["method"] not in SAFE_METHODS:
            body, too_large = await _read_body(receive)
            if too_large:
                problem = (413, "invalid_request", "The request body is too large")
        if problem is not None:
            await _refuse(send_with_headers, *problem)
            return

        async def receive_body() -> Message:
            return body.pop(0) if body else await receive()

        try:
            await self._app(scope, receive_body, send_with_headers)
        except Exception as error:
            # Starlette would answer outside this class, without our headers. Raised again for the log.
            if not started:
                text = f"Unexpected {type(error).__name__}"
                await _refuse(send_with_headers, 500, "internal_error", text)
            raise

    def _problem(self, scope: Scope) -> tuple[int, str, str] | None:
        headers: list[tuple[bytes, bytes]] = scope["headers"]
        hosts = _values(headers, b"host")
        if len(hosts) != 1 or hosts[0].lower() not in self._hosts:
            return 403, "forbidden_host", "This server answers only to its own local address"
        origins = _values(headers, b"origin")
        if any(origin.lower() not in self._origins for origin in origins):
            return 403, "forbidden_origin", "Requests from other web pages are refused"
        is_api = scope["path"].startswith("/api")
        if is_api and any(
            value in ("cross-site", "same-site") for value in _values(headers, b"sec-fetch-site")
        ):
            return 403, "forbidden_origin", "Requests from other web pages are refused"
        if scope["method"] not in SAFE_METHODS and not any(_values(headers, CLIENT_HEADER)):
            return 403, "missing_client_header", "A write needs the X-SMA-Client header"
        return None


def _values(headers: Iterable[tuple[bytes, bytes]], name: bytes) -> list[str]:
    return [value.decode("latin-1").strip() for key, value in headers if key.lower() == name]


async def _read_body(receive: Receive) -> tuple[list[Message], bool]:
    messages: list[Message] = []
    size = 0
    while True:
        message = await receive()
        messages.append(message)
        size += len(message.get("body", b""))
        if size > MAX_BODY_BYTES:
            return [], True
        if message["type"] != "http.request" or not message.get("more_body", False):
            return messages, False


async def _refuse(send: Send, status: int, code: str, text: str) -> None:
    body = json.dumps({"error": {"code": code, "message": text}}).encode()
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})
