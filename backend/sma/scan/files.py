"""Choose which files to parse: those that mention the provider, and their neighbours in the import graph."""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from sma.contracts import Release, SetVersionPin, SkippedFile, Snapshot
from sma.interfaces import artifacts

from .nodeworker import TS_SUFFIXES
from .pysource import BOM

PY_SUFFIXES = (".py", ".pyw")
MAX_FILES = 2000
# Words, symbols and line ends in all chosen Python files together. LibCST needs up to 1.4 KB of memory for
# each, and we hold every file at once, so this is about 1 GB. Ordinary code reaches it at 3 to 4 MB.
MAX_PYTHON_SIZE = 800_000
# The same for all chosen scripts. The TypeScript worker, with its 1536 MB, read 6 million of the densest code
# we tried and failed at 9.5 million. Ordinary code reaches this at about 15 MB.
MAX_SCRIPT_SIZE = 4_000_000
# Bytes of all chosen files of one language, for files that hold little more than long texts.
MAX_BYTES = 20_000_000
_ROUNDS = 2
_MIN_NEEDLE = 4
_DELIBERATE = ("secret_file", "vcs_dir", "vendored")
# A link or an odd path with one of these names is not code. Without an ending it can be a whole folder.
_NOT_CODE = re.compile(
    r"\.(md|rst|adoc|txt|json|ya?ml|toml|lock|cfg|ini|csv|png|jpe?g|gif|svg|ico|pdf|css|scss|woff2?)$"
    r"|(^|/)(LICENSE|LICENCE|NOTICE|COPYING|README|CHANGELOG|AUTHORS|CODEOWNERS)$",
    re.IGNORECASE,
)
# Media, data and reports. They can name an API, but nothing runs them. A `.pyi` file only describes types.
_MEDIA_OR_DATA = re.compile(
    r"\.(webp|avif|bmp|tiff?|psd|mp[34]|m4[av]|webm|mov|avi|wav|ogg|flac|ttf|otf|eot|zip|gz|tgz|bz2|xz|zst|7z|tar"
    r"|rar|jar|whl|dll|so|dylib|exe|wasm|pyc|class|o|a|db|sqlite3?|parquet|npy|npz|onnx|h5|xlsx?|docx?|pptx?"
    r"|map|log|tsv|jsonl|ndjson|geojson|xml|po|mo|snap|har|patch|diff|pyi)$",
    re.IGNORECASE,
)
# Settings files that can hold a command, such as a CI workflow or the scripts of a package.json.
_SETTINGS = re.compile(r"\.(ya?ml|json|toml|cfg|ini)$", re.IGNORECASE)
_COMMAND = re.compile(
    rb"\b(curl|wget|httpie|https? (get|post|put|patch|delete)|invoke-(restmethod|webrequest))\b", re.I
)
# Files that hold Python or JavaScript we cannot parse.
_PY_CARRIERS = (*PY_SUFFIXES, ".ipynb", ".pyx", ".wsgi", ".cgi")
_TS_CARRIERS = (*TS_SUFFIXES, ".vue", ".svelte", ".astro", ".mdx", ".html")
_WORD_OR_SYMBOL = re.compile(rb"[\w\x80-\xff]+|[^\w\x80-\xff\s]|[\r\n]")
_SHEBANG = re.compile(rb"#![^\r\n]*\b(i?python|pypy|uvx?\b|pipx|node|deno|bun|tsx|ts-node|zx\b)")
# Code of one language inside a file of another: a shell script, a Makefile, a Dockerfile, a template. A line
# end can be written as `\n` there, and a quote as `\"`.
_PY_USE = (
    rb"(?:\b|\\[nrt])(?:import\s+(?:[\w.]+(?:\s+as\s+\w+)?\s*,\s*)*|from\s+|python[\w.]*\s+-m\s+)(?:%s)\b"
)
_TS_USE = rb"""(?:\b|\\[nrt])(?:from|import|require)\s*\(?\s*\\?['"`](?:npm:)?(?:%s)(?:[@/'"`\\])"""
# `*+` never gives text back, so a bracket that is not closed does not make the search start over.
_PY_IMPORT = re.compile(
    rb"^[ \t]*(?:from[ \t]+([.\w]+)[ \t]+import[ \t]*(\((?:[^()#]|#[^\n]*)*+|[^\r\n]*)"
    rb"|import[ \t]+([^\r\n]+))",
    re.MULTILINE,
)
_TS_IMPORT = re.compile(rb"""(?:\bfrom|\bimport|\brequire\s*\(|\bimport\s*\()\s*['"]([^'"\r\n]+)['"]""")


@dataclass
class Selection:
    files: dict[str, bytes] = field(default_factory=dict)
    # The subset that mentions the provider itself; the only files used after a worker crash.
    direct: set[str] = field(default_factory=set)
    skipped: list[SkippedFile] = field(default_factory=list)


