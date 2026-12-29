"""Does a Python call have the old form described by a `RewriteArgs`?

`sma/fix/pycalls.py` is an identical copy: `fix` may not import `scan`. A test keeps them equal.
"""

from dataclasses import dataclass, field
from typing import Literal

import libcst as cst

from sma.contracts import AbstentionCode, OldArg, PassArg, RewriteArgs


@dataclass(frozen=True)
class CallMatch:
    """`old`: every argument was matched. `unsure`: affected, but the codemod must abstain.
    `other`: the call already has the new form, or does not use what changed."""

    status: Literal["old", "unsure", "other"]
    code: AbstentionCode = "conditions_not_met"
    detail: str = ""
    args: dict[str, cst.Arg] = field(default_factory=dict)
    kept: tuple[cst.Arg, ...] = ()


def match_call(call: cst.Call, transform: RewriteArgs) -> CallMatch:
    if any(arg.star for arg in call.args):
        return CallMatch("unsure", "dynamic_arguments", "The call uses *args or **kwargs")
    found: dict[str, cst.Arg] = {}
    kept: list[cst.Arg] = []
    unmatched: list[str] = []
    for index, arg in enumerate(call.args):
        name = arg.keyword.value if arg.keyword else None
        if name in transform.keep_keywords:
            kept.append(arg)
            continue
        old = next((item for item in transform.old_args if _names(item, index, name)), None)
        if old is None or old.ref in found:
            unmatched.append(name or f"argument {index + 1}")
        else:
            found[old.ref] = arg
    missing = [item.ref for item in transform.old_args if item.required and item.ref not in found]
    new_form = _match_new_form(call, transform)
    if new_form is not None:
        if missing or unmatched or new_form == found:
            return CallMatch("other")
        return CallMatch("unsure", detail="The old and the new form look the same here")
    if missing:
        # Old and new arguments mixed in one call: something is left over that we cannot explain.
        if found and unmatched:
            return CallMatch("unsure", detail=f"Cannot match {', '.join(unmatched)}")
        return CallMatch("other")
    if not found:
        return CallMatch("other")
    if unmatched:
        return CallMatch("unsure", detail=f"Cannot match {', '.join(unmatched)}")
    for item in transform.old_args:
        if item.value == "string" and item.ref in found and not _is_string(found[item.ref].value):
            return CallMatch("unsure", detail=f"{item.ref!r} is not proven to be a string")
    return CallMatch("old", args=found, kept=tuple(kept))


def _names(item: OldArg, index: int, name: str | None) -> bool:
    return item.keyword == name if name is not None else item.position == index


def _match_new_form(call: cst.Call, transform: RewriteArgs) -> dict[str, cst.Arg] | None:
    """Read the call as the new form. None if it cannot be that."""
    passes = [arg for arg in transform.new_args if isinstance(arg, PassArg)]
    positional = [arg.ref for arg in passes if arg.keyword is None]
    keywords = {arg.keyword: arg.ref for arg in passes if arg.keyword}
    found: dict[str, cst.Arg] = {}
    for index, arg in enumerate(call.args):
        name = arg.keyword.value if arg.keyword else None
        if name in transform.keep_keywords:
            continue
        ref = keywords.get(name) if name else (positional[index] if index < len(positional) else None)
        if ref is None:
            return None
        found[ref] = arg
    if any(item.required and item.ref not in found for item in transform.old_args):
        return None
    return found


def _is_string(node: cst.BaseExpression) -> bool:
    if isinstance(node, cst.SimpleString):
        return isinstance(node.evaluated_value, str)
    if isinstance(node, cst.ConcatenatedString):
        return _is_string(node.left) and _is_string(node.right)
    return isinstance(node, cst.FormattedString)
