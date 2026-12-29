"""Make outside text inert in GitHub Markdown.

GitHub turns mentions, issue numbers, commit links and closing keywords into actions wherever they appear as
prose, but not inside code spans. So a word that is not plainly harmless goes into a code span.
"""

import re
import unicodedata
from urllib.parse import urlsplit

_PLAIN_WORD = re.compile(r"[A-Za-z0-9.,;:'\"()/%+=?$-]+|[A-Za-z0-9]+(?:_[A-Za-z0-9]+)+[.,;:]?")
_AUTOLINK = re.compile(r"://|www\.|(?:^|[^a-z])gh-\d|^[0-9a-f]{7,40}\W*$", re.I)
_INVISIBLE = ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp")


def visible(text: str) -> str:
    """One line, with every control or invisible character spelled out."""
    collapsed = " ".join(text.split())
    return "".join(
        f"[U+{ord(char):04X}]" if unicodedata.category(char) in _INVISIBLE else char for char in collapsed
    )


def shorten(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 4].rstrip() + " ..."


def code(text: str, limit: int = 200) -> str:
    """A code span that the text cannot close. Safe inside a table cell."""
    shown = shorten(visible(text), limit).replace("<!--", "<! --").replace("-->", "-- >").replace("|", "\\|")
    if not shown:
        return "(empty)"
    longest = max((len(run) for run in re.findall(r"`+", shown)), default=0)
    fence = "`" * (longest + 1)
    pad = " " if shown[0] == "`" or shown[-1] == "`" else ""
    return f"{fence}{pad}{shown}{pad}{fence}"


def prose(text: str, limit: int = 300) -> str:
    """Readable text. Runs of words that could mean something to GitHub become code spans."""
    parts: list[str] = []
    risky: list[str] = []
    for word in [*shorten(visible(text), limit).split(" "), ""]:
        if word and not (_PLAIN_WORD.fullmatch(word) and not _AUTOLINK.search(word)):
            risky.append(word)
            continue
        if risky:
            parts.append(code(" ".join(risky), limit))
            risky = []
        if word:
            parts.append(word)
    return " ".join(parts) or "(empty)"


def link(url: str, trusted_hosts: frozenset[str]) -> str:
    """A clickable link only for a trusted host or its subdomains; otherwise the address as code."""
    try:
        parts = urlsplit(url)
        host, port = (parts.hostname or "").rstrip("."), parts.port
    except ValueError:
        return code(url, 500)
    trusted = any(host == item or host.endswith("." + item) for item in trusted_hosts)
    plain = re.fullmatch(r"https://[A-Za-z0-9./_~%?&=#:+-]+", url) is not None
    if trusted and plain and port in (None, 443):
        return f"<{url}>"
    return code(url, 500)


def parent_domain(host: str) -> str:
    """`api.acme.example` gives `acme.example`; a name with two labels stays as it is."""
    labels = host.lower().rstrip(".").split(".")
    return ".".join(labels[1:] if len(labels) > 2 else labels)
