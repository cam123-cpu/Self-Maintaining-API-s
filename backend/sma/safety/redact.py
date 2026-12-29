"""Find and remove credentials in text. One rule list serves the gate, model calls and pull requests.

Pattern matching misses secrets that are split or encoded, so leaving secret files out of the snapshot stays
the main control. Every pattern runs in linear time.
"""

import base64
import binascii
import re
from collections.abc import Iterator

_B = r"(?<![A-Za-z0-9_-])"  # not in the middle of a longer word

_RULES: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (name, re.compile(pattern, flags))
    for name, pattern, flags in (
        (
            "private_key",
            r"-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY(?: BLOCK)?-----.*?"
            r"(?:-----END [A-Z0-9 ]{0,40}PRIVATE KEY(?: BLOCK)?-----|\Z)",
            re.S,
        ),
        # Since October 2026 an installation token is `ghs_<app>_<jwt>`: long, with dots and dashes.
        ("github_token", _B + r"gh[opsur]_[A-Za-z0-9_.-]{20,}", 0),
        ("github_token", _B + r"github_pat_[A-Za-z0-9_]{20,}", 0),
        ("gitlab_token", _B + r"glpat-[A-Za-z0-9_.-]{20,}", 0),
        ("aws_access_key", _B + r"(?:AKIA|ASIA|ABIA|ACCA)[A-Z0-9]{16}(?![A-Za-z0-9])", 0),
        ("anthropic_key", _B + r"sk-ant-[A-Za-z0-9_-]{16,}", 0),
        ("openai_key", _B + r"sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{20,}", 0),
        ("stripe_key", _B + r"(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}", 0),
        ("webhook_secret", _B + r"whsec_[A-Za-z0-9+/=]{16,}", 0),
        ("slack_token", _B + r"(?:xox[abeoprs]|xapp)-[A-Za-z0-9-]{10,}", 0),
        ("slack_webhook", r"https://hooks\.slack\.com/services/[A-Za-z0-9/]{20,}", 0),
        ("google_key", _B + r"AIza[A-Za-z0-9_-]{35}", 0),
        ("npm_token", _B + r"npm_[A-Za-z0-9]{36}", 0),
        ("pypi_token", _B + r"pypi-[A-Za-z0-9_-]{40,}", 0),
        ("sendgrid_key", _B + r"SG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}", 0),
        ("twilio_key", _B + r"SK[0-9a-f]{32}(?![0-9a-f])", 0),
        ("jwt", _B + r"eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}", 0),
        ("url_password", r"(?<=://)[^\s/:@'\"{}$[]{1,100}:[^\s/@'\"{}$]{3,200}(?=@)", 0),
        ("authorization_header", r"(?i:\b(?:bearer|basic)[ ]+)(?=[^\s'\"]*[0-9])[A-Za-z0-9+/=_.~-]{20,}", 0),
    )
)
# `api_key = "..."` counts only when the value looks random, so names and placeholders do not.
_KEY = (
    r"(?:secret|token|passw(?:or)?d|pwd|api[_-]?key|access[_-]?key|private[_-]?key|credential)"
    r"[A-Za-z0-9_-]{0,40}+['\"]?\]?[!?]?\s{0,4}+"
)
# `=`, `:` or `=>`, also after a type as in `api_key: str = "..."`.
_SET = r"(?::[^=\n'\"`(){}]{1,80}+=|:=|=>|[:=])\s{0,8}+"
_OPEN = r"[A-Za-z]{0,2}['\"`]{1,3}"  # `b"..."`, `f"..."` and triple quotes too
_VALUE = r"([^\s'\"`]{16,200})['\"`]"
_ASSIGNED = re.compile(_KEY + _SET + r"\(?\s{0,8}+" + _OPEN + _VALUE, re.I)
# `api_key = os.getenv("KEY") or "..."` and `SecretStr("...")`: any literal in the rest of the line.
_ASSIGNS = re.compile(_KEY + _SET, re.I)
_LITERAL = re.compile(r"(?<=['\"`])[^\s'\"`]{16,200}+(?=['\"`])")
_REST_OF_LINE = re.compile(r"[^\n]{0,250}")
# `?api_key=...` in a URL, or in a comment.
_BARE = re.compile(_KEY + r"=([A-Za-z0-9_.~%+/-]{16,200}+)(?![\w(\[.])", re.I)
_BASE64 = re.compile(r"(?<![A-Za-z0-9+/])[A-Za-z0-9+/]{24,}={0,2}")
_MAX_DECODE = 20_000


def _looks_random(value: str) -> bool:
    kinds = [any(map(test, value)) for test in (str.isdigit, str.islower, str.isupper)]
    return kinds[0] and (kinds[1] or kinds[2]) and len(set(value)) >= 10 and "{" not in value


def _looks_dense(value: str) -> bool:
    """Digits and both cases in constant change, as no name has them."""
    kinds = ["d" if char.isdigit() else "u" if char.isupper() else "l" for char in value if char.isalnum()]
    changes = sum(a != b for a, b in zip(kinds, kinds[1:], strict=False))
    return _looks_random(value) and len(set(kinds)) == 3 and changes * 5 >= len(kinds) * 2


def _matches(text: str) -> Iterator[tuple[int, int, str]]:
    for name, pattern in _RULES:
        for match in pattern.finditer(text):
            yield match.start(), match.end(), name
    for match in _ASSIGNED.finditer(text):
        if _looks_random(match.group(1)):
            yield match.start(1), match.end(1), "assigned_secret"
    for match in _BARE.finditer(text):
        if _looks_dense(match.group(1)):
            yield match.start(1), match.end(1), "assigned_secret"
    for key in _ASSIGNS.finditer(text):
        rest = _REST_OF_LINE.match(text, key.end())
        for match in _LITERAL.finditer(text, key.end(), rest.end() if rest else key.end()):
            if _looks_dense(match.group()):
                yield match.start(), match.end(), "assigned_secret"


def _encoded_matches(text: str) -> Iterator[tuple[int, int, str]]:
    for match in _BASE64.finditer(text):
        token = match.group()[:_MAX_DECODE].rstrip("=")
        # A 4n+1 length is not valid base64; the last character carries no whole byte.
        token = token[:-1] if len(token) % 4 == 1 else token
        try:
            decoded = base64.b64decode(token + "=" * (-len(token) % 4)).decode("latin-1")
        except (binascii.Error, ValueError):
            continue
        if any(pattern.search(decoded) for _, pattern in _RULES):
            yield match.start(), match.end(), "encoded_secret"


def find_secrets(text: str) -> tuple[str, ...]:
    """Names of the rules that match, never the values."""
    return tuple(sorted({name for _, _, name in (*_matches(text), *_encoded_matches(text))}))


def redact(text: str) -> str:
    """Replace every credential with `[redacted:<rule>]`."""
    parts: list[str] = []
    position = 0
    for start, end, name in sorted((*_matches(text), *_encoded_matches(text))):
        if end <= position:
            continue
        if start >= position:
            parts += [text[position:start], f"[redacted:{name}]"]
        position = end
    return "".join([*parts, text[position:]])
