import pytest

from sma.contracts import CallSite, Edit, Span, compute_site_id, encode_replacement
from sma.verify.shift import edited_lines, shift_site, shift_span

CHANGE = "chg_" + "0" * 16
#         0123456789012345678901
SOURCE = b"aa\nbbbb(cc, dd)\neeee\n"


def edit(start: int, end: int, new: bytes) -> Edit:
    return Edit(
        path="a.py",
        file_sha256="0" * 64,
        start_byte=start,
        end_byte=end,
        replacement_b64=encode_replacement(new),
        site_id="site_" + "0" * 16,
        author="codemod",
    )


def apply(edits: list[Edit]) -> bytes:
    data = SOURCE
    for item in sorted(edits, key=lambda e: (e.start_byte, e.end_byte), reverse=True):
        data = data[: item.start_byte] + item.replacement + data[item.end_byte :]
    return data


CALL = Span(start_byte=3, end_byte=15)  # bbbb(cc, dd)


@pytest.mark.parametrize(
    ("edits", "expected"),
    [
        ([], b"bbbb(cc, dd)"),
        ([edit(0, 2, b"longer\n")], b"bbbb(cc, dd)"),
        ([edit(0, 3, b"")], b"bbbb(cc, dd)"),
        ([edit(8, 10, b"")], b"bbbb(, dd)"),
        ([edit(8, 10, b"x"), edit(12, 14, b"yyyy"), edit(0, 1, b"")], b"bbbb(x, yyyy)"),
        ([edit(3, 3, b"await ")], b"await bbbb(cc, dd)"),
        ([edit(15, 15, b".x")], b"bbbb(cc, dd).x"),
        ([edit(15, 17, b"\nEE")], b"bbbb(cc, dd)"),
        ([edit(16, 20, b"x")], b"bbbb(cc, dd)"),
        ([edit(3, 15, b"new()")], b"new()"),
        ([edit(1, 5, b"Z")], b"Zbb(cc, dd)"),
    ],
)
def test_span_follows_its_text(edits: list[Edit], expected: bytes) -> None:
    span = shift_span(CALL, edits)
    assert apply(edits)[span.start_byte : span.end_byte] == expected


def site() -> CallSite:
    return CallSite(
        id=compute_site_id(CHANGE, "a.py", 3, 15),
        change_id=CHANGE,
        language="python",
        path="a.py",
        start_byte=3,
        end_byte=15,
        line=2,
        end_line=2,
        target="x",
        confidence="exact",
        reason="x",
        window=Span(start_byte=0, end_byte=20),
        import_spans=(Span(start_byte=0, end_byte=2),),
    )


def test_site_keeps_its_id_and_gets_new_lines() -> None:
    edits = [edit(0, 2, b"a\na\na"), edit(8, 10, b"\ncc\n")]
    moved = shift_site(site(), edits, apply(edits))
    assert moved is not None and moved.id == site().id
    assert (moved.line, moved.end_line) == (4, 6)
    assert moved.window == Span(start_byte=0, end_byte=25)
    assert moved.import_spans == (Span(start_byte=0, end_byte=5),)


def test_deleted_site_is_gone() -> None:
    edits = [edit(3, 15, b"")]
    assert shift_site(site(), edits, apply(edits)) is None


def test_edited_lines_point_at_the_new_text() -> None:
    edits = [edit(0, 2, b"a\na"), edit(8, 10, b"\n  cc\n"), edit(12, 14, b"")]
    after = apply(edits)
    assert after.split(b"\n")[3] == b"  cc"
    assert [edited_lines(item, edits, after) for item in edits] == [(1, 2), (4, 4), (5, 5)]
