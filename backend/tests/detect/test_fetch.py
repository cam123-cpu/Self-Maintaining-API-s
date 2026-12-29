"""The fetcher: pinned hashes, allowed hosts, no redirects. No test touches the network."""

import hashlib
from collections.abc import Callable
from pathlib import Path

import httpx2
import pytest

from sma.detect import fetch, release_files
from sma.detect.catalog import SourceFile
from sma.errors import FetchError

DATA = b'{"openapi": "3.1.0"}'
URL = "https://raw.githubusercontent.com/o/r/spec.json"
SOURCE = SourceFile("1", hashlib.sha256(DATA).hexdigest(), URL)


def get(
    folder: Path, handler: Callable[[httpx2.Request], httpx2.Response], source: SourceFile = SOURCE,
    offline: bool = False,
) -> Path:  # fmt: skip
    return fetch._get(source, folder, offline, httpx2.MockTransport(handler))


def refuse(_: httpx2.Request) -> httpx2.Response:
    raise AssertionError("a request was sent")


def test_download_is_checked_and_cached(tmp_path: Path) -> None:
    path = get(tmp_path, lambda _: httpx2.Response(200, content=DATA))
    assert path.read_bytes() == DATA and path.suffix == ".json"
    assert get(tmp_path, refuse) == path
    assert [item.name for item in tmp_path.iterdir()] == [path.name]


def test_damaged_cache_is_fetched_again(tmp_path: Path) -> None:
    path = get(tmp_path, lambda _: httpx2.Response(200, content=DATA))
    path.write_bytes(b"damaged")
    assert get(tmp_path, lambda _: httpx2.Response(200, content=DATA)).read_bytes() == DATA


@pytest.mark.parametrize(
    "response",
    [
        httpx2.Response(200, content=b"something else"),
        httpx2.Response(302, headers={"location": "https://raw.githubusercontent.com/other"}),
        httpx2.Response(500),
    ],
)
def test_bad_answers(tmp_path: Path, response: httpx2.Response) -> None:
    with pytest.raises(FetchError):
        get(tmp_path, lambda _: response)
    assert not list(tmp_path.iterdir())


def test_size_limit_and_connection_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(_: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("no route")

    with pytest.raises(FetchError, match="could not fetch"):
        get(tmp_path, fail)
    monkeypatch.setattr(fetch, "MAX_BYTES", 5)
    with pytest.raises(FetchError, match="larger"):
        get(tmp_path, lambda _: httpx2.Response(200, content=DATA))


@pytest.mark.parametrize(
    "url",
    ["http://raw.githubusercontent.com/a", "https://evil.example/a", "https://raw.githubusercontent.com@evil.example/a",
     "https://raw.githubusercontent.com:8443/a"],
)  # fmt: skip
def test_other_hosts_are_refused(tmp_path: Path, url: str) -> None:
    with pytest.raises(FetchError, match="allowed host"):
        get(tmp_path, refuse, SourceFile("1", SOURCE.sha256, url))


def test_offline_uses_only_the_cache(tmp_path: Path) -> None:
    with pytest.raises(FetchError, match="offline"):
        get(tmp_path, refuse, offline=True)


def test_fixture_files_need_no_network(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    old, new = release_files("acmepay", "2026-01-15", "2026-10-01", tmp_path, offline=True)
    assert old.name == "openapi-2026-01-15.yaml" and new.is_file()
    monkeypatch.setattr(fetch, "FIXTURES", tmp_path)
    with pytest.raises(FetchError, match="fixture"):
        release_files("acmepay", "2026-01-15", "2026-10-01", tmp_path)
