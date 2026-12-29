"""Pack `fixtures/specs/sdk-src/` into wheels and npm tarballs: python evals/tools/build_sdks.py

The archives are committed. Building is deterministic and stores files uncompressed, so a rebuild on any
machine gives the same bytes; a test checks that.
"""

import gzip
import io
import tarfile
import zipfile
from pathlib import Path

SPECS = Path(__file__).resolve().parents[2] / "fixtures" / "specs"
SOURCES = SPECS / "sdk-src"
TARGET = SPECS / "sdk"
EPOCH = (2026, 1, 1, 0, 0, 0)


def _files(folder: Path) -> list[tuple[str, bytes]]:
    paths = sorted(path for path in folder.rglob("*") if path.is_file() and "__pycache__" not in path.parts)
    return [(path.relative_to(folder).as_posix(), path.read_bytes()) for path in paths]


def build_wheel(folder: Path) -> bytes:
    name, _, version = folder.name.rpartition("-")
    metadata = f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n".encode()
    files = [*_files(folder), (f"{name}-{version}.dist-info/METADATA", metadata)]
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as archive:
        for path, data in files:
            entry = zipfile.ZipInfo(path, EPOCH)
            entry.create_system = 3
            entry.external_attr = 0o644 << 16
            archive.writestr(entry, data)
    return buffer.getvalue()


def build_tarball(folder: Path) -> bytes:
    buffer = io.BytesIO()
    with (
        gzip.GzipFile(fileobj=buffer, mode="wb", compresslevel=0, mtime=0, filename="") as packed,
        tarfile.open(fileobj=packed, mode="w", format=tarfile.USTAR_FORMAT) as archive,
    ):
        for path, data in _files(folder):
            entry = tarfile.TarInfo(f"package/{path}")
            entry.size = len(data)
            entry.mode = 0o644
            archive.addfile(entry, io.BytesIO(data))
    return buffer.getvalue()


def build_all() -> dict[str, bytes]:
    result = {}
    for folder in sorted((SOURCES / "python").iterdir()):
        result[f"{folder.name}-py3-none-any.whl"] = build_wheel(folder)
    for folder in sorted((SOURCES / "npm").iterdir()):
        result[f"{folder.name}.tgz"] = build_tarball(folder)
    return result


def main() -> None:
    TARGET.mkdir(exist_ok=True)
    for name, data in build_all().items():
        (TARGET / name).write_bytes(data)
        print(name, len(data))


if __name__ == "__main__":
    main()
