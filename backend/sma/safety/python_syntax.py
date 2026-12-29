"""Would Python load this file? Nothing is run."""

import ast
import warnings


def still_loads(before: bytes | None, after: bytes) -> bool:
    """`ast.parse` accepts code that Python then refuses to load, such as `await` in a normal function or the
    same argument twice, so the new file is compiled. If the old one could not be compiled either, such a
    mistake is not ours and it only has to parse."""
    if _loads(after):
        return True
    return before is not None and not _loads(before) and _parses(after)


def _loads(source: bytes) -> bool:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            compile(source, "<edited file>", "exec", dont_inherit=True)
    except (SyntaxError, ValueError, RecursionError, MemoryError, OverflowError):
        return False
    return True


def _parses(source: bytes) -> bool:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return False
    return True
