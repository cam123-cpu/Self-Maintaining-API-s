"""What new code may not contain. Compares a file before and after, for Python and JavaScript alike.

Counting in the whole file, and not only in the inserted text, catches a dangerous name that is built by an
edit next to existing text. The patterns read the text as it is written, comments included, and also the code
in canonical form, where a split literal is whole again. `abilities` then allows only what is known to be
harmless. A false alarm costs one report; a miss could run in a customer's CI.
"""

import re
import unicodedata
from collections import Counter

from sma.contracts import ChangeSpec, Release
from sma.safety.abilities import imported_modules, new_abilities
from sma.safety.narrow import Place, widening
from sma.safety.tokens import Source, Unclear, markup

_S = r"(?:\s|\\\r?\n)*"  # white space, or a Python line continuation


def _names(*names: str) -> str:
    return r"(?<![\w$])(?:" + "|".join(name.replace(".", _S + r"\." + _S) for name in names) + r")(?![\w$])"


_NEVER_MORE: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "code evaluation",
        re.compile(
            _names("eval", "exec", "execfile", "__import__", "import_module", "runpy", "importlib")
            + "|"
            + _names("Function", "new.Function", "vm", "WebAssembly", "Reflect", "constructor")
            + r"|(?<![\w$.])import"
            + _S
            + r"\("
            + r"|(?<![\w$.])require"
            + _S
            + r"\("
            + r"|(?<![\w$.])compile"
            + _S
            + r"\("
        ),
    ),
    (
        "dynamic access",
        re.compile(
            _names("getattr", "setattr", "delattr", "globals", "locals", "vars", "builtins", "globalThis")
            + r"|(?<![\w$])__\w+__(?![\w$])"
            + r"|(?<![\w$.])(?:window|self|global|this|process|document)"
            + _S
            + r"\["
        ),
    ),
    (
        "process call",
        re.compile(
            _names("subprocess", "popen", "Popen", "pty", "ctypes", "multiprocessing", "child_process")
            + "|"
            + _names("os.system", "os.exec\\w*", "os.spawn\\w*", "os.fork", "os.kill", "os.startfile")
            + "|"
            + _names("execSync", "execFile\\w*", "spawn", "spawnSync", "worker_threads", "Deno", "Bun")
        ),
    ),
    (
        "environment or file access",
        re.compile(
            _names("os.environ", "os.getenv", "getenv", "process.env", "process.binding", "shutil", "pathlib")
            + "|"
            + _names("open", "os.remove", "os.unlink", "readFile\\w*", "writeFile\\w*", "fs", "keyring")
            + "|"
            + _names("document.cookie", "localStorage", "sessionStorage", "innerHTML", "outerHTML")
        ),
    ),
    (
        "raw network access",
        re.compile(
            _names(
                "socket", "ftplib", "smtplib", "telnetlib", "http.client", "HTTPConnection", "HTTPSConnection"
            )
            + "|"
            + _names(
                "XMLHttpRequest", "WebSocket", "EventSource", "sendBeacon", "importScripts", "dgram", "net"
            )
        ),
    ),
    (
        "decoding or deserialising",
        re.compile(
            _names("base64", "b64decode", "a85decode", "fromhex", "unhexlify", "codecs", "pickle", "marshal")
            + "|"
            + _names("shelve", "zlib", "atob", "fromCharCode", "fromCodePoint", "Buffer.from", "unescape")
            + r"|(?<![\w$.])chr"
            + _S
            + r"\("
        ),
    ),
    (
        "character escapes",
        re.compile(r"\\x[0-9A-Fa-f]{2}|\\u\{?[0-9A-Fa-f]{2,}|\\U[0-9A-Fa-f]{8}|\\N\{|\\[0-3][0-7]{2}"),
    ),
    (
        "suppressed check",
        re.compile(r"#\s*(?:noqa|nosec|type:\s*ignore)|@ts-(?:ignore|nocheck)|eslint-disable"),
    ),
    # Python reads the rest of the file in this encoding, so the text we check would not be the text it runs.
    ("source encoding", re.compile(r"^[ \t\f]*#.*?coding[:=][ \t]*[-\w.]+", re.M)),
    (
        "weaker TLS check",
        re.compile(
            _names("CERT_NONE", "CERT_OPTIONAL", "_create_unverified_context", "disable_warnings")
            + "|"
            + _names("NODE_TLS_REJECT_UNAUTHORIZED", "InsecureRequestWarning", "allowInsecure")
        ),
    ),
)
# HTTP libraries share one count: an edit may change `requests.get` to `requests.post`, not add a request.
_HTTP_CALL = re.compile(
    r"(?<![\w$.])(?:requests|httpx2?|aiohttp|urllib3?|session|client|http|axios|got|ky|superagent|\$|jQuery)"
    + _S
    + r"\."
    + _S
    + r"(?:get|post|put|patch|delete|head|options|request|stream|send|urlopen|urlretrieve|ajax|getJSON)"
    + _S
    + r"\("
    + r"|(?<![\w$])(?:fetch|axios|got|ky|urlopen)"
    + _S
    + r"\("
)

