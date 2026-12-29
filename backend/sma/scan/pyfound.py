"""Collect the sites and version pins found in Python files."""

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal

import libcst as cst

from sma.contracts import CallSite, ChangeSpec, Span, compute_site_id

from . import urls
from .keys import Confidence, is_stronger
from .pyhttp import HttpCall
from .pysource import PySource

PinSource = Literal["http_header", "client_option", "module_attribute"]


@dataclass(frozen=True)
class Pin:
    path: str
    line: int
    source: PinSource
    value: str


@dataclass
class Found:
    sites: dict[str, CallSite] = field(default_factory=dict)
    pins: list[Pin] = field(default_factory=list)

    def add_http(
        self,
        change: ChangeSpec,
        source: PySource,
        node: cst.CSTNode,
        sure: Confidence,
        reason: str,
        call: HttpCall | None,
    ) -> None:
        where = change.location
        if call is not None:
            url = urls.show(urls.without_query(call.url.text))
            target = f"{call.method or where.method} {url}"
        else:
            target = f"{where.method} {where.path}"
        self.add(change, source, node, sure, reason, target)

    def add(
        self,
        change: ChangeSpec,
        source: PySource,
        node: cst.CSTNode,
        sure: Confidence,
        reason: str,
        target: str,
        imports: Iterable[Span] = (),
    ) -> None:
        """Keep the strongest report of each place."""
        start, end = source.span(node)
        site = CallSite(
            id=compute_site_id(change.id, source.path, start, end),
            change_id=change.id,
            language="python",
            path=source.path,
            start_byte=start,
            end_byte=end,
            line=source.line(start),
            end_line=source.line(end),
            target=target[:300],
            confidence=sure,
            reason=reason,
            window=source.window(node),
            import_spans=tuple(imports),
        )
        known = self.sites.get(site.id)
        if known is None or is_stronger(sure, known.confidence):
            self.sites[site.id] = site