def suffixes_for(release: Release) -> tuple[str, ...]:
    if release.surface == "python_sdk":
        return PY_SUFFIXES
    return TS_SUFFIXES if release.surface == "ts_sdk" else (*PY_SUFFIXES, *TS_SUFFIXES)


def unread_sources(snapshot: Snapshot, release: Release) -> list[SkippedFile]:
    """Source files that the snapshot could not store, although they should have been scanned."""
    return [item for item in snapshot.skipped if _can_hide_code(item, release)]


def _can_hide_code(item: SkippedFile, release: Release) -> bool:
    if item.code in _DELIBERATE:
        return False
    path = item.path.lower()
    if path.endswith(suffixes_for(release)) or item.code == "submodule":
        return True
    if _NOT_CODE.search(path) is not None:
        return False
    if item.code == "too_large":
        if release.surface == "openapi":
            return _MEDIA_OR_DATA.search(path) is None
        return path.endswith(_carriers(release))
    return item.code in ("symlink", "unsafe_path")


def _carriers(release: Release) -> tuple[str, ...]:
    """The endings of files that can hold code in the language of an SDK."""
    return _PY_CARRIERS if release.surface == "python_sdk" else _TS_CARRIERS


def unread_kinds(snapshot: Snapshot, release: Release) -> list[SkippedFile]:
    """Files that name the provider and hold code in a form that is not read."""
    needles = _names(release)
    uses = _use_of(release)
    found: list[SkippedFile] = []
    for file in snapshot.files:
        if file.path.endswith(suffixes_for(release)):
            continue
        data = _plain(artifacts().get(file.sha256))
        if _mentions(data, needles) and _may_be_code(file.path, data, release, uses):
            detail = "It names this API or package, and this kind of file is not read"
            found.append(SkippedFile(path=file.path, code="parse_error", detail=detail))
    return found


def _may_be_code(path: str, data: bytes, release: Release, uses: re.Pattern[bytes] | None) -> bool:
    """An HTTP API can be called from any language. For an SDK, `uses` is how its own language loads it."""
    if _MEDIA_OR_DATA.search(path):
        return False
    if _SETTINGS.search(path):
        return (uses or _COMMAND).search(data) is not None
    if _NOT_CODE.search(path):
        return False
    if uses is None:
        return True
    ending, own = path.lower(), _carriers(release)
    if ending.endswith((*_PY_CARRIERS, *_TS_CARRIERS)):
        return ending.endswith(own)
    # A package can be loaded by a name that is computed. Then the first line says what a script is.
    return uses.search(data) is not None or _SHEBANG.match(data) is not None


def _use_of(release: Release) -> re.Pattern[bytes] | None:
    if release.surface == "openapi":
        return None
    names = b"|".join(re.escape(name) for name in sorted(_packages(release)))
    return re.compile((_PY_USE if release.surface == "python_sdk" else _TS_USE) % names, re.IGNORECASE)


def _plain(data: bytes) -> bytes:
    """The text without a byte order mark. In UTF-16, which Windows tools write, plain letters are the same
    bytes with a zero next to each."""
    if b"\0" in data:
        data = data.removeprefix(b"\xff\xfe").removeprefix(b"\xfe\xff").replace(b"\0", b"")
    return data.removeprefix(BOM)


def select(snapshot: Snapshot, release: Release, suffixes: tuple[str, ...]) -> Selection:
    contents = {
        file.path: artifacts().get(file.sha256) for file in snapshot.files if file.path.endswith(suffixes)
    }
    needles = _needles(release)
    direct = {path for path, data in contents.items() if _mentions(_plain(data), needles)}
    result = Selection(direct=direct)
    if not direct:
        return result
    is_python = suffixes[0] in PY_SUFFIXES
    graph = _python_graph(contents) if is_python else _script_graph(contents)
    chosen = set(direct)
    for _ in range(_ROUNDS):
        chosen |= {path for path, targets in graph.items() if targets & chosen}
    for _ in range(_ROUNDS):
        chosen |= {target for path in chosen for target in graph[path]}
    # Small files first, so that one huge file does not take the place of many others.
    ordered = sorted(chosen, key=lambda path: (path not in direct, len(contents[path]), path))
    size, length, limit = 0, 0, MAX_PYTHON_SIZE if is_python else MAX_SCRIPT_SIZE
    for path in ordered:
        if len(result.files) >= MAX_FILES:
            detail = f"More than {MAX_FILES} files are related to this provider"
        else:
            data = contents[path]
            more = sum(1 for _ in _WORD_OR_SYMBOL.finditer(data))
            if size + more <= limit and length + len(data) <= MAX_BYTES:
                size, length = size + more, length + len(data)
                result.files[path] = contents[path]
                continue
            detail = "The files that are related to this provider are too large to read together"
        result.skipped.append(SkippedFile(path=path, code="limit_reached", detail=detail))
    return result