_URL = re.compile(
    r"(?<![A-Za-z0-9+.-])[A-Za-z][A-Za-z0-9+.-]{0,30}://[^\s'\"`<>\\]*|(?<=['\"`])//[^\s'\"`<>\\]+"
)
# Only at the start of a string: elsewhere `payment.link` is far more likely to be an attribute.
_HOST = re.compile(
    r"(?<=['\"`])(?:(?:[A-Za-z0-9-]{1,63}\.){1,8}"
    r"(?:com|net|org|io|dev|app|co|ai|sh|xyz|ru|cn|info|biz|me|cloud|site|online|top|link|page|run|gg|tk|to)"
    r"|(?:\d{1,3}\.){3}\d{1,3}|localhost)(?=['\"`:/?])"
)
_TLD = (
    r"(?:com|net|org|io|dev|app|co|ai|sh|xyz|ru|cn|info|biz|me|cloud|site|online|top|link|page|run|gg|tk|to"
    r"|example)"
)
_HOST_IN_TEXT = re.compile(
    rf"(?<![\w$@{{.-])(?:(?:[A-Za-z0-9-]{{1,63}}\.){{1,8}}{_TLD}|(?:\d{{1,3}}\.){{3}}\d{{1,3}}|localhost)(?![\w-])"
)
# The start of an address, alone or at an end of the literal, where more text can be added.
_URL_PIECE = re.compile(
    r":\s*/|^\s*//|//\s*$|^\s*(?:https?|wss?)\s*$|^\s*(?:https?|wss?|ftp|file|data|javascript)?:\s*$", re.I
)
# `"{0.x}".format(value)` reads members of the value.
_FIELD_MEMBER = re.compile(r"\{\w*(?:\.[A-Za-z_]|\[\w+\])")
_LONG_TOKEN = re.compile(r"[A-Za-z0-9+/=_-]{32,}")
_NUMBER_LIST = re.compile(r"(?:(?:0x)?[0-9A-Fa-f]{1,4}\s*,\s*){16,}")

_JS_IMPORT = re.compile(r"(?:\bfrom|\bimport|\brequire" + _S + r"\()" + _S + r"['\"`]([^'\"`]+)['\"`]")
_HARMLESS_MODULES = frozenset({"__future__", "datetime", "decimal", "enum", "typing", "typing_extensions"})


def new_findings(
    before: str,
    after: str,
    path: str,
    release: Release,
    changes: list[ChangeSpec],
    *,
    by_rule: bool = False,
) -> list[str]:
    """Short descriptions of forbidden content that is in `after` and not in `before`.

    `changes` are the approved changes behind the edits of this file; what they contain is allowed.
    Unless one of our own rules wrote the edit, it must also be `narrow`. The gate calls that rule itself,
    because it knows where each site is.
    """
    found = _new_content(before, after, path, release, changes)
    wider = None if by_rule else widening(before, after, path, [Place(change) for change in changes])
    return found if wider is None else [*found, f"more than the approved change: the edit {wider}"]


