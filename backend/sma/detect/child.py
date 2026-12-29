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
from sma.detect.limits import limit_memory
from sma.errors import DetectError, InputLimitExceeded


def run(job: dict[str, Any]) -> dict[str, Any]:
    kind = job["kind"]
    old, new = _read(job["old"]), _read(job["new"])
    if kind == "openapi":
        return _openapi(old, new, job["probes"])
    if kind == "python_sdk":
        from sma.detect.sdk_python import diff_wheels

        findings, answers = diff_wheels(old, new, job["import_name"], Path(job["work_dir"]), job["probes"])
        return {**_reply(findings), "probes": answers}
    from sma.detect.sdk_typescript import find_symbols

    return {**_reply(Findings()), "probes": find_symbols(old, new, job["probes"])}


def _openapi(old: bytes, new: bytes, probes: list[list[str]]) -> dict[str, Any]:
    from sma.detect.load import load_document
    from sma.detect.openapi import diff_documents, has_pointer, server_urls

    before, after = load_document(old), load_document(new)
    answers = [[has_pointer(document, *probe) for document in (before, after)] for probe in probes]
    urls = [*server_urls(before), *server_urls(after)]
    return {**_reply(diff_documents(before, after)), "probes": answers, "servers": list(dict.fromkeys(urls))}


def _read(source: dict[str, str]) -> bytes:
    data = Path(source["path"]).read_bytes()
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
