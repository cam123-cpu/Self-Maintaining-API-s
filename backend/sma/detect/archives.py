"""Read SDK archives as data. Nothing is installed, built or imported."""

import io
import tarfile
import zipfile
from pathlib import Path, PurePosixPath

from sma.errors import InputLimitExceeded, InvalidSpec

MAX_ENTRIES = 40_000
MAX_FILE_BYTES = 10_000_000
MAX_TOTAL_BYTES = 200_000_000


def unpack_wheel(data: bytes, target: Path) -> None:
    """Write the wheel's Python sources, and nothing else, below `target`."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            _check_count(len(entries))
            total = 0
            for entry in entries:
                if entry.is_dir() or not entry.filename.endswith((".py", ".pyi")):
                    continue
                name = _safe_name(entry.filename)
                total += entry.file_size
                _check_size(entry.file_size, total)
                path = target / name
                path.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(entry) as source:
                    # The declared size may lie, so the read has its own limit.
                    content = source.read(MAX_FILE_BYTES + 1)
                _check_size(len(content), total)
                path.write_bytes(content)
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, OSError, EOFError) as error:
        raise InvalidSpec("the wheel cannot be read") from error


def read_declarations(data: bytes) -> dict[str, str]:
    """`.d.ts` files of an npm tarball by path inside the package."""
    result: dict[str, str] = {}
    total = count = 0
    try:
        with tarfile.open(fileobj=_CappedGzip(data), mode="r|") as archive:
            for entry in archive:
                count += 1
                _check_count(count)
                if not entry.isfile() or not entry.name.endswith((".d.ts", ".d.mts", ".d.cts")):
                    continue
                name = _safe_name(entry.name)
                total += entry.size
                _check_size(entry.size, total)
                source = archive.extractfile(entry)
                if source is not None:
                    result[name.partition("/")[2]] = source.read().decode("utf-8", "replace")
    except (tarfile.TarError, OSError, EOFError) as error:
        raise InvalidSpec("the npm tarball cannot be read") from error
    return result


class _CappedGzip(io.RawIOBase):
    """Stops a compression bomb while it is being unpacked."""

    def __init__(self, data: bytes) -> None:
        import gzip

        self._source = gzip.GzipFile(fileobj=io.BytesIO(data))
        self._read = 0

    def readable(self) -> bool:
        return True

    def read(self, size: int = -1) -> bytes:
        chunk = self._source.read(size)
        self._read += len(chunk)
        _check_size(0, self._read)
        return chunk


def _safe_name(name: str) -> str:
    path = PurePosixPath(name)
    if "\\" in name or ":" in name or path.is_absolute() or ".." in path.parts:
        raise InvalidSpec("the archive holds an unsafe path")
    return str(path)


def _check_count(count: int) -> None:
    if count > MAX_ENTRIES:
        raise InputLimitExceeded("the archive holds too many files")


def _check_size(size: int, total: int) -> None:
    if size > MAX_FILE_BYTES or total > MAX_TOTAL_BYTES:
        raise InputLimitExceeded("the archive is too large when unpacked")
