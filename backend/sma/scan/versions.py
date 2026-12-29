"""Which version of the provider's package or API does a repository use now?"""

import json
import re
import tomllib
from collections.abc import Callable, Iterable
from pathlib import PurePosixPath
from typing import Any, NamedTuple

from sma.contracts import DetectedVersion, Release, Snapshot
from sma.interfaces import artifacts

from .pyfound import Pin

_VERSION = r"\d+(?:\.\d+)*(?:[-.]?(?:a|b|rc|alpha|beta|dev|post)[-.\w]*)?"
_PY_EXACT = re.compile(rf"^===?\s*({_VERSION})$")
_PY_LOWEST = re.compile(rf"^(?:~=|>=)\s*({_VERSION})$")
_NPM = re.compile(rf"^([\^~]|>=|=?)\s*v?({_VERSION})(\s+<=?\s*\S+)?$")
_MAX_RANGE = 200  # characters; a longer range is not one that a person or a tool writes
_REQUIREMENT = re.compile(r"^\s*([A-Za-z0-9][\w.-]*)\s*(?:\[[^\]]*\])?\s*\(?([^;#@)]*)")


class _Found(NamedTuple):
    value: str
    exact: bool  # false for the lowest version that a range allows


def detect_version(snapshot: Snapshot, release: Release, pins: Iterable[Pin]) -> DetectedVersion | None:
    """None when nothing says so, and also when two sources disagree."""
    pins = list(pins)
    if release.surface == "openapi":
        return _from_pins(pins)
    locks: list[tuple[str, _Found]] = []
    manifests: list[tuple[str, _Found]] = []
    unclear = False
    for file in snapshot.files:
        reader = _reader(PurePosixPath(file.path).name, release.surface == "python_sdk")
        if reader is None:
            continue
        read, is_lock = reader
        found = _read_safely(read, artifacts().get(file.sha256), _normal(release.package))
        for item in found:
            if item is None:
                unclear = True
            else:
                (locks if is_lock else manifests).append((file.path, item))
    exact = [(path, item) for path, item in manifests if item.exact]
    if locks:
        values = {item.value for _, item in [*locks, *exact]}
        chosen, source = locks[0], "lockfile"
    else:
        values = {item.value for _, item in manifests}
        if not manifests:
            wanted = (release.from_version, release.to_version)
            return None if unclear else _from_pins([pin for pin in pins if pin.value in wanted])
        chosen, source = manifests[0], "manifest"
    if len(values) != 1 or (unclear and not locks):
        return None
    return DetectedVersion.model_validate({"value": chosen[1].value, "source": source, "path": chosen[0]})


def _from_pins(pins: list[Pin]) -> DetectedVersion | None:
    if len({pin.value for pin in pins}) != 1:
        return None
    first = min(pins, key=lambda pin: (pin.path, pin.line))
    return DetectedVersion(value=first.value, source=first.source, path=first.path)


# --- Files. Each reader yields what it says about one package; None means "listed, but no version". ---

_Reader = Callable[[bytes, str], Iterable[_Found | None]]


def _reader(name: str, python: bool) -> tuple[_Reader, bool] | None:
    if python:
        if re.fullmatch(r"(requirements|constraints)[\w.-]*\.txt", name):
            return _requirements, False
        return {
            "pyproject.toml": (_pyproject, False),
            "poetry.lock": (_toml_lock, True),
            "uv.lock": (_toml_lock, True),
        }.get(name)
    return {
        "package.json": (_package_json, False),
        "package-lock.json": (_package_lock, True),
        "npm-shrinkwrap.json": (_package_lock, True),
        "yarn.lock": (_yarn_lock, True),
        "pnpm-lock.yaml": (_pnpm_lock, True),
    }.get(name)


def _read_safely(read: _Reader, data: bytes, package: str) -> list[_Found | None]:
    try:
        return list(read(data, package))
    except (ValueError, RecursionError, AttributeError, TypeError):
        return [None]


