"""A first filter on model text, before the real gate in `safety` sees it.

It stops the attempts early on a forbidden edit. It never replaces the gate, which judges the final patch.
"""

import re
import unicodedata

from sma.contracts import ChangeSpec
from sma.safety.redact import find_secrets

_FORBIDDEN = {
    "a URL": re.compile(r"\b(?:https?|wss?|ftp|file|data)://?[^\s\"'`<>)]*", re.I),
    "dynamic code": re.compile(r"\b(?:eval|exec|compile|__import__|importlib|Function)\b\s*[.(]"),
    "a process call": re.compile(
        r"\b(?:subprocess|child_process|execSync|spawnSync|spawn|popen)\b|\bos\s*\.\s*(?:system|exec|spawn)"
    ),
    "a network call": re.compile(
        r"\b(?:requests|httpx|urllib|socket|axios|aiohttp)\b\s*\.\s*\w+|\bfetch\s*\(|\bXMLHttpRequest\b"
    ),
    "environment access": re.compile(r"\bos\s*\.\s*(?:environ|getenv)\b|\bprocess\s*\.\s*env\b"),
    "encoded text": re.compile(r"[A-Za-z0-9+/_-]{80,}={0,2}|(?:\\x[0-9a-fA-F]{2}){8,}"),
}


def forbidden_reason(before: str, after: str, change: ChangeSpec) -> str | None:
    """Why the new text may not be used, or null. Text that was already there, or that the approved change
    itself contains, is allowed."""
    approved = change.model_dump_json(include={"after", "replacement", "transform"})
    for name, pattern in _FORBIDDEN.items():
        old = [match.group() for match in pattern.finditer(before)]
        for match in pattern.finditer(after):
            if match.group() in old:
                old.remove(match.group())
            elif match.group() not in approved:
                return f"it adds {name}"
    if set(find_secrets(after)) - set(find_secrets(before)):
        return "it adds a credential"
    if _hidden(after) > _hidden(before):
        return "it adds hidden characters"
    return None


def _hidden(text: str) -> int:
    return sum(
        unicodedata.category(char) in ("Cf", "Cc", "Co", "Cn") and char not in "\t\r\n\f" for char in text
    )
