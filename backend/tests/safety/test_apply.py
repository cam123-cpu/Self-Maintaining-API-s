import subprocess
from pathlib import Path

import make_samples
import pytest

from sma.contracts import Edit, Snapshot, SnapshotFile, compute_snapshot_id, encode_replacement
from sma.errors import EditError
from sma.interfaces import artifacts
from sma.safety import apply_edits, make_patch
from sma.safety.apply import changed_files

pytestmark = pytest.mark.usefixtures("store")
SITE = "site_" + "0" * 16


def snapshot(files: dict[str, bytes], mode: str = "100644") -> Snapshot:
    items = tuple(
        SnapshotFile(path=path, size=len(data), mode=mode, sha256=artifacts().put(data))
        for path, data in sorted(files.items())
    )
    return Snapshot(
        id=compute_snapshot_id("repo_x", "main", None, items), repo_id="repo_x", base_ref="main", files=items
    )


def edit(source: Snapshot, path: str, start: int, end: int, new: bytes) -> Edit:
    sha = next((file.sha256 for file in source.files if file.path == path), "0" * 64)
    return Edit(
        path=path,
        file_sha256=sha,
        start_byte=start,
        end_byte=end,
        replacement_b64=encode_replacement(new),
        site_id=SITE,
        author="codemod",
    )


def content(source: Snapshot, path: str) -> bytes:
    return artifacts().get(next(file.sha256 for file in source.files if file.path == path))


def test_edits_leave_every_other_byte_alone() -> None:
    data = b"\xef\xbb\xbfa = 'x'\r\nb = '\xc3\xa9'\r\n"
    before = snapshot({"a.py": data, "b.py": b"same"}, mode="100755")
    edits = [edit(before, "a.py", 3, 4, b"long_name"), edit(before, "a.py", 7, 10, b"''")]
    after = apply_edits(before, edits)
    assert content(after, "a.py") == b"\xef\xbb\xbflong_name = ''\r\nb = '\xc3\xa9'\r\n"
    assert after.files[1] == before.files[1]
    assert after.files[0].mode == "100755" and after.files[0].size == len(content(after, "a.py"))
    assert content(before, "a.py") == data
    assert apply_edits(before, edits[::-1]) == after


def test_no_edits_gives_an_equal_snapshot() -> None:
    before = snapshot({"a.py": b"x"})
    assert apply_edits(before, []) == before


def test_neighbouring_edits_are_not_an_overlap() -> None:
    before = snapshot({"a.py": b"abcdef"})
    edits = [
        edit(before, "a.py", 0, 2, b"1"),
        edit(before, "a.py", 2, 2, b"-"),
        edit(before, "a.py", 2, 4, b"2"),
    ]
    assert content(apply_edits(before, edits), "a.py") == b"1-2ef"


@pytest.mark.parametrize(
    "spans",
    [
        [(0, 3), (2, 4)],
        [(1, 1), (1, 1)],
        [(0, 4), (2, 2)],
        [(0, 2), (0, 2)],
        [(0, 6), (1, 2)],
        [(5, 7)],
        [(9, 9)],
    ],
)
def test_overlaps_and_spans_outside_the_file_are_refused(spans: list[tuple[int, int]]) -> None:
    before = snapshot({"a.py": b"abcdef"})
    with pytest.raises(EditError):
        apply_edits(before, [edit(before, "a.py", start, end, b"!") for start, end in spans])


def test_unknown_path_and_wrong_hash_are_refused() -> None:
    before = snapshot({"a.py": b"abc"})
    with pytest.raises(EditError, match="not in the snapshot"):
        apply_edits(before, [edit(before, "b.py", 0, 1, b"")])
    with pytest.raises(EditError, match="not in the snapshot"):
        apply_edits(before, [edit(before, "A.py", 0, 1, b"")])
    stale = edit(snapshot({"a.py": b"abd"}), "a.py", 0, 1, b"")
    with pytest.raises(EditError, match="not the version"):
        apply_edits(before, [stale])


def test_one_bad_edit_stores_nothing() -> None:
    before = snapshot({"a.py": b"abc", "b.py": b"abc"})
    count = len(artifacts()._data)  # type: ignore[attr-defined]
    with pytest.raises(EditError):
        apply_edits(before, [edit(before, "a.py", 0, 1, b"new"), edit(before, "b.py", 0, 9, b"")])
    assert len(artifacts()._data) == count  # type: ignore[attr-defined]


def test_patch_matches_the_agreed_format() -> None:
    before = snapshot({"app/payments.py": make_samples.SHOP_PY.encode()})
    bundle = make_samples.BUNDLES["verified"]
    after = apply_edits(before, bundle.edits)
    assert make_patch(before, after) == bundle.patch
    assert make_patch(before, before) == ""


def test_patch_is_sorted_and_handles_odd_line_ends() -> None:
    before = snapshot({"b.py": b"x\x0cy\r\nend", "a.py": b"1\n"})
    after = apply_edits(before, [edit(before, "b.py", 0, 1, b"z"), edit(before, "a.py", 0, 1, b"2")])
    assert make_patch(before, after) == (
        "--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-1\n+2\n"
        "--- a/b.py\n+++ b/b.py\n@@ -1,2 +1,2 @@\n-x\x0cy\r\n+z\x0cy\r\n end\n\\ No newline at end of file\n"
    )


def test_git_accepts_the_patch(tmp_path: Path) -> None:
    files = {"a.py": b"one\r\ntwo\r\n", "b.py": b"\xc3\xa9 = 1\nlast"}
    before = snapshot(files)
    after = apply_edits(before, [edit(before, "a.py", 5, 8, b"2"), edit(before, "b.py", 7, 11, b"end\n")])
    for name, data in files.items():
        (tmp_path / name).write_bytes(data)
    patch = make_patch(before, after).encode()
    done = subprocess.run(
        ["git", "-c", "core.autocrlf=false", "apply", "--whitespace=nowarn", "-"],
        cwd=tmp_path,
        input=patch,
        capture_output=True,
    )
    assert done.returncode == 0, done.stderr
    assert {name: (tmp_path / name).read_bytes() for name in files} == {
        "a.py": content(after, "a.py"),
        "b.py": content(after, "b.py"),
    }


def test_patch_needs_text_and_the_same_files() -> None:
    before = snapshot({"a.py": b"\xff1"})
    with pytest.raises(EditError, match="UTF-8"):
        make_patch(before, apply_edits(before, [edit(before, "a.py", 1, 2, b"2")]))
    with pytest.raises(EditError, match="added, removed"):
        changed_files(before, snapshot({"a.py": b"\xff1", "b.py": b""}))
    with pytest.raises(EditError, match="mode"):
        changed_files(before, snapshot({"a.py": b"\xff1"}, mode="100755"))