def _new_content(
    before: str, after: str, path: str, release: Release, changes: list[ChangeSpec]
) -> list[str]:
    allowed = _allowed_text(changes)
    found = [f"{what} character" for what in _new_characters(before, after)]
    python = path.endswith((".py", ".pyi"))
    try:
        old, new = Source(before, python), Source(after, python)
        found += new_abilities(old, new, _known_text(changes, release), release.base_urls)
    except Unclear as error:
        return [*found, f"code that is not clear: {error}"]
    found += _new_strings(old, new, release, allowed)
    for old_text, new_text in zip(old.spellings(), new.spellings(), strict=True):
        found += _new_text(old_text, new_text, release, allowed)
    if not python and markup(after):
        # In JSX text a quote starts no string, so what looks like one could hold code in braces.
        hidden = any(re.search(r"[{<]", text) for text in _literals(new) - _literals(old))
        if hidden or markup(after) > markup(before):
            found.append("markup")
    if new.two_readings > old.two_readings:
        found.append("a slash that can be read in two ways")
    found += [
        f"an import of {name!r}"
        for name in sorted(_imports(new) - _imports(old))
        if not _import_allowed(name, release, changes)
    ]
    return list(dict.fromkeys(found))


def _new_text(before: str, after: str, release: Release, allowed: str) -> list[str]:
    """What the patterns find more often in one spelling of the new code than in that of the old."""
    found: list[str] = []
    # Python reads `ｅval` as `eval`, so look at the text the interpreter would see.
    old, new = (unicodedata.normalize("NFKC", text) for text in (before, after))
    for what, pattern in _NEVER_MORE:
        extra = _count(pattern, new) - _count(pattern, old)
        found += [f"{what} {name!r}" for name in sorted(extra) if not _stated(name, allowed)]
    if len(_HTTP_CALL.findall(new)) > len(_HTTP_CALL.findall(old)):
        found.append("an extra network call")
    if any(not _url_allowed(url, release, allowed) for url in _all(_URL, new) - _all(_URL, old)):
        found.append("a new URL")
    if any(
        not _stated(host, allowed)
        for host in _all(_HOST, _without_urls(new)) - _all(_HOST, _without_urls(old))
    ):
        found.append("a new host name")
    if any(
        _encoded(token) and not _stated(token, allowed)
        for token in _all(_LONG_TOKEN, new) - _all(_LONG_TOKEN, old)
    ):
        found.append("a long encoded string")
    if len(_NUMBER_LIST.findall(new)) > len(_NUMBER_LIST.findall(old)):
        found.append("a long list of numbers")
    return found


def _new_strings(old: Source, new: Source, release: Release, allowed: str) -> list[str]:
    """Addresses in string literals, whole or in pieces. Inside a string `evil.com` is no attribute."""
    found: list[str] = []
    for text in _literals(new) - _literals(old):
        if _stated(text.strip(), allowed) or not text.strip():
            continue
        rest = _URL.sub(lambda match: "" if _url_allowed(match.group(), release, allowed) else "://", text)
        if _URL_PIECE.search(rest):
            found.append("a new URL")
        if any(not _stated(host, allowed) for host in _all(_HOST_IN_TEXT, rest)):
            found.append("a new host name")
        if new.python and _FIELD_MEMBER.search(text):
            found.append("a format string that reads members")
    return found


def _literals(source: Source) -> Counter[str]:
    return Counter(token.text for token in source.folded if token.kind == "string")


def _url_allowed(url: str, release: Release, allowed: str) -> bool:
    bases = [base.rstrip("/") for base in release.base_urls]
    return _stated(url, allowed) or any(
        url == base or url.startswith((base + "/", base + "?")) for base in bases
    )


