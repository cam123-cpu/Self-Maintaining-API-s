"""The HTTP client against single canned replies."""

import json
import time

import httpx2
import pytest

from sma.errors import DeliveryError, RateLimited, RouteRefused
from sma.publish.github import GitHub, Rejected, Unanswered

REPO = {"owner": "acme", "name": "shop"}
TOKEN = "gh" + "s_1_" + "a1B2c3D4" * 8
SHA = "ab" * 20


def client(*replies: httpx2.Response | Exception) -> tuple[GitHub, list[httpx2.Request]]:
    seen: list[httpx2.Request] = []
    waiting = list(replies)

    def handle(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        reply = waiting.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    return GitHub(httpx2.MockTransport(handle)), seen


def fail(reply: httpx2.Response | Exception) -> DeliveryError:
    github, seen = client(reply)
    with pytest.raises(DeliveryError) as caught:
        github.call("get_repo", TOKEN, REPO)
    assert len(seen) == 1, "the client must not retry"
    assert TOKEN not in str(caught.value)
    return caught.value


def test_request_goes_to_github_with_the_token_in_the_header_only() -> None:
    github, seen = client(httpx2.Response(200, json={"id": 1}))
    assert github.call("get_repo", TOKEN, REPO) == {"id": 1}
    assert str(seen[0].url) == "https://api.github.com/repos/acme/shop"
    assert seen[0].headers["authorization"] == f"Bearer {TOKEN}"


def test_refused_routes_send_nothing() -> None:
    github, seen = client()
    with pytest.raises(RouteRefused):
        github.call("create_ref", TOKEN, REPO, {"ref": "refs/heads/main", "sha": SHA})
    assert seen == []


@pytest.mark.parametrize(
    ("status", "headers", "message", "wait"),
    [
        (429, {"retry-after": "7"}, "", 7),
        (403, {"retry-after": "9"}, "", 9),
        (403, {}, "You have exceeded a secondary rate limit", 60),
        (429, {}, "", 60),
        (429, {"retry-after": "soon"}, "", 60),
    ],
)
def test_rate_limits(status: int, headers: dict[str, str], message: str, wait: int) -> None:
    error = fail(httpx2.Response(status, headers=headers, json={"message": message}))
    assert isinstance(error, RateLimited) and error.retry_after_s == wait


def test_rate_limit_reset_time() -> None:
    headers = {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(int(time.time()) + 100)}
    error = fail(httpx2.Response(403, headers=headers, json={}))
    assert isinstance(error, RateLimited) and 95 <= error.retry_after_s <= 100


@pytest.mark.parametrize("status", [401, 403, 404, 409, 422])
def test_a_clear_no(status: int) -> None:
    error = fail(
        httpx2.Response(
            status, json={"message": "Nope", "errors": [{"message": "why"}, "more", {"code": "c"}]}
        )
    )
    assert isinstance(error, Rejected) and error.status == status and error.reason == "Nope; why; more; c"


@pytest.mark.parametrize(
    "reply",
    [
        httpx2.Response(500),
        httpx2.Response(502, text="<html>"),
        httpx2.Response(200, text="not json"),
        httpx2.ReadTimeout(f"token {TOKEN}"),
        httpx2.ConnectError("x"),
        httpx2.RemoteProtocolError("x"),
    ],
)
def test_no_clear_answer(reply: httpx2.Response | Exception) -> None:
    assert isinstance(fail(reply), Unanswered)


def test_error_text_is_cleaned() -> None:
    error = fail(httpx2.Response(422, json={"message": f"bad {TOKEN}\n\u202e" + "x" * 5000}))
    assert "[redacted" in str(error) and "\n" not in str(error) and len(str(error)) < 300
    fail(httpx2.Response(422, content=json.dumps(["a list"]).encode()))


def test_redirects_are_not_followed_by_normal_calls() -> None:
    fail(httpx2.Response(301, headers={"location": "https://evil.example/"}))


def test_huge_reply_is_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sma.publish.github.MAX_REPLY_BYTES", 10)
    fail(httpx2.Response(200, json={"x": "y" * 100}))


GOOD = "https://codeload.github.com/acme/shop/legacy.tar.gz/x?token=signed"


def redirect(location: str) -> httpx2.Response:
    return httpx2.Response(302, headers={"location": location})


def test_tarball_follows_one_redirect_without_the_token() -> None:
    github, seen = client(redirect(GOOD), httpx2.Response(200, content=b"tar"))
    assert github.tarball(TOKEN, "acme", "shop", SHA) == b"tar"
    assert str(seen[1].url) == GOOD and "authorization" not in seen[1].headers


@pytest.mark.parametrize(
    "location",
    [
        "http://codeload.github.com/x",
        "https://evil.example/x",
        "https://codeload.github.com.evil.example/x",
        "https://codeload.github.com@evil.example/x",
        "https://codeload.github.com:8443/x",
        "file:///etc/passwd",
        "",
    ],
)
def test_tarball_redirect_to_another_host_is_refused(location: str) -> None:
    github, seen = client(redirect(location))
    with pytest.raises(RouteRefused):
        github.tarball(TOKEN, "acme", "shop", SHA)
    assert len(seen) == 1


@pytest.mark.parametrize(
    "second", [redirect(GOOD), httpx2.Response(404), httpx2.Response(500), httpx2.ReadTimeout("x")]
)
def test_tarball_failures(second: httpx2.Response | Exception) -> None:
    github, _ = client(redirect(GOOD), second)
    with pytest.raises(DeliveryError):
        github.tarball(TOKEN, "acme", "shop", SHA)


def test_tarball_size_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sma.publish.github.MAX_TARBALL_BYTES", 10)
    github, _ = client(redirect(GOOD), httpx2.Response(200, content=b"x" * 11))
    with pytest.raises(Unanswered, match="too large"):
        github.tarball(TOKEN, "acme", "shop", SHA)