def host_is_mentioned(files: Mapping[str, bytes], release: Release) -> bool:
    hosts = {_host(url) for url in release.base_urls}
    return any(host in _plain(data).lower() for data in files.values() for host in hosts)


def _host(url: str) -> bytes:
    return url.split("://", 1)[1].split("/", 1)[0].lower().encode()


def _names(release: Release) -> set[bytes]:
    """The API's hosts, the package and the version header: text that means this provider."""
    found = {_host(url) for url in release.base_urls} | _packages(release)
    for change in release.changes:
        if isinstance(change.transform, SetVersionPin) and change.transform.pin == "http_header":
            found.add(change.transform.name.lower().encode())
    return found


def _packages(release: Release) -> set[bytes]:
    separator = "." if release.surface == "python_sdk" else ":"
    symbols = [change.location.symbol for change in release.changes if change.location.symbol is not None]
    return {
        access.split(":")[0].split(separator)[0].lower().encode()
        for symbol in symbols
        for access in symbol.access
    }


def _needles(release: Release) -> set[bytes]:
    """Text that makes a file worth reading. A piece of a path is a weaker hint than a name."""
    found = _names(release)
    for change in release.changes:
        where = change.location
        if where.path is not None:
            pieces = [piece.strip("/") for piece in re.split(r"\{[^}]*\}", where.path)]
            longest = max(pieces, key=len)
            if len(longest) >= _MIN_NEEDLE:
                found.add(longest.lower().encode())
    return found


def _mentions(data: bytes, needles: Iterable[bytes]) -> bool:
    lower = data.lower()
    return any(needle in lower for needle in needles)


def _python_graph(contents: Mapping[str, bytes]) -> dict[str, set[str]]:
    by_stem: dict[str, list[str]] = {}
    for path in contents:
        module = path.rsplit(".", 1)[0].removesuffix("/__init__")
        by_stem.setdefault(module.rsplit("/", 1)[-1], []).append(module)
    paths = {path.rsplit(".", 1)[0].removesuffix("/__init__"): path for path in contents}
    graph: dict[str, set[str]] = {}
    for path, data in contents.items():
        targets: set[str] = set()
        for name in _python_imports(path, data):
            tail = name.replace(".", "/")
            for module in by_stem.get(tail.rsplit("/", 1)[-1], []):
                if module == tail or module.endswith(f"/{tail}"):
                    targets.add(paths[module])
        graph[path] = targets - {path}
    return graph


def _python_imports(path: str, data: bytes) -> set[str]:
    names: set[str] = set()
    folders = path.split("/")[:-1]
    for match in _PY_IMPORT.finditer(data.removeprefix(BOM)):
        if match[3] is not None:
            listed = match[3].decode(errors="replace").split("#")[0].split(",")
            names |= {item.split()[0] for item in listed if item.split()}
            continue
        module = match[1].decode(errors="replace")
        level = len(module) - len(module.lstrip("."))
        base = ".".join(folders[: len(folders) - level + 1]) if level else ""
        prefix = ".".join(part for part in (base, module.lstrip(".")) if part)
        names.add(prefix)
        members = re.findall(
            r"(\w+)(?:\s+as\s+\w+)?", re.sub(r"#[^\n]*", "", match[2].decode(errors="replace"))
        )
        names |= {f"{prefix}.{member}" if prefix else member for member in members}
    return names - {""}


def _script_graph(contents: Mapping[str, bytes]) -> dict[str, set[str]]:
    by_module: dict[str, list[str]] = {}
    for path in contents:
        module = path.rsplit(".", 1)[0].removesuffix("/index")
        by_module.setdefault(module.rsplit("/", 1)[-1], []).append(path)
    graph: dict[str, set[str]] = {}
    for path, data in contents.items():
        targets: set[str] = set()
        for match in _TS_IMPORT.finditer(data):
            tail = _script_module(path, match[1].decode(errors="replace"))
            for candidate in by_module.get(tail.rsplit("/", 1)[-1], []):
                module = candidate.rsplit(".", 1)[0].removesuffix("/index")
                if module == tail or module.endswith(f"/{tail}"):
                    targets.add(candidate)
        graph[path] = targets - {path}
    return graph


def _script_module(path: str, name: str) -> str:
    """The imported path without its ending. An alias such as `@/lib/x` keeps only the part after it."""
    name = re.sub(r"\.[cm]?[jt]sx?$", "", name)
    if not name.startswith("."):
        return name.partition("/")[2] if name.startswith(("@/", "~/", "#")) else name
    parts = path.split("/")[:-1]
    for part in name.split("/"):
        if part == "..":
            parts = parts[:-1]
        elif part not in ("", "."):
            parts.append(part)
    return "/".join(parts).removesuffix("/index")
