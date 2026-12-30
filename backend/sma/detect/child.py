"""Entry point of the child process that reads untrusted files. Started by `isolate.run_job`.

One JSON job on stdin, one JSON reply on stdout. It writes only inside the job's `work_dir`.
"""

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

if __name__ == "__main__":  # `-I` leaves our own package off the import path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sma.detect.findings import Findings
from sma.detect.identity import (
    Identity,
    verify_openapi,
    verify_pinned,
    verify_same_extent,
    verify_tarball,
    verify_wheel,
)
from sma.detect.limits import MAX_INPUT_BYTES, limit_memory
from sma.detect.load import Document, load_document
from sma.errors import ArtifactIdentityError, DetectError, InputLimitExceeded


def run(job: dict[str, Any]) -> dict[str, Any]:
    kind = job["kind"]
    old, new = _read(job["old"]), _read(job["new"])
    # Nothing is compared before both files have proved what they are.
    before, first = _identify(kind, "old", old, job["old"]["expected"])
    after, second = _identify(kind, "new", new, job["new"]["expected"])
    if job["old"]["expected"]["identity"] == "pinned":
        verify_same_extent(first, second, job["old"]["expected"]["excerpts"])
    return {**_compare(job, old, new, [before, after]), "identities": [vars(first), vars(second)]}


def _identify(kind: str, age: str, data: bytes, expected: dict[str, Any]) -> tuple[Document | None, Identity]:
    name, version = expected["name"], expected["version"]
    try:
        document = load_document(data) if kind == "openapi" else None
        if expected["identity"] == "pinned":
            identity = verify_pinned(data, name, version, expected["pins"])
        elif document is not None:
            identity = verify_openapi(document, data, expected["title"], version, expected["base_urls"])
        else:
            identity = (verify_wheel if kind == "python_sdk" else verify_tarball)(data, name, version)
    except ArtifactIdentityError as error:
        raise ArtifactIdentityError(
            f"the {age} file is not proved to be {name} {version}: {error}"
        ) from error
    except DetectError as error:
        raise type(error)(f"the {age} file cannot be used: {error}") from error
    return document, identity


def _compare(job: dict[str, Any], old: bytes, new: bytes, documents: list[Document | None]) -> dict[str, Any]:
    kind = job["kind"]
    before, after = documents
    if before is not None and after is not None:
        return _openapi(before, after, job["probes"])
    if kind == "python_sdk":
        from sma.detect.sdk_python import diff_wheels

        findings, answers = diff_wheels(old, new, job["import_name"], Path(job["work_dir"]), job["probes"])
        return {**_reply(findings), "probes": answers}
    from sma.detect.sdk_typescript import find_symbols

    return {**_reply(Findings()), "probes": find_symbols(old, new, job["probes"])}


def _openapi(before: Document, after: Document, probes: list[list[str]]) -> dict[str, Any]:
    from sma.detect.openapi import diff_documents, has_pointer, server_urls

    answers = [[has_pointer(document, *probe) for document in (before, after)] for probe in probes]
    urls = [*server_urls(before), *server_urls(after)]
    return {**_reply(diff_documents(before, after)), "probes": answers, "servers": list(dict.fromkeys(urls))}


def _read(source: dict[str, Any]) -> bytes:
    with Path(source["path"]).open("rb") as file:
        data = file.read(MAX_INPUT_BYTES + 1)
    if len(data) > MAX_INPUT_BYTES:
        raise InputLimitExceeded(f"a file is larger than {MAX_INPUT_BYTES} bytes")
    if hashlib.sha256(data).hexdigest() != source["sha256"]:
        raise DetectError("a file changed while it was being read")
    return data


def _reply(findings: Findings) -> dict[str, Any]:
    items = [vars(item) for item in findings.items.values()]
    return {"findings": items, "ignored": findings.ignored, "notes": findings.notes, "servers": []}


def main() -> int:
    job = json.loads(sys.stdin.buffer.read())
    limit_memory(job["max_memory"])
    try:
        reply = {"ok": True, **run(job)}
    except DetectError as error:
        reply = {"ok": False, "code": error.code, "message": str(error)}
    except (MemoryError, RecursionError):
        message = "the file needs too much memory"
        reply = {"ok": False, "code": InputLimitExceeded.code, "message": message}
    except Exception as error:  # the parent cannot see a traceback, only this name
        reply = {
            "ok": False,
            "code": DetectError.code,
            "message": f"the reader failed: {type(error).__name__}",
        }
    sys.stdout.buffer.write(json.dumps(reply).encode())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