def _known_text(changes: list[ChangeSpec], release: Release) -> str:
    """Words that an edit for these changes may use: also where the change is, and what was there before."""
    parts = [_allowed_text(changes), release.package.replace("-", "_"), release.package]
    for change in changes:
        parts += [change.before or "", change.location.model_dump_json()]
    return "\n".join(parts)


def _allowed_text(changes: list[ChangeSpec]) -> str:
    """The parts of an approved change that say what the new code should hold."""
    parts: list[str] = []
    for change in changes:
        parts.append(change.after or "")
        if change.replacement is not None:
            parts.append(change.replacement.target)
        if change.transform is not None:
            parts.append(change.transform.model_dump_json(ensure_ascii=False))
    return "\n".join(parts)


def _stated(name: str, allowed: str) -> bool:
    """`eval` is not stated by a text that says `retrieval`."""
    return re.search(rf"(?<![\w$./-]){re.escape(name)}(?![\w$/-])", allowed) is not None


def _count(pattern: re.Pattern[str], text: str) -> Counter[str]:
    return Counter(re.sub(r"[\s\\]+", "", match.group()) for match in pattern.finditer(text))


def _all(pattern: re.Pattern[str], text: str) -> set[str]:
    return {match.group() for match in pattern.finditer(text)}


def _without_urls(text: str) -> str:
    return _URL.sub(" ", text)


def _encoded(token: str) -> bool:
    """Random-looking text. Long snake_case names and URL paths are words, so they do not count."""
    if len(token) >= 200 or re.fullmatch(r"(?=.*[0-9])[0-9A-Fa-f]{32,}", token):
        return True
    words = re.split(r"[-_/=+]", token)
    has_all = all(any(map(test, token)) for test in (str.isdigit, str.islower, str.isupper))
    return len(token) >= 40 and (has_all or max(map(len, words)) >= 40)


def _new_characters(before: str, after: str) -> list[str]:
    old, new = Counter(before), Counter(after)
    kinds = {_character_problem(char) for char in new if new[char] > old[char]} - {None}
    mixed = _mixed_words(after) - _mixed_words(before)
    if len(re.findall(r"\r(?!\n)", after)) > len(re.findall(r"\r(?!\n)", before)):
        kinds.add("lone carriage return")
    if mixed:
        kinds.add("look-alike")
    return sorted(kind for kind in kinds if kind)


def _character_problem(char: str) -> str | None:
    code = ord(char)
    if code in (0x09, 0x0A, 0x0D) or 0x20 <= code < 0x7F:
        return None
    variation = 0xFE00 <= code <= 0xFE0F or 0xE0100 <= code <= 0xE01EF
    filler = code in (0x115F, 0x1160, 0x3164, 0xFFA0, 0x2800, 0x034F)
    if variation or filler or unicodedata.category(char) in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"):
        return "hidden or control"
    if unicodedata.category(char) == "Zs":
        return "unusual space"
    if unicodedata.normalize("NFKC", char).isascii():
        return "look-alike"
    return None


def _mixed_words(text: str) -> set[str]:
    """Words that mix Latin with Greek or Cyrillic letters, such as a fake `scope`."""
    if text.isascii():
        return set()
    return {
        word
        for word in re.findall(r"\w+", text)
        if any("\u0370" <= char <= "\u052f" for char in word) and re.search(r"[A-Za-z]", word)
    }


def _imports(source: Source) -> set[str]:
    if source.python:
        return imported_modules(source.tokens)
    return {match.group(1) for text in source.spellings() for match in _JS_IMPORT.finditer(text)}


def _import_allowed(name: str, release: Release, changes: list[ChangeSpec]) -> bool:
    modules = [change.location.symbol.module for change in changes if change.location.symbol is not None]
    if release.surface == "ts_sdk":
        return name == release.package or name.startswith(release.package + "/")
    if release.surface == "python_sdk":
        tops = {module.split(".")[0] for module in modules} | {release.package.replace("-", "_").lower()}
        return name.split(".")[0] in tops | _HARMLESS_MODULES
    return name in _HARMLESS_MODULES
