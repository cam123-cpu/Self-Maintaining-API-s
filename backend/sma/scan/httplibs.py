"""Which dotted Python names send an HTTP request."""

from typing import NamedTuple

METHODS = ("get", "post", "put", "patch", "delete", "head", "options")
RAW_BODY_ATTRIBUTES = ("text", "content")
CLIENTS = (
    "requests.Session()",
    "requests.session()",
    "httpx.Client()",
    "httpx.AsyncClient()",
    "aiohttp.ClientSession()",
)
# These send a request that was built before.
SENDS = tuple(f"{client}.{name}" for client in CLIENTS for name in ("send", "prepare_request"))
_OWNERS = ("requests", "httpx", "aiohttp", *CLIENTS)
_BUILDERS = (
    "requests.Request",
    "httpx.Request",
    "httpx.Client().build_request",
    "httpx.AsyncClient().build_request",
)


class RequestKind(NamedTuple):
    method: str | None  # null when it is the first argument
    url_index: int
    is_urllib: bool = False


def _table() -> dict[str, RequestKind]:
    table = {f"{owner}.{name}": RequestKind(name.upper(), 0) for owner in _OWNERS for name in METHODS}
    for owner in _OWNERS:
        for name in ("request", "stream"):
            table[f"{owner}.{name}"] = RequestKind(None, 1)
    for name in _BUILDERS:
        table[name] = RequestKind(None, 1)
    for name in ("urlopen", "build_opener().open"):
        table[f"urllib.request.{name}"] = RequestKind(None, 0, True)
    return table


_KINDS = _table()


def request_kind(path: str) -> RequestKind | None:
    return _KINDS.get(path)
