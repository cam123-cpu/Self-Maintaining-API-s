import gzip
import hashlib
import io
import os
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from sma.contracts import Repo, RepoArchive, Snapshot, compute_tree_sha
from sma.errors import SnapshotError
from sma.interfaces import artifacts
from sma.safety import archive as archive_module
from sma.safety import snapshot as snapshot_module
from sma.safety import take_snapshot

pytestmark = pytest.mark.usefixtures("store")
COMMIT = "ab" * 20
Member = tuple[str, bytes | None, dict]


def local(root: Path) -> Repo:
    return Repo(id="repo_x", numeric_id=-1, name="x", source="local", root=str(root))


GITHUB = Repo(id="repo_gh", numeric_id=7, name="x", source="github", full_name="acme/x")


def write(root: Path, files: dict[str, bytes]) -> None:
    for name, data in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def codes(snapshot: Snapshot) -> dict[str, str]:
    return {item.path: item.code for item in snapshot.skipped}


# --- Folders ---


def test_folder_snapshot_keeps_exact_bytes(tmp_path: Path) -> None:
    files = {"b.py": b"\xef\xbb\xbfx = 1\r\n", "a/z.ts": b"let a\n", "logo.png": b"\x89PNG\x00\xff"}
    write(tmp_path, files)
    result = take_snapshot(local(tmp_path))
    assert {file.path: artifacts().get(file.sha256) for file in result.files} == files
    assert [file.path for file in result.files] == sorted(files)
    assert result.skipped == () and result.base_sha is None
    assert take_snapshot(local(tmp_path)) == result


def test_every_omission_is_recorded(tmp_path: Path) -> None:
    write(
        tmp_path,
        {
            "app.py": b"",
            ".git/config": b"[core]\nfsmonitor = evil\n",
            ".env": b"KEY=1",
            "node_modules/x/index.js": b"",
            "big.py": b"#" * (snapshot_module.MAX_FILE_BYTES + 1),
            "LONGNA~1/config.py": b"",
            "env/pyvenv.cfg": b"",
            "env/lib/x.py": b"",
            "libs/other/.git": b"gitdir: elsewhere",
            "libs/other/x.py": b"",
        },
    )
    result = take_snapshot(local(tmp_path))
    assert [file.path for file in result.files] == ["app.py"]
    assert codes(result) == {
        ".git": "vcs_dir",
        ".env": "secret_file",
        "node_modules": "vendored",
        "big.py": "too_large",
        "LONGNA~1": "unsafe_path",
        "env": "vendored",
        "libs/other": "submodule",
    }


def test_file_of_exactly_the_limit_is_kept(tmp_path: Path) -> None:
    write(tmp_path, {"a.py": b"#" * snapshot_module.MAX_FILE_BYTES})
    assert len(take_snapshot(local(tmp_path)).files) == 1


def make_link(link: Path, target: Path) -> None:
    """A junction on Windows, which needs no administrator rights; a symlink elsewhere."""
    if sys.platform == "win32":
        done = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True)
        assert done.returncode == 0
    else:
        link.symlink_to(target, target_is_directory=True)


