"""Decide whether a request belongs to the operation of a change. Used for both languages."""

from typing import Literal

from sma.contracts import ChangeSpec

from . import urls
from .openapi import Spec

Certainty = Literal["exact", "probable", "possible"]


class OperationMatcher:
    def __init__(
        self, base_urls: tuple[str, ...], old_spec: Spec | None, host_mentioned: bool = True
    ) -> None:
        self.base_urls = base_urls
        self._spec = old_spec
        # Without the API's host anywhere in the repository, "/users" is most likely its own route.
        self._host_mentioned = host_mentioned

    def match(self, change: ChangeSpec, method: str | None, url: str, url_certain: bool) -> Certainty | None:
        """How sure we are that `method url` is `change.location`. None if it is not."""
        where = change.location
        if where.path is None or where.method is None or method not in (None, where.method):
            return None
        split = urls.split_base(url, self.base_urls)
        if split is None:
            return None
        if not split.host_known and not self._host_mentioned:
            return None
        if urls.has_open_end(split.path) and urls.match_path(split.path, where.path) is None:
            sure = self.match(change, method, urls.without_query(url).removesuffix(urls.UNKNOWN), url_certain)
            return "probable" if sure == "exact" else sure
        kind = urls.match_path(split.path, where.path)
        if kind is None:
            return None
        templates = self._spec.templates(where.method) if self._spec is not None else []
        if where.path in templates:
            found = urls.resolve_operation(split.path, templates)
            if found is None:
                return "possible"
            if found[0] != where.path:
                return None
        elif kind == "expanded":
            return "probable" if split.host_known else "possible"
        if not split.host_known:
            literal = any(part and urls.UNKNOWN not in part for part in split.path.split("/"))
            return "possible" if literal else None
        return "exact" if url_certain and method is not None else "probable"

    def may_match(self, change: ChangeSpec, method: str | None, url: str) -> bool:
        """The host is the API's, and the unknown part of the path can lead to the operation."""
        where = change.location
        if where.path is None or where.method is None or method not in (None, where.method):
            return False
        split = urls.split_base(url, self.base_urls)
        path = split.path if split is not None and split.host_known else self._after_base(url)
        if path is None:
            return False
        templates = self._spec.templates(where.method) if self._spec is not None else []
        known = urls.resolve_operation(path, templates)
        return known is None and urls.may_match(path, where.path)

    def _after_base(self, url: str) -> str | None:
        """The rest of f"{API}{path}", where nothing separates the two."""
        for base in self.base_urls:
            if url.startswith(base.rstrip("/") + urls.UNKNOWN):
                return url[len(base.rstrip("/")) :]
        return None

    @property
    def host_mentioned(self) -> bool:
        return self._host_mentioned

    def reaches(self, url: str) -> bool:
        if self._after_base(url) is not None:
            return True
        split = urls.split_base(url, self.base_urls)
        return split is not None and split.host_known
