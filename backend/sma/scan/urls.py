"""Match a folded URL against OpenAPI path templates.

In a folded URL every part that is not known is one `UNKNOWN` character.
"""

import re
from collections.abc import Iterable, Sequence
from functools import lru_cache
from typing import Literal, NamedTuple

UNKNOWN = "\0"
_HOST = re.compile(r"^(https?://[^/?#]*)", re.IGNORECASE)

# `expanded`: one unknown part stands for several path parameters, as in f"/repos/{full_name}/issues".
MatchKind = Literal["exact", "expanded"]


class SplitUrl(NamedTuple):
    path: str
    host_known: bool


def show(url: str) -> str:
    return url.replace(UNKNOWN, "{}")


def without_query(url: str) -> str:
    return re.split(r"[?#]", url, maxsplit=1)[0]


def query_keys(url: str) -> tuple[list[str], bool]:
    """Names in the query string, and whether all of them are known."""
    query = url.split("#", 1)[0].partition("?")[2]
    names = [part.partition("=")[0] for part in query.split("&") if part]
    # In f"{API}/payments{suffix}" the suffix may be a query string.
    hidden = has_open_end(without_query(url)) or any(UNKNOWN in name for name in names)
    return [name for name in names if UNKNOWN not in name], not hidden


def has_open_end(path: str) -> bool:
    """The last segment is a text with something unknown right after it."""
    last = path.rsplit("/", 1)[-1]
    return len(last) > 1 and last.endswith(UNKNOWN)


def split_base(url: str, base_urls: Iterable[str]) -> SplitUrl | None:
    """The path relative to one of the base URLs. None if the URL belongs to another host."""
    url = without_query(url)
    for base in base_urls:
        base = base.rstrip("/")
        rest = url[len(base) :]
        if _lower_host(url[: len(base)]) == _lower_host(base) and (not rest or rest[0] == "/"):
            return SplitUrl(rest or "/", True)
    if url.startswith((UNKNOWN + "/", "/")):
        path = url.removeprefix(UNKNOWN)
        prefixes = [_HOST.sub("", base).rstrip("/") for base in base_urls]
        longest = max((prefix for prefix in prefixes if prefix and path.startswith(f"{prefix}/")), default="")
        return SplitUrl(path[len(longest) :], False)
    return None


def match_path(path: str, template: str) -> MatchKind | None:
    given = _segments(path)
    wanted = _segments(template)
    if len(given) == len(wanted) and all(map(_fits, given, wanted)):
        return "exact"
    if len(given) < len(wanted) and _expands(given, wanted):
        return "expanded"
    return None


def may_match(path: str, template: str) -> bool:
    """Can `path` be this operation if its unknown parts hold any text, also with "/" in it?"""
    pieces = path.rstrip("/").split(UNKNOWN)
    return UNKNOWN in path and _in_order(pieces, re.sub(r"\{[^}]*\}", "x", template), 0)


def resolve_operation(path: str, templates: Sequence[str]) -> tuple[str, MatchKind] | None:
    """The one template that this path belongs to, or None if there is none or more than one."""
    exact = [item for item in templates if match_path(path, item) == "exact"]
    if exact:
        fewest = min(_parameters(item) for item in exact)
        best = [item for item in exact if _parameters(item) == fewest]
        return (best[0], "exact") if len(best) == 1 else None
    expanded = [item for item in templates if match_path(path, item) == "expanded"]
    return (expanded[0], "expanded") if len(expanded) == 1 else None


def _lower_host(url: str) -> str:
    return _HOST.sub(lambda match: match[1].lower(), url)


def _segments(path: str) -> list[str]:
    return path.strip("/").split("/")


def _parameters(template: str) -> int:
    return template.count("{")


def _in_order(pieces: list[str], text: str, gap: int) -> bool:
    """Is `text` made of these pieces, with at least `gap` characters between them?

    A regular expression with many wildcards can take exponential time. Taking the first place where each
    piece fits is enough, because an earlier place never leaves less room for the rest.
    """
    first, *rest = pieces
    if not rest:
        return text == first
    *middle, last = rest
    at = len(first)
    for piece in middle:
        found = text.find(piece, at + gap)
        if found < 0:
            return False
        at = found + len(piece)
    return text.startswith(first) and text.endswith(last) and at + gap <= len(text) - len(last)


@lru_cache(maxsize=4096)
def _literal_parts(segment: str) -> list[str]:
    return re.split(r"\{[^}]*\}", segment)


def _fits(given: str, wanted: str) -> bool:
    return bool(given) and _in_order(_literal_parts(wanted), given, 1)


def _expands(given: list[str], wanted: list[str]) -> bool:
    """One unknown part can stand for one or more path parameters. `ends` are the places in `wanted` that the
    parts so far can reach, so the work stays small however many parts are unknown."""
    is_parameter = [re.fullmatch(r"\{[^}]*\}", part) is not None for part in wanted]
    ends = {0}
    for part in given:
        reached = {end + 1 for end in ends if end < len(wanted) and _fits(part, wanted[end])}
        if part == UNKNOWN:
            for end in ends:
                while end < len(wanted) and is_parameter[end]:
                    end += 1
                    reached.add(end)
        ends = reached
    return len(wanted) in ends
