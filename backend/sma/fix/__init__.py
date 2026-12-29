"""Plan the fixes and run the codemods (interfaces.FixModule)."""

import re
from collections.abc import Iterator

from sma.contracts import Abstention, CallSite, ChangeSpec, Edit, Snapshot, encode_replacement
from sma.errors import ScanError
from sma.interfaces import artifacts

from .plan import plan
from .pycodemods import Abstain, Replacement, rewrite
from .pysource import PySource, Unreadable
from .tscodemod import run_codemod

__all__ = ["codemod", "plan"]


def codemod(snapshot: Snapshot, site: CallSite, change: ChangeSpec) -> list[Edit] | Abstention:
    file = next((item for item in snapshot.files if item.path == site.path), None)
    if file is None or site.change_id != change.id:
        raise ScanError("The site does not belong to this snapshot and change")
    if site.confidence != "exact":
        return Abstention(site_id=site.id, code="low_confidence", detail="A codemod edits only exact sites")
    if change.transform is None:
        return Abstention(site_id=site.id, code="no_replacement", detail="The change has no transform")
    if site.language != "python":
        return run_codemod(snapshot, site, change)

    def others(word: str) -> Iterator[tuple[str, bytes]]:
        pattern = re.compile(rb"\b" + re.escape(word.encode()) + rb"\b")
        for item in snapshot.files:
            if item.path.endswith(".py") and item.path != site.path:
                data = artifacts().get(item.sha256)
                if pattern.search(data):
                    yield item.path, data

    try:
        source = PySource(site.path, artifacts().get(file.sha256))
        replacements = rewrite(source, site, change, others)
    except Unreadable:
        return Abstention(site_id=site.id, code="unsupported_syntax", detail="The file cannot be parsed")
    except Abstain as reason:
        return Abstention(site_id=site.id, code=reason.code, detail=reason.detail)
    if not all(_is_allowed(site, item) for item in replacements):
        detail = "The edit would be outside the site's window"
        return Abstention(site_id=site.id, code="conditions_not_met", detail=detail)
    return [
        Edit(
            path=site.path,
            file_sha256=file.sha256,
            start_byte=item.start,
            end_byte=item.end,
            replacement_b64=encode_replacement(item.text.encode()),
            site_id=site.id,
            author="codemod",
        )
        for item in replacements
    ]


def _is_allowed(site: CallSite, item: Replacement) -> bool:
    return any(
        span.start_byte <= item.start and item.end <= span.end_byte
        for span in (site.window, *site.import_spans)
    )
