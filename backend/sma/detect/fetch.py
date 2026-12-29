"""Get catalog files: from this repository, from the cache, or by HTTPS from an allowed host."""

import hashlib
import os
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import httpx2

from sma.detect.catalog import FETCH_HOSTS, SourceFile, find_sources
from sma.errors import FetchError

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "specs"
MAX_BYTES = 60_000_000
TIMEOUT_S = 60.0


def release_files(
    provider: str,
    from_version: str,
    to_version: str,
    cache_dir: Path,
    offline: bool = False,
    transport: httpx2.BaseTransport | None = None,
) -> tuple[Path, Path]:
    """Local paths of both files, ready for `build_release`. Raises UnknownProvider or FetchError."""
    _, old, new = find_sources(provider, from_version, to_version)
    return _get(old, cache_dir, offline, transport), _get(new, cache_dir, offline, transport)


def _get(source: SourceFile, cache_dir: Path, offline: bool, transport: httpx2.BaseTransport | None) -> Path:
    if source.fixture is not None:
        path = FIXTURES / source.fixture
        if not _matches(path, source.sha256):
            raise FetchError(f"fixture {source.fixture} is missing or was changed")
        return path
    if source.url is None:
        raise FetchError(f"version {source.version} has no address in the catalog")
    name = f"{source.sha256[:16]}-{source.url.rsplit('/', 1)[-1]}"
    path = cache_dir / name
    if _matches(path, source.sha256):
        return path
    if offline:
        raise FetchError(f"offline, and {name} was never fetched")
    data = _download(source.url, transport)
    if hashlib.sha256(data).hexdigest() != source.sha256:
        raise FetchError("the downloaded file is not the one in the catalog")
    _write(path, data)
    return path


def _matches(path: Path, sha256: str) -> bool:
    return path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == sha256


def _download(url: str, transport: httpx2.BaseTransport | None) -> bytes:
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc not in FETCH_HOSTS:
        raise FetchError("the address is not on an allowed host")
    data = bytearray()
    try:
        # trust_env=False: no proxy or credentials from the environment.
        with (
            httpx2.Client(
                transport=transport, timeout=TIMEOUT_S, follow_redirects=False, trust_env=False
            ) as client,
            client.stream("GET", url) as response,
        ):
            if response.status_code != 200:
                raise FetchError(f"{parts.netloc} answered with status {response.status_code}")
            for chunk in response.iter_bytes():
                data += chunk
                if len(data) > MAX_BYTES:
                    raise FetchError(f"the file is larger than {MAX_BYTES} bytes")
    except httpx2.HTTPError as error:
        raise FetchError(f"could not fetch from {parts.netloc}") from error
    return bytes(data)


def _write(path: Path, data: bytes) -> None:
    """Move into place at the end, so a crash cannot leave half a file under the final name."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent)
    with os.fdopen(handle, "wb") as file:
        file.write(data)
    os.replace(temporary, path)
