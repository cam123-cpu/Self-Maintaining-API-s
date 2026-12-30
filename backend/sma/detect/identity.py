"""Prove which package and version an artifact is, before anything is compared. Runs in the child process.

"declared": the artifact itself has to state the right name and exactly the requested version.
"pinned": the bytes have to match a SHA-256 in our catalog, for a provider whose files do not say.

A declared identity catches a mix-up, not a forgery: whoever makes a file can write any name into it.
"""

import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from email.parser import Parser
from typing import Any
from urllib.parse import urlsplit

from sma.detect.archives import read_package_json, read_wheel_metadata
from sma.detect.load import Document
from sma.errors import ArtifactIdentityError


@dataclass(frozen=True)
class Identity:
    """The fields of `contracts.ArtifactIdentity`; the child process has no pydantic."""

    method: str
    name: str
    version: str
    sha256: str


def verify_pinned(data: bytes, name: str, version: str, pins: Sequence[str]) -> Identity:
    digest = hashlib.sha256(data).hexdigest()
    if digest not in pins:
        raise ArtifactIdentityError(
            "this provider's files do not state their version, and the SHA-256 is not in our catalog"
        )
    return Identity("catalog_hash", name, version, digest)


def verify_same_extent(old: Identity, new: Identity, excerpts: Sequence[str]) -> None:
    """An excerpt leaves most of the API out, so next to a complete file all of that looks removed."""
    if (old.sha256 in excerpts) != (new.sha256 in excerpts):
        raise ArtifactIdentityError("one file is the complete description and the other only an excerpt")


def verify_wheel(data: bytes, package: str, version: str) -> Identity:
    folder, metadata = read_wheel_metadata(data)
    try:
        message = Parser().parsestr(metadata.decode("utf-8"), headersonly=True)
    except UnicodeDecodeError as error:
        raise ArtifactIdentityError("its METADATA cannot be read") from error
    if message.defects:  # a line that is no header may hide the ones after it
        raise ArtifactIdentityError("its METADATA cannot be read")
    stated = {}
    for field in ("Name", "Version"):
        values = [str(value).strip() for value in message.get_all(field, [])]
        if len(values) != 1 or not values[0]:
            raise ArtifactIdentityError(f"its METADATA needs exactly one {field}")
        stated[field] = values[0]
    name = _normalised(stated["Name"])
    _compare("name", name, _normalised(package))
    _compare("version", stated["Version"], version)
    if _folder_name(folder) != _folder_name(f"{package}-{version}"):  # pip refuses another package's folder
        raise ArtifactIdentityError("its .dist-info folder is not named after this package and version")
    return _declared("wheel_metadata", name, version, data)


def verify_tarball(data: bytes, package: str, version: str) -> Identity:
    raw = read_package_json(data)
    try:
        # Every object becomes a tuple of pairs, so a repeated name is still visible.
        pairs = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=tuple)
    except (ValueError, RecursionError) as error:
        raise ArtifactIdentityError("its package.json cannot be read") from error
    if not isinstance(pairs, tuple):
        raise ArtifactIdentityError("its package.json is not an object")
    for field, expected in (("name", package), ("version", version)):
        values = [value for key, value in pairs if key == field]
        if len(values) != 1 or not isinstance(values[0], str):
            raise ArtifactIdentityError(f"its package.json needs exactly one {field}, as text")
        _compare(field, values[0], expected)
    return _declared("npm_package_json", package, version, data)


def verify_openapi(
    document: Document, data: bytes, title: str, version: str, base_urls: Sequence[str]
) -> Identity:
    if document.doubt is not None:
        raise ArtifactIdentityError(document.doubt)
    info = document.root.get("info")
    if not isinstance(info, dict):
        raise ArtifactIdentityError("it has no `info` object")
    for field, value, expected in (
        ("title", document.title, title),
        ("version", info.get("version"), version),
    ):
        if not isinstance(value, str):
            raise ArtifactIdentityError(f"its info.{field} is missing or is not text")
        _compare(field, value, expected)
    if "servers" in document.root:
        _check_servers(document.root["servers"], base_urls)
    return _declared("openapi_info", title, version, data)


def _check_servers(servers: Any, base_urls: Sequence[str]) -> None:
    """Paths in the file are relative to its servers, and the scan looks for them below `base_urls`."""
    if not isinstance(servers, list):
        raise ArtifactIdentityError("its list of servers cannot be read")
    known = {_address(url) for url in base_urls}
    for server in servers:
        url = server.get("url") if isinstance(server, dict) else None
        if not isinstance(url, str):
            raise ArtifactIdentityError("its list of servers cannot be read")
        # A path behind `?` or `#` is no path, and `urlsplit` drops an empty one, and tabs and line ends too.
        if not re.fullmatch(r"[^\s\x00-\x1f?#]+", url) or _address(url) not in known:
            raise ArtifactIdentityError(f"its server {_shown(url)} is not the one in our catalog")


def _address(url: str) -> tuple[str, ...]:
    try:
        parts = urlsplit(url)
    except ValueError:
        return (url,)
    host = parts.netloc.lower()
    if parts.scheme == "https":
        host = host.removesuffix(":443")
    return (parts.scheme, host, parts.path.removesuffix("/"))


def _normalised(name: str) -> str:
    """The one spelling of a Python package name (PEP 503)."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _folder_name(text: str) -> str:
    """Tools write `+` and `-` in a version differently here, so this is less exact than the METADATA."""
    return _normalised(text.replace("+", "-"))


def _compare(field: str, stated: str, expected: str) -> None:
    if stated != expected:
        raise ArtifactIdentityError(f"it states the {field} {_shown(stated)}, not {_shown(expected)}")


def _shown(text: str) -> str:
    """Text from a file, short and without control characters."""
    return ascii(text if len(text) <= 80 else f"{text[:80]}...")


def _declared(method: str, name: str, version: str, data: bytes) -> Identity:
    return Identity(method, name, version, hashlib.sha256(data).hexdigest())