def _normal(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower() if not name.startswith("@") else name.lower()


def _python_range(text: str) -> _Found | None:
    if len(text) > _MAX_RANGE:
        return None
    parts = [part.strip() for part in text.strip().split(",") if part.strip()]
    for part in parts:
        exact = _PY_EXACT.match(part)
        if exact:
            return _Found(exact[1], True)
    if len(parts) == 1 and parts[0].startswith(">="):
        return None
    lowest = next((match for part in parts if (match := _PY_LOWEST.match(part))), None)
    return _Found(lowest[1], False) if lowest else None


def _requirement(line: str, package: str) -> Iterable[_Found | None]:
    match = _REQUIREMENT.match(line)
    if match and _normal(match[1]) == package:
        yield _python_range(match[2].split("--")[0].rstrip(" \\"))


def _requirements(data: bytes, package: str) -> Iterable[_Found | None]:
    for line in data.decode("utf-8-sig").splitlines():
        yield from _requirement(line, package)


def _pyproject(data: bytes, package: str) -> Iterable[_Found | None]:
    document = tomllib.loads(data.decode("utf-8-sig"))
    project = document.get("project", {})
    groups = [project.get("dependencies", []), *project.get("optional-dependencies", {}).values()]
    groups += document.get("dependency-groups", {}).values()
    for line in (item for group in groups for item in group if isinstance(item, str)):
        yield from _requirement(line, package)
    poetry = document.get("tool", {}).get("poetry", {})
    tables = [
        poetry.get("dependencies", {}),
        *(g.get("dependencies", {}) for g in poetry.get("group", {}).values()),
    ]
    for table in tables:
        for name, wanted in table.items():
            if _normal(name) == package:
                text = wanted.get("version", "") if isinstance(wanted, dict) else wanted
                yield _npm_range(text) or _python_range(text)


def _toml_lock(data: bytes, package: str) -> Iterable[_Found | None]:
    for item in tomllib.loads(data.decode("utf-8-sig")).get("package", []):
        if _normal(item["name"]) == package:
            yield _Found(item["version"], True)


def _npm_range(text: str) -> _Found | None:
    text = text.strip()
    match = _NPM.match(text) if len(text) <= _MAX_RANGE else None
    if match is None or (match[1] == ">=" and match[3] is None):
        return None
    return _Found(match[2], match[1] in ("", "="))


def _package_json(data: bytes, package: str) -> Iterable[_Found | None]:
    document = json.loads(data.decode("utf-8-sig"))
    for group in ("dependencies", "devDependencies", "optionalDependencies"):
        wanted = document.get(group, {}).get(package)
        if wanted is not None:
            yield _npm_range(wanted)


def _package_lock(data: bytes, package: str) -> Iterable[_Found | None]:
    document: dict[str, Any] = json.loads(data.decode("utf-8-sig"))
    for path, item in document.get("packages", {}).items():
        if path.endswith(f"node_modules/{package}") and path.count("node_modules/") == 1:
            yield _Found(item["version"], True)
    if "packages" not in document and package in document.get("dependencies", {}):
        yield _Found(document["dependencies"][package]["version"], True)


def _yarn_lock(data: bytes, package: str) -> Iterable[_Found | None]:
    """An entry is a line such as `"acme@^1.0.0", acme@^1.1.0:` and the indented lines below it."""
    waiting = False
    for line in data.decode("utf-8-sig").splitlines():
        if line[:1] not in (" ", "\t"):
            if waiting:
                yield None
            waiting = line.removeprefix('"').startswith(f"{package}@") and line.endswith(":")
        elif waiting:
            name, _, value = line.strip().partition(" ")
            if name in ("version", "version:"):
                yield _Found(value.strip().strip('"'), True)
                waiting = False
    if waiting:
        yield None


def _pnpm_lock(data: bytes, package: str) -> Iterable[_Found | None]:
    entry = re.compile(rf"^  ['\"]?/?{re.escape(package)}[@/]({_VERSION})(?:\([^\n]*\))?['\"]?:", re.M)
    for value in sorted(set(entry.findall(data.decode("utf-8-sig")))):
        yield _Found(value, True)
