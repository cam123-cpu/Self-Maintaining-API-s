"""Where a site is after the edits. Edits always refer to the original file, sites are moved here."""

from collections.abc import Sequence

from sma.contracts import CallSite, Edit, Span


def shift_span(span: Span, edits: Sequence[Edit]) -> Span:
    """Move a span of the original file to the edited file.

    `edits` are all edits of that file. A span grows to cover an edit that touches its inside, and an
    insertion at either end belongs to it.
    """
    start, end = span.start_byte, span.end_byte
    for edit in edits:
        if edit.start_byte < end and edit.end_byte > start:
            start, end = min(start, edit.start_byte), max(end, edit.end_byte)
    before = inside = 0
    for edit in edits:
        growth = len(edit.replacement) - (edit.end_byte - edit.start_byte)
        if edit.end_byte <= start and edit.start_byte < start:
            before += growth
        elif start <= edit.start_byte and edit.end_byte <= end:
            inside += growth
    return Span(start_byte=start + before, end_byte=end + before + inside)


def shift_site(site: CallSite, edits: Sequence[Edit], after: bytes) -> CallSite | None:
    """The same site, with the same ID, in the edited file. None if the edits removed it completely."""
    span = shift_span(site, edits)
    if span.start_byte == span.end_byte:
        return None
    window = shift_span(site.window, edits)
    values = {name: getattr(site, name) for name in CallSite.model_fields} | {
        "start_byte": span.start_byte,
        "end_byte": span.end_byte,
        "line": _line(after, span.start_byte),
        "end_line": _line(after, span.end_byte),
        "window": Span(
            start_byte=min(window.start_byte, span.start_byte), end_byte=max(window.end_byte, span.end_byte)
        ),
        "import_spans": tuple(shift_span(item, edits) for item in site.import_spans),
    }
    return CallSite(**values)


def edited_lines(edit: Edit, edits: Sequence[Edit], after: bytes) -> tuple[int, int]:
    """First and last line of the new text of one edit. A pure deletion gives the line it was on."""
    before = sum(
        len(other.replacement) - (other.end_byte - other.start_byte)
        for other in edits
        if other is not edit and (other.start_byte, other.end_byte) < (edit.start_byte, edit.end_byte)
    )
    start = edit.start_byte + before
    text = edit.replacement
    # Empty lines at either end of the new text cannot be executed by themselves.
    lead, tail = len(text) - len(text.lstrip()), len(text) - len(text.rstrip())
    if text.strip():
        return _line(after, start + lead), _line(after, start + len(text) - tail)
    return _line(after, start), _line(after, start)


def _line(data: bytes, offset: int) -> int:
    return data.count(b"\n", 0, offset) + 1
