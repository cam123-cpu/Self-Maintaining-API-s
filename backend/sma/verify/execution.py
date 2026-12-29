"""Did a test run the edited code? Works on line numbers, so it can say less than it seems to."""

import ast
from collections.abc import Mapping, Sequence

from sma.contracts import CallSite, Edit, SuiteResult
from sma.verify.shift import edited_lines


def executed_sites(
    sites: Sequence[CallSite], edits: Sequence[Edit], contents: Mapping[str, bytes], after: SuiteResult
) -> dict[str, bool]:
    """A site counts as executed only when a line of every one of its edits ran."""
    ran = {item.path: set(item.lines) for item in after.executed}
    result: dict[str, bool] = {}
    for site in sites:
        own = [edit for edit in edits if edit.site_id == site.id]
        same_file = [edit for edit in edits if edit.path == site.path]
        data = contents[site.path]
        spans = [edited_lines(edit, same_file, data) for edit in own]
        lines = ran.get(site.path, set())
        hit = bool(spans) and all(any(first <= line <= last for line in lines) for first, last in spans)
        if hit and site.language == "python":
            optional = optional_lines(data)
            hit = not any(line in optional for first, last in spans for line in range(first, last + 1))
        result[site.id] = hit
    return result


def optional_lines(source: bytes) -> set[int]:
    """Lines where part of the code may not have run although the line did.

    `f = lambda p: p["fee"]` runs when the function is made, not when it is called. The same goes for the
    branches of `a if b else c`, the right side of `and` and `or`, the body of a comprehension, and a block
    on the line of its header, such as `def fee(p): return p["fee"]` or `if p: return p["fee"]`.
    """
    text = source.splitlines()
    lines: set[int] = set()
    for node in ast.walk(ast.parse(source)):
        parts: list[ast.expr] | list[ast.stmt] = []
        if isinstance(node, ast.Lambda):
            parts = [node.body]
        elif isinstance(node, ast.IfExp):
            parts = [node.body, node.orelse]
        elif isinstance(node, ast.BoolOp):
            parts = node.values[1:]
        elif isinstance(node, ast.ListComp | ast.SetComp | ast.GeneratorExp):
            parts = [node.elt, *_conditions(node.generators)]
        elif isinstance(node, ast.DictComp):
            parts = [node.key, node.value, *_conditions(node.generators)]
        elif isinstance(node, ast.Compare):
            parts = node.comparators[1:]
        elif isinstance(node, ast.Assert):
            parts = [node.msg] if node.msg is not None else []
        else:
            parts = _blocks_on_a_header_line(node, text)
        for part in parts:
            lines.update(range(part.lineno, (part.end_lineno or part.lineno) + 1))
    return lines


def _conditions(generators: Sequence[ast.comprehension]) -> list[ast.expr]:
    return [test for generator in generators for test in generator.ifs]


def _blocks_on_a_header_line(node: ast.AST, text: Sequence[bytes]) -> list[ast.stmt]:
    found: list[ast.stmt] = []
    for name in ("body", "orelse", "finalbody"):
        block = getattr(node, name, None)
        if isinstance(block, list) and block and not isinstance(node, ast.Module):
            first = block[0]
            if text[first.lineno - 1][: first.col_offset].strip():
                found.extend(block)
    return found
