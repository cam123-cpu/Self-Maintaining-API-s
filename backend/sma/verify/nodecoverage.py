"""Which lines of a script ran completely, from the raw coverage files of V8."""

import json
from collections.abc import Set
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from urllib.request import url2pathname

from sma.errors import RunnerError

MAX_FILE_BYTES = 50_000_000
# V8 may count the end of a block after a `return` as not run.
CLOSERS = frozenset("})];,")


def node_lines(folder: Path, work: Path, unproven: Set[str] = frozenset()) -> dict[str, set[int]]:
    """A line counts when one process ran every part of it, so a branch not taken keeps it out.

    `unproven` are test files with a test that did not pass. What their processes ran is not counted.
    """
    lines: dict[str, set[int]] = {}
    for file in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        ran: dict[str, set[int]] = {}
        for script in _scripts(file):
            path = _source_path(script["url"], work)
            if path is not None:
                source = path.read_bytes().decode("utf-8-sig", errors="replace")
                ran[path.relative_to(work).as_posix()] = _lines_that_ran(source, script["functions"])
        if not unproven & ran.keys():
            for name, numbers in ran.items():
                lines.setdefault(name, set()).update(numbers)
    return lines


def _scripts(file: Path) -> list[dict[str, Any]]:
    try:
        if file.stat().st_size > MAX_FILE_BYTES:
            raise RunnerError("the coverage of the test run is too large")
        value = json.loads(file.read_bytes())
    except (OSError, ValueError):
        return []  # a process that was cut off proves nothing about the lines it ran
    scripts: list[dict[str, Any]] = value["result"]
    return scripts


def _source_path(url: str, work: Path) -> Path | None:
    parts = urlsplit(url)
    if parts.scheme != "file":
        return None
    path = Path(url2pathname(parts.path))
    return path if path.is_relative_to(work) and path.is_file() else None


def _lines_that_ran(source: str, functions: list[dict[str, Any]]) -> set[int]:
    """Offsets of V8 count UTF-16 units. A smaller range is more exact than the one around it."""
    units = source.encode("utf-16-le")
    ran = bytearray(len(units) // 2)
    ranges = [item for function in functions for item in function["ranges"]]
    for item in sorted(ranges, key=lambda item: item["startOffset"] - item["endOffset"]):
        start, end = item["startOffset"], min(item["endOffset"], len(ran))
        ran[start:end] = bytes([item["count"] > 0]) * max(end - start, 0)
    lines: set[int] = set()
    offset = 0
    for number, line in enumerate(source.split("\n"), start=1):
        position, seen, complete = offset, False, True
        for char in line:
            width = 2 if ord(char) > 0xFFFF else 1
            if not char.isspace() and char not in CLOSERS:
                seen = True
                complete = complete and ran[position] == 1
            position += width
        if seen and complete:
            lines.add(number)
        offset = position + 1
    return lines