def test_links_to_folders_are_not_followed(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    write(outside, {"private.py": b"secret"})
    root = tmp_path / "repo"
    write(root, {"a.py": b""})
    make_link(root / "linked", outside)
    result = take_snapshot(local(root))
    assert [file.path for file in result.files] == ["a.py"]
    assert codes(result) == {"linked": "symlink"}


def test_a_linked_package_folder_is_left_out_on_purpose(tmp_path: Path) -> None:
    write(tmp_path, {"outside/x.js": b"", "repo/a.py": b""})
    make_link(tmp_path / "repo" / "node_modules", tmp_path / "outside")
    assert codes(take_snapshot(local(tmp_path / "repo"))) == {"node_modules": "vendored"}


def test_links_to_files_are_not_followed(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    write(tmp_path, {"private.py": b"secret", "repo/a.py": b""})
    try:
        (root / "b.py").symlink_to(tmp_path / "private.py")
    except OSError:
        pytest.skip("this account may not create symlinks")
    assert codes(take_snapshot(local(root))) == {"b.py": "symlink"}


def test_file_swapped_between_listing_and_reading_is_refused(tmp_path: Path) -> None:
    write(tmp_path, {"a.py": b"11", "b.py": b"22"})
    listed = os.lstat(tmp_path / "a.py")
    os.replace(tmp_path / "b.py", tmp_path / "a.py")
    with pytest.raises(SnapshotError, match="changed"):
        snapshot_module._read_unchanged(tmp_path / "a.py", listed)


def test_limits_fail_the_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write(tmp_path, {"a.py": b"123", "b.py": b"123"})
    monkeypatch.setattr(snapshot_module, "MAX_FILES", 1)
    with pytest.raises(SnapshotError, match="too many"):
        take_snapshot(local(tmp_path))
    monkeypatch.setattr(snapshot_module, "MAX_FILES", 10)
    monkeypatch.setattr(snapshot_module, "MAX_KEPT_BYTES", 5)
    with pytest.raises(SnapshotError, match="too large"):
        take_snapshot(local(tmp_path))


def test_bad_roots(tmp_path: Path) -> None:
    write(tmp_path, {"file": b""})
    for root in (tmp_path / "missing", tmp_path / "file", Path("relative")):
        with pytest.raises(SnapshotError):
            take_snapshot(local(root))


def test_fixture_root_is_relative_to_the_project() -> None:
    repo = Repo(id="repo_x", numeric_id=-1, name="x", source="fixture", root="fixtures/samples")
    assert len(take_snapshot(repo).files) > 10


def test_archive_and_source_must_match(tmp_path: Path) -> None:
    with pytest.raises(SnapshotError):
        take_snapshot(GITHUB)
    with pytest.raises(SnapshotError):
        take_snapshot(local(tmp_path), RepoArchive(sha256="0" * 64, base_sha=COMMIT))


# --- GitHub tarballs ---


def tar_bytes(*members: Member, commit: str | None = COMMIT) -> bytes:
    raw = io.BytesIO()
    headers = {"comment": commit} if commit else {}
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT, pax_headers=headers) as tar:
        for name, data, fields in members:
            info = tarfile.TarInfo(name)
            info.size = len(data or b"")
            for key, value in fields.items():
                setattr(info, key, value)
            tar.addfile(info, io.BytesIO(data) if data is not None else None)
    return raw.getvalue()


def from_tar(data: bytes, compress: bool = True) -> Snapshot:
    packed = gzip.compress(data) if compress else data
    return take_snapshot(GITHUB, RepoArchive(sha256=artifacts().put(packed), base_sha=COMMIT))


def test_tarball_snapshot() -> None:
    result = from_tar(
        tar_bytes(
            ("acme-x-ab", None, {"type": tarfile.DIRTYPE}),
            ("acme-x-ab/a.py", b"x = 1\n", {}),
            ("acme-x-ab/block.py", b"#" * 1024, {}),
            ("acme-x-ab/run.py", b"y", {"mode": 0o755}),
            ("acme-x-ab/" + "d" * 120 + "/long.py", b"z", {}),
            ("acme-x-ab/.env", b"K=1", {}),
            ("acme-x-ab/link.py", None, {"type": tarfile.SYMTYPE, "linkname": "/etc/passwd"}),
            ("acme-x-ab/.gitmodules", b'[submodule "l"]\n\tpath = libs/l\n\turl = ext::sh\n', {}),
            ("acme-x-ab/libs/l", None, {"type": tarfile.DIRTYPE}),
        )
    )
    assert result.base_sha == COMMIT
    assert {file.path: (file.mode, file.size) for file in result.files} == {
        "a.py": ("100644", 6),
        "block.py": ("100644", 1024),
        "run.py": ("100755", 1),
        "d" * 120 + "/long.py": ("100644", 1),
        ".gitmodules": ("100644", 46),
    }
    assert codes(result) == {".env": "secret_file", "link.py": "symlink", "libs/l": "submodule"}


def test_tarball_with_many_blocks_and_exact_sizes_is_read_in_full() -> None:
    members = [(f"r/f{i}.py", bytes([65 + i % 20]) * (512 * (i % 5)), {}) for i in range(400)]
    result = from_tar(tar_bytes(*members))
    assert len(result.files) == 400
    assert all(
        file.sha256 == hashlib.sha256(artifacts().get(file.sha256)).hexdigest() for file in result.files
    )


def test_same_content_gives_the_same_tree_hash(tmp_path: Path) -> None:
    write(tmp_path, {"a.py": b"1", "b/c.py": b"2"})
    packed = from_tar(tar_bytes(("r/a.py", b"1", {}), ("r/b/c.py", b"2", {})))
    assert compute_tree_sha(packed.files) == compute_tree_sha(take_snapshot(local(tmp_path)).files)


def test_case_collisions_and_unsafe_names_are_skipped() -> None:
    result = from_tar(
        tar_bytes(
            ("r/Pay.py", b"1", {}),
            ("r/pay.py", b"2", {}),
            ("r/Lib", b"3", {}),
            ("r/lib/x.py", b"4", {}),
            ("r/nul.py", b"5", {}),
            ("r/a.py:evil", b"6", {}),
            ("r/caf\u00e9.py", b"7", {}),
        )
    )
    assert [file.path for file in result.files] == ["caf\u00e9.py", "lib/x.py"]
    assert codes(result) == {
        "Pay.py": "case_collision",
        "pay.py": "case_collision",
        "Lib": "case_collision",
        "nul.py": "unsafe_path",
        "a.py:evil": "unsafe_path",
    }


@pytest.mark.parametrize(
    "members",
    [
        [("r/../../evil.py", b"x", {})],
        [("../evil.py", b"x", {})],
        [("/abs.py", b"x", {})],
        [("r/..\\..\\evil.py", b"x", {})],
        [("r/a.py", b"x", {}), ("other/b.py", b"x", {})],
        [("r/a.py", b"x", {}), ("r/a.py", b"y", {})],
        [("r/a.py", None, {"type": tarfile.LNKTYPE, "linkname": "r/b.py"})],
        [("r/dev", None, {"type": tarfile.CHRTYPE})],
        [("r/pipe", None, {"type": tarfile.FIFOTYPE})],
        [("lonely.py", b"x", {})],
    ],
)
def test_unsafe_archives_fail_the_run(members: list[Member]) -> None:
    with pytest.raises(SnapshotError):
        from_tar(tar_bytes(*members))


def test_damaged_archives_fail_the_run() -> None:
    good = tar_bytes(("r/a.py", b"x" * 600, {}), ("r/b.py", b"y" * 600, {}))
    packed = gzip.compress(good)
    broken_header = bytearray(good)
    second = good.index(b"r/b.py")
    broken_header[second + 148 : second + 156] = b"garbage!"
    for data in (b"", b"not a tarball", packed[:-20], packed[: len(packed) // 2]):
        with pytest.raises(SnapshotError):
            from_tar(data, compress=False)
    for data in (bytes(broken_header), good[:2600], good[: good.index(b"\0" * 1024, second + 1100)]):
        with pytest.raises(SnapshotError):
            from_tar(data)


def test_archive_of_another_commit_is_refused() -> None:
    with pytest.raises(SnapshotError, match="another commit"):
        from_tar(tar_bytes(("r/a.py", b"x", {}), commit="cd" * 20))


def test_decompression_bomb_is_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(archive_module, "MAX_UNPACKED_BYTES", 3_000_000)
    bomb = tar_bytes(("r/big.bin", bytes(5_000_000), {}), ("r/a.py", b"x", {}))
    with pytest.raises(SnapshotError, match="too large when unpacked"):
        from_tar(bomb)


def test_oversized_header_is_stopped() -> None:
    with pytest.raises(SnapshotError, match="oversized header"):
        from_tar(tar_bytes(("r/" + "n" * 1_500_000, b"x", {})))


def test_too_many_entries(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(archive_module, "MAX_MEMBERS", 2)
    with pytest.raises(SnapshotError, match="too many"):
        from_tar(tar_bytes(*[(f"r/{i}.py", b"", {}) for i in range(3)]))


# --- Names and folders that are meant to mislead ---


@pytest.mark.parametrize(
    "text",
    [
        b'[submodule "l"]\r\n\tpath = libs/l\r\n',
        b'[submodule "l"]\n\tPath = libs/l\n',
        b'[submodule "l"] path = libs/l\n',
        b'\xef\xbb\xbf[SubModule "l"]\npath="libs/l"\n',
    ],
)
def test_submodules_are_found_as_git_finds_them(tmp_path: Path, text: bytes) -> None:
    write(tmp_path, {".gitmodules": text, "a.py": b""})
    assert codes(take_snapshot(local(tmp_path))) == {"libs/l": "submodule"}


def test_a_list_of_submodules_that_cannot_be_used_is_recorded(tmp_path: Path) -> None:
    write(tmp_path, {".gitmodules": b'[submodule "l"]\n\turl = x\n'})
    assert codes(take_snapshot(local(tmp_path))) == {".gitmodules": "submodule"}
    write(tmp_path, {".gitmodules": b"#" * (snapshot_module.MAX_FILE_BYTES + 1)})
    skipped = [(item.path, item.code) for item in take_snapshot(local(tmp_path)).skipped]
    assert (".gitmodules", "submodule") in skipped


def test_a_long_line_of_spaces_in_gitmodules_is_quick(tmp_path: Path) -> None:
    write(tmp_path, {".gitmodules": b"path =" + b" " * 900_000 + b"\x00\n"})
    take_snapshot(local(tmp_path))


def test_a_file_and_a_folder_with_the_same_name_collide() -> None:
    members = [
        ("acme-x-ab/Lib", b"1", {}),
        ("acme-x-ab/lib/a.py", b"2", {}),
        ("acme-x-ab/lib-b.py", b"3", {}),
    ]
    result = from_tar(tar_bytes(*members))
    assert [file.path for file in result.files] == ["lib-b.py", "lib/a.py"]
    assert codes(result) == {"Lib": "case_collision"}


def test_a_path_through_too_many_folders_is_skipped() -> None:
    deep = "d/" * 65 + "a.py"
    result = from_tar(tar_bytes(("acme-x-ab/" + deep, b"", {}), ("acme-x-ab/a.py", b"", {})))
    assert codes(result) == {deep: "unsafe_path"}


def test_a_folder_that_is_swapped_while_it_is_read_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, other = tmp_path / "repo", tmp_path / "other"
    write(root, {"lib/a.py": b"1"})
    write(other, {"a.py": b"private"})
    real = snapshot_module._list_folder

    def swap(folder: Path) -> object:
        if folder.name == "lib":
            folder.rename(tmp_path / "moved")
            other.rename(folder)
        return real(folder)

    monkeypatch.setattr(snapshot_module, "_list_folder", swap)
    with pytest.raises(SnapshotError):
        take_snapshot(local(root))


@pytest.mark.parametrize("secret", [".env", "z/id_rsa", ".env.d/prod"])
def test_every_name_of_a_secret_file_is_left_out(tmp_path: Path, secret: str) -> None:
    root = tmp_path / "repo"
    write(root, {secret: b"secret", "m.py": b"code"})
    for name in ("a.py", "zz.py"):
        os.link(root / secret, root / name)
    os.link(root / "m.py", root / "same.py")  # two harmless names
    result = take_snapshot(local(root))
    assert [file.path for file in result.files] == ["m.py", "same.py"]
    assert {"a.py", "zz.py"} <= {path for path, code in codes(result).items() if code == "secret_file"}
