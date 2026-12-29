"""Client for the TypeScript worker (docs/TSWORKER_PROTOCOL.md).

`sma/fix/nodeworker.py` is an identical copy: `fix` may not import `scan`. A test keeps them equal.
"""

import base64
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import zlib
from collections.abc import Iterable, Mapping
from pathlib import Path, PurePosixPath
from typing import Any

from sma.contracts import Snapshot, sha256_hex
from sma.errors import WorkerError

PROTOCOL = 1
TS_SUFFIXES = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")
_WORKER = Path(__file__).resolve().parents[3] / "tsworker" / "worker.mjs"
_HEAP_MB = 1536
_TIMEOUT_S = 180
_MAX_REQUEST = 128 * 1024 * 1024
_MAX_REPLY = 32 * 1024 * 1024
_MAX_TYPES = 64 * 1024 * 1024
_MAX_UNPACKED = 512 * 1024 * 1024
_TYPE_SUFFIXES = (".d.ts", ".d.mts", ".d.cts")


def find_node() -> str | None:
    """The full path of Node.js, from the folders on PATH.

    Not `shutil.which`: on Windows that looks in the current folder first, which may be a repository we do not
    trust, and it accepts a `node.bat`.
    """
    name = "node.exe" if sys.platform == "win32" else "node"
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        folder = Path(entry.strip('"'))
        if not folder.is_absolute() or _is_current(folder):
            continue
        program = folder / name
        if program.is_file() and os.access(program, os.X_OK):
            return str(program)
    return None


def _is_current(folder: Path) -> bool:
    try:
        return folder.samefile(Path.cwd())
    except OSError:
        return False


def call_worker(op: str, body: Mapping[str, Any]) -> dict[str, Any]:
    """Run one worker process and return `result`. Raises WorkerError for every kind of failure."""
    request = json.dumps({"protocol": PROTOCOL, "op": op, **body}, ensure_ascii=False).encode()
    if len(request) > _MAX_REQUEST:
        raise WorkerError("The worker request is larger than 128 MB")
    node = find_node()
    if node is None or not _WORKER.is_file():
        raise WorkerError("Node or the TypeScript worker is not installed")
    keep = ("SYSTEMROOT", "SystemRoot", "TEMP", "TMP")
    environment = {name: os.environ[name] for name in keep if name in os.environ}
    with tempfile.TemporaryDirectory(prefix="sma-worker-") as folder:
        try:
            done = subprocess.run(
                [node, f"--max-old-space-size={_HEAP_MB}", str(_WORKER)],
                input=request,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                cwd=folder,
                env=environment,
                timeout=_TIMEOUT_S,
            )
        except subprocess.TimeoutExpired:
            raise WorkerError(f"The worker took longer than {_TIMEOUT_S} seconds") from None
        except OSError as error:
            raise WorkerError(f"The worker could not be started: {type(error).__name__}") from None
    if done.returncode != 0:
        raise WorkerError(f"The worker stopped with exit code {done.returncode}")
    return _read_reply(op, done.stdout)


def _read_reply(op: str, data: bytes) -> dict[str, Any]:
    if len(data) > _MAX_REPLY:
        raise WorkerError("The worker reply is larger than 32 MB")
    try:
        reply = json.loads(data)
    except ValueError:
        raise WorkerError("The worker reply is not one JSON value") from None
    if not isinstance(reply, dict) or reply.get("protocol") != PROTOCOL:
        raise WorkerError("The worker reply has an unexpected shape")
    if reply.get("ok") is True and reply.keys() == {"protocol", "ok", "op", "result"} and reply["op"] == op:
        result = reply["result"]
        if isinstance(result, dict):
            return result
    error = reply.get("error")
    if reply.get("ok") is False and isinstance(error, dict):
        raise WorkerError(f"The worker refused the request: {error.get('code')}")
    raise WorkerError("The worker reply has an unexpected shape")


def file_entries(files: Mapping[str, bytes]) -> list[dict[str, str]]:
    return [
        {"path": path, "sha256": sha256_hex(data), "content_b64": base64.b64encode(data).decode()}
        for path, data in sorted(files.items())
    ]


def find_tsconfig(snapshot: Snapshot) -> str | None:
    """The `tsconfig.json` nearest to the root."""
    found = [file.path for file in snapshot.files if PurePosixPath(file.path).name == "tsconfig.json"]
    return min(found, key=lambda path: (path.count("/"), path), default=None)


def sdk_entry(archive: bytes, package: str, version: str) -> dict[str, Any] | None:
    """The type files of an npm tarball. None if there are none, or it is not a readable tarball."""
    files: dict[str, bytes] = {}
    total = unpacked = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r|gz") as tar:
            for member in tar:
                unpacked += member.size
                if unpacked > _MAX_UNPACKED:
                    return None
                path = member.name.partition("/")[2]
                if not member.isfile() or not _is_type_file(path):
                    continue
                total += member.size
                stream = tar.extractfile(member)
                if total > _MAX_TYPES or stream is None:
                    return None
                files[path] = stream.read()
    except (tarfile.TarError, OSError, EOFError, zlib.error):
        return None
    if not any(path.endswith(_TYPE_SUFFIXES) for path in files):
        return None
    return {"package": package, "version": version, "files": file_entries(files)}


def _is_type_file(path: str) -> bool:
    parts: Iterable[str] = path.split("/")
    if any(part in ("", ".", "..") for part in parts) or "\\" in path or ":" in path:
        return False
    return path.endswith(_TYPE_SUFFIXES) or PurePosixPath(path).name == "package.json"
