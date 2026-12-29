"""The five transforms for Python. Conditions are in the docstrings of `sma.contracts`.

Each rule returns replacements for byte ranges, or raises `Abstain`. Details never quote customer code.
"""

import ast
import re
from collections.abc import Callable, Iterable, Iterator
from typing import NamedTuple

import libcst as cst
from libcst.metadata import Assignment, ImportAssignment

from sma.contracts import (
    AbstentionCode,
    CallSite,
    ChangeSpec,
    MoveResponseField,
    PassArg,
    RenameRequestField,
    RenameSymbol,
    RewriteArgs,
    SetVersionPin,
)

from .pycalls import match_call
from .pysource import PySource, dotted, import_module, is_reference, is_written, string_value

_MISSING = ("None",)
_READERS = ("get",)


class Replacement(NamedTuple):
    start: int
    end: int
    text: str


class Abstain(Exception):
    def __init__(self, code: AbstentionCode, detail: str) -> None:
        super().__init__(detail)
        self.code: AbstentionCode = code
        self.detail = detail


# Yields (path, content) of the other Python files that contain a word.
OtherFiles = Callable[[str], Iterable[tuple[str, bytes]]]


def rewrite(source: PySource, site: CallSite, change: ChangeSpec, others: OtherFiles) -> list[Replacement]:
    transform = change.transform
    if isinstance(transform, RenameSymbol):
        return _rename_symbol(source, site, change, transform, others)
    if isinstance(transform, RewriteArgs):
        return _rewrite_args(source, site, transform)
    if isinstance(transform, RenameRequestField):
        return _rename_request_field(source, site, transform)
    if isinstance(transform, MoveResponseField):
        return _move_response_field(source, site, transform)
    assert isinstance(transform, SetVersionPin)
    return _set_version_pin(source, site, transform, others)


def _replace(source: PySource, node: cst.CSTNode, text: str) -> Replacement:
    return Replacement(*source.span(node), text)


# --- rename_symbol ---


def _rename_symbol(
    source: PySource, site: CallSite, change: ChangeSpec, transform: RenameSymbol, others: OtherFiles
) -> list[Replacement]:
    symbol = change.location.symbol
    assert symbol is not None
    old = symbol.name.rsplit(".", 1)[-1]
    if source.find(site.start_byte, site.end_byte, cst.SimpleString) is not None:
        raise Abstain("dynamic_code", "The name is in a string")
    token = source.find(site.start_byte, site.end_byte, cst.Name)
    if not isinstance(token, cst.Name) or token.value != old:
        raise Abstain("conditions_not_met", "The code at the site is not what the scan saw")
    parent = source.parent(token)
    if isinstance(parent, cst.FunctionDef):
        raise Abstain("unsupported_syntax", "The code declares this member itself")
    if isinstance(parent, cst.Attribute) and parent.attr is token:
        # The scan names the attribute itself when a module of the repository gives it.
        if site.target not in {access.replace(":", ".") for access in symbol.access}:
            raise Abstain(
                "public_reexport", "A module of this repository gives the name, and it keeps the old one"
            )
        return [_replace(source, token, transform.new_name)]
    if isinstance(parent, cst.ImportAlias) and parent.asname is not None:
        _check_origin(source, parent, change)
        return [_replace(source, token, transform.new_name)]
    _check_binding(source, token, change, transform, others)
    return [_replace(source, token, transform.new_name)]


def _check_origin(source: PySource, alias: cst.ImportAlias, change: ChangeSpec) -> None:
    symbol = change.location.symbol
    assert symbol is not None
    statement = next(
        item for item in source.ancestors(alias) if isinstance(item, cst.Import | cst.ImportFrom)
    )
    module = import_module(statement, source.path) if isinstance(statement, cst.ImportFrom) else ""
    if f"{module}.{alias.evaluated_name}" not in {access.replace(":", ".") for access in symbol.access}:
        raise Abstain("public_reexport", "The name comes from another local module, which keeps the old name")


def _check_binding(
    source: PySource, token: cst.Name, change: ChangeSpec, transform: RenameSymbol, others: OtherFiles
) -> None:
    """A name that is imported directly changes everywhere in the file, or nowhere."""
    old = token.value
    in_import = isinstance(source.parent(token), cst.ImportAlias)
    bindings = list(source.scope(token)[old])
    captured = any(source.is_captured(node, old) for node in source.nodes() if isinstance(node, cst.Name))
    if len(bindings) != 1 or not isinstance(bindings[0], ImportAssignment) or captured:
        raise Abstain("conditions_not_met", "The name is bound in more than one way in this file")
    binding = bindings[0]
    alias = _alias_of(binding, old)
    if alias is None:
        raise Abstain("conditions_not_met", "The import of this name was not found")
    _check_origin(source, alias, change)
    if any(scope[transform.new_name] and scope is source.scope(token) for scope in source.scopes()) or any(
        isinstance(node, cst.Name) and node.value == transform.new_name and _is_bare(source, node)
        for node in source.nodes()
    ):
        raise Abstain("name_conflict", "The new name is already used in this file")
    if source.path.endswith("__init__.py"):
        code: AbstentionCode = "public_reexport" if in_import else "linked_site_abstained"
        raise Abstain(code, "The package exports this name")
    if _in_dunder_all(source, old):
        code = "public_reexport" if in_import else "linked_site_abstained"
        raise Abstain(code, "The name is listed in __all__")
    # The scan reports exactly these uses. Any other one would keep the old name.
    uses = [access.node for access in binding.references]
    if not all(isinstance(node, cst.Name) and is_reference(source, node) for node in uses):
        raise Abstain("linked_site_abstained", "Another use of this import cannot be renamed")
    if _in_string_annotation(source, old):
        raise Abstain("linked_site_abstained", "The name is also used in a string annotation")
    if any(_uses_from(source.path, path, data, old) for path, data in others(old)):
        code = "public_reexport" if in_import else "linked_site_abstained"
        raise Abstain(code, "Another file imports this name from here")


def _alias_of(binding: ImportAssignment, name: str) -> cst.ImportAlias | None:
    node = binding.node
    names = node.names if isinstance(node, cst.Import | cst.ImportFrom) else ()
    if isinstance(names, cst.ImportStar):
        return None
    return next((item for item in names if item.evaluated_name == name and item.asname is None), None)


def _is_bare(source: PySource, node: cst.Name) -> bool:
    parent = source.parent(node)
    if isinstance(parent, cst.Attribute):
        return parent.value is node
    if isinstance(parent, cst.Arg):
        return parent.value is node
    if isinstance(parent, cst.ImportAlias) and parent.asname is not None:
        return False
    return not (
        isinstance(parent, cst.FunctionDef) and isinstance(source.enclosing_class(parent), cst.ClassDef)
    )


def _in_dunder_all(source: PySource, name: str) -> bool:
    for node in source.nodes():
        targets: list[cst.BaseExpression] = []
        if isinstance(node, cst.Assign):
            targets = [item.target for item in node.targets]
        elif isinstance(node, cst.AnnAssign | cst.AugAssign):
            targets = [node.target]
        elif isinstance(node, cst.Call) and isinstance(node.func, cst.Attribute):
            targets = [node.func.value]
        if any(dotted(item) == "__all__" for item in targets):
            if any(string_value(item) == name for item in _below(node)):
                return True
    return False


def _in_string_annotation(source: PySource, name: str) -> bool:
    word = re.compile(rf"\b{re.escape(name)}\b")
    for node in source.nodes():
        if isinstance(node, cst.Annotation):
            if any(word.search(string_value(item) or "") for item in _below(node)):
                return True
    return False


def _uses_from(own: str, path: str, data: bytes, name: str) -> bool:
    """Does the file at `path` take `name` from the module at `own`? Only last parts of modules count."""
    module = own.removesuffix(".py").removesuffix("/__init__").rsplit("/", 1)[-1]
    try:
        tree = ast.parse(data)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return True
    bound: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            bound |= {item.asname or item.name for item in node.names if item.name.split(".")[-1] == module}
        elif isinstance(node, ast.ImportFrom):
            if (node.module or "").split(".")[-1] == module and any(
                item.name in (name, "*") for item in node.names
            ):
                return True
            bound |= {item.asname or item.name for item in node.names if item.name == module}
    return any(
        isinstance(node, ast.Attribute) and node.attr == name and ast.unparse(node.value) in bound
        for node in ast.walk(tree)
    )


def _below(node: cst.CSTNode) -> Iterator[cst.CSTNode]:
    yield node
    for child in node.children:
        yield from _below(child)


# --- rewrite_args ---


def _rewrite_args(source: PySource, site: CallSite, transform: RewriteArgs) -> list[Replacement]:
    call = source.find(site.start_byte, site.end_byte, cst.Call)
    if not isinstance(call, cst.Call):
        raise Abstain("conditions_not_met", "The code at the site is not what the scan saw")
    match = match_call(call, transform)
    if match.status == "unsure":
        raise Abstain(match.code, match.detail)
    if match.status == "other":
        raise Abstain("conditions_not_met", "The call does not have the old form")
    kept = {id(arg) for arg in match.kept}
    given = [arg for arg in call.args if id(arg) not in kept]
    if any(id(arg) in kept for arg in call.args[: len(given)]):
        raise Abstain("conditions_not_met", "Other keyword arguments stand between the ones that change")
    wanted: list[tuple[cst.Arg, str | None]] = []
    gap = False
    for item in transform.new_args:
        assert isinstance(item, PassArg)
        if item.ref not in match.args:
            gap = True
        elif gap and item.keyword is None:
            raise Abstain("conditions_not_met", "An optional argument is absent before a positional one")
        else:
            wanted.append((match.args[item.ref], item.keyword))
    moved = any(arg is not old for (arg, _), old in zip(wanted, given, strict=True))
    complex_args = [arg for arg in given if not _is_simple(arg.value)]
    if moved and len(complex_args) > 1:
        raise Abstain("side_effects", "More than one moved argument could have side effects")
    name = _callee_name(call)
    for arg in complex_args:
        if any(isinstance(item, cst.Call) and _callee_name(item) == name for item in _below(arg.value)):
            raise Abstain("conditions_not_met", "A call of the same name is inside the arguments")
    if any(arg.value.lpar for arg in given if hasattr(arg.value, "lpar")):
        # The span of an expression leaves out its own parentheses.
        raise Abstain("unsupported_syntax", "An argument has its own parentheses")
    if any(_needs_parentheses(arg, keyword, len(call.args)) for arg, keyword in wanted):
        raise Abstain("unsupported_syntax", "An argument needs parentheses in the new form")
    if _has_comment(call):
        raise Abstain("comment_would_be_lost", "There is a comment between the arguments")

    # One value stays where it is, preferably the complex one; only text around it changes.
    anchor = (complex_args or [wanted[0][0]])[0]
    spans = [source.span(arg) for arg in given]
    before, after = "", ""
    seen = False
    for index, (arg, keyword) in enumerate(wanted):
        piece = _separator(source, spans, index) + (f"{keyword}=" if keyword else "")
        if arg is anchor:
            before, seen = before + piece, True
        elif seen:
            after += piece + source.text(arg.value)
        else:
            before += piece + source.text(arg.value)
    start, end = source.span(anchor.value)
    edits = [
        Replacement(spans[0][0], start, before),
        Replacement(end, source.span(given[-1].value)[1], after),
    ]
    edits = [edit for edit in edits if source.data[edit.start : edit.end] != edit.text.encode()]
    if not edits:
        raise Abstain("conditions_not_met", "The call already has the new form")
    return edits


def _needs_parentheses(arg: cst.Arg, keyword: str | None, count: int) -> bool:
    """`f(x for x in y)` and `f(x := 1)` are valid only as they are."""
    if isinstance(arg.value, cst.GeneratorExp):
        return keyword is not None or count > 1
    return isinstance(arg.value, cst.NamedExpr) and keyword is not None


def _separator(source: PySource, spans: list[tuple[int, int]], index: int) -> str:
    if index == 0:
        return ""
    return source.data[spans[index - 1][1] : spans[index][0]].decode()


def _callee_name(call: cst.Call) -> str | None:
    return call.func.attr.value if isinstance(call.func, cst.Attribute) else dotted(call.func)


def _is_simple(node: cst.BaseExpression) -> bool:
    if isinstance(node, cst.Attribute):
        return _is_simple(node.value)
    return isinstance(node, cst.Name | cst.SimpleString | cst.BaseNumber)


def _has_comment(call: cst.Call) -> bool:
    parts: list[cst.CSTNode] = [call.whitespace_before_args]
    for arg in call.args:
        parts += [arg.whitespace_after_arg, arg.whitespace_after_star]
        if isinstance(arg.comma, cst.Comma):
            parts += [arg.comma.whitespace_before, arg.comma.whitespace_after]
    return any(isinstance(item, cst.Comment) for part in parts for item in _below(part))


# --- rename_request_field ---


def _rename_request_field(
    source: PySource, site: CallSite, transform: RenameRequestField
) -> list[Replacement]:
    call = source.find(site.start_byte, site.end_byte, cst.Call)
    if not isinstance(call, cst.Call):
        raise Abstain("conditions_not_met", "The code at the site is not what the scan saw")
    if any(arg.star for arg in call.args):
        raise Abstain("dynamic_arguments", "The call uses *args or **kwargs")
    bodies = [arg.value for arg in call.args if arg.keyword is not None and arg.keyword.value == "json"]
    if len(bodies) != 1:
        raise Abstain("conditions_not_met", "The body is not passed as json=")
    display = _body_display(source, call, bodies[0], transform)
    edits: list[Replacement] = []
    for target in _descend(display, transform.container):
        edits += _rename_key(source, target, transform)
    if not edits:
        raise Abstain("conditions_not_met", "The field is not in the body")
    if any(edit.start < site.window.start_byte or edit.end > site.window.end_byte for edit in edits):
        raise Abstain("conditions_not_met", "The body is made outside the function that sends it")
    return edits


def _body_display(
    source: PySource, call: cst.Call, body: cst.BaseExpression, transform: RenameRequestField
) -> cst.Dict:
    if isinstance(body, cst.Dict):
        return body
    unclear = Abstain("conditions_not_met", "The body is not one literal in this function")
    if not isinstance(body, cst.Name):
        raise unclear
    bindings = [item for item in source.scope(body)[body.value] if isinstance(item, Assignment)]
    if source.is_captured(body, body.value):
        raise unclear
    if len(bindings) != 1 or source.enclosing_function(bindings[0].node) is not source.enclosing_function(
        call
    ):
        raise unclear
    target = source.parent(bindings[0].node)
    statement = source.parent(target) if isinstance(target, cst.AssignTarget) else target
    value = statement.value if isinstance(statement, cst.Assign | cst.AnnAssign) else None
    if not isinstance(value, cst.Dict) or (isinstance(statement, cst.Assign) and len(statement.targets) != 1):
        raise unclear
    for access in bindings[0].references:
        if access.node is body:
            continue
        if not _reads_other_key(source, access.node, transform):
            raise Abstain("conditions_not_met", "The body is also used in another place")
    return value


def _reads_other_key(source: PySource, node: cst.CSTNode, transform: RenameRequestField) -> bool:
    """`body["amount"]` as a value: it cannot see the renamed key and does not change the body."""
    parent = source.parent(node)
    if transform.container or not isinstance(parent, cst.Subscript) or parent.value is not node:
        return False
    key = _subscript_key(parent)
    return key is not None and key != transform.old_name and not is_written(source, parent)


def _descend(display: cst.Dict, container: tuple[str, ...]) -> list[cst.Dict]:
    current: list[cst.BaseExpression] = [display]
    for key in container:
        inner: list[cst.BaseExpression] = []
        for node in current:
            if key == "*":
                if not isinstance(node, cst.List):
                    raise Abstain("conditions_not_met", "A part of the body is not a literal")
                if any(isinstance(item, cst.StarredElement) for item in node.elements):
                    raise Abstain("dynamic_arguments", "The body has an unpacked list")
                inner += [item.value for item in node.elements]
            else:
                if not isinstance(node, cst.Dict):
                    raise Abstain("conditions_not_met", "A part of the body is not a literal")
                inner += [item.value for item in _elements(node) if string_value(item.key) == key]
        current = inner
    found = [node for node in current if isinstance(node, cst.Dict)]
    if len(found) != len(current):
        raise Abstain("conditions_not_met", "A part of the body is not a literal")
    return found


def _elements(node: cst.Dict) -> list[cst.DictElement]:
    found = [item for item in node.elements if isinstance(item, cst.DictElement)]
    if len(found) != len(node.elements) or any(string_value(item.key) is None for item in found):
        raise Abstain("dynamic_arguments", "The body has ** or a computed key")
    return found


def _rename_key(source: PySource, node: cst.Dict, transform: RenameRequestField) -> list[Replacement]:
    elements = _elements(node)
    names = [string_value(item.key) for item in elements]
    if transform.old_name not in names:
        return []
    if transform.new_name in names:
        raise Abstain("name_conflict", "The new field is already in the body")
    if names.count(transform.old_name) > 1:
        raise Abstain("conditions_not_met", "The field is written twice")
    element = elements[names.index(transform.old_name)]
    edits = [_replace(source, element.key, _like(element.key, transform.new_name))]
    if transform.wrap == "list":
        if any(_is_nothing_or_list(item) for item in _below(element.value)):
            raise Abstain("ambiguous_value", "The value may be empty or already a list")
        if isinstance(element.value, cst.GeneratorExp | cst.Yield | cst.NamedExpr):
            raise Abstain("unsupported_syntax", "The value cannot be put in a list without other changes")
        start, end = source.span(element.value)
        edits += [Replacement(start, start, "["), Replacement(end, end, "]")]
    return edits


def _is_nothing_or_list(node: cst.CSTNode) -> bool:
    if isinstance(node, cst.Name):
        return node.value in _MISSING
    if isinstance(node, cst.Call):
        return dotted(node.func) in ("list", "tuple", "set", "sorted")
    return isinstance(node, cst.BaseList | cst.Tuple | cst.BaseSet)


def _like(node: cst.BaseExpression, text: str) -> str:
    """A string literal with the quotes of `node`. Prefixes and escapes make that unsafe."""
    quote = '"'
    if isinstance(node, cst.SimpleString):
        quote = node.quote
    return quoted(text, quote[0])


def quoted(text: str, quote: str) -> str:
    escaped = text.replace("\\", "\\\\").replace(quote, f"\\{quote}")
    return f"{quote}{escaped}{quote}"


# --- move_response_field ---


def _move_response_field(source: PySource, site: CallSite, transform: MoveResponseField) -> list[Replacement]:
    node = source.find(site.start_byte, site.end_byte, cst.Subscript, cst.Call, cst.Comparison, cst.Attribute)
    if isinstance(node, cst.Comparison):
        raise Abstain("conditions_not_met", "The code tests whether the field is present")
    if isinstance(node, cst.Attribute):
        raise Abstain("unsupported_syntax", "The response is used through attributes")
    if not isinstance(node, cst.Subscript | cst.Call):
        raise Abstain("conditions_not_met", "The code at the site is not what the scan saw")
    steps: list[cst.Subscript | cst.Call] = []
    current: cst.BaseExpression = node
    for wanted in reversed(transform.from_path):
        if isinstance(current, cst.Subscript):
            key, inner = _subscript_key(current), current.value
            if key is None:
                raise Abstain("dynamic_code", "The key is computed")
        elif isinstance(current, cst.Call) and isinstance(current.func, cst.Attribute) and current.args:
            if current.func.attr.value not in _READERS:
                raise Abstain("conditions_not_met", "The field is written or removed here")
            key, inner = string_value(current.args[0].value), current.func.value
        else:
            raise Abstain("unsupported_syntax", "The path is not written in one expression")
        if key != wanted:
            raise Abstain("conditions_not_met", "The code at the site is not what the scan saw")
        steps.insert(0, current)
        current = inner
    if is_written(source, node):
        raise Abstain("conditions_not_met", "The field is written or deleted here")
    uses_get = any(isinstance(step, cst.Call) for step in steps)
    if uses_get and (len(transform.to_path) > 1 or len(steps) > 1):
        raise Abstain("ambiguous_value", "A missing parent field would change the result of .get()")
    _check_root(source, current, transform)
    _check_names(source, node, transform.from_path[0])
    if uses_get:
        step = steps[0]
        assert isinstance(step, cst.Call)
        return [_replace(source, step.args[0].value, _like(step.args[0].value, transform.to_path[0]))]
    first, last = steps[0], steps[-1]
    assert isinstance(first, cst.Subscript) and isinstance(last, cst.Subscript)
    if any(isinstance(item, cst.Comment) for step in steps for item in _around_key(step)):
        raise Abstain("comment_would_be_lost", "There is a comment inside the access")
    start = source.span(_index_value(first))[0]
    end = source.span(_index_value(last))[1]
    text = "][".join(_like(_index_value(first), key) for key in transform.to_path)
    return [Replacement(start, end, text)]


def _around_key(step: cst.CSTNode) -> Iterator[cst.CSTNode]:
    assert isinstance(step, cst.Subscript)
    for part in (step.lbracket, step.rbracket, *step.slice):
        yield from _below(part)


def _index_value(node: cst.Subscript) -> cst.BaseExpression:
    element = node.slice[0].slice
    assert isinstance(element, cst.Index)
    return element.value


def _subscript_key(node: cst.Subscript) -> str | None:
    if len(node.slice) != 1 or not isinstance(node.slice[0].slice, cst.Index):
        return None
    return string_value(node.slice[0].slice.value)


def _check_root(source: PySource, root: cst.BaseExpression, transform: MoveResponseField) -> None:
    """After a write or a test of the field, reading its new place would mean something else."""
    functions = [item for item in source.ancestors(root) if isinstance(item, cst.FunctionDef)]
    bindings = source.scope(root)[root.value] if isinstance(root, cst.Name) else ()
    is_local = bool(functions and bindings) and all(
        item.scope is not source.global_scope for item in bindings
    )
    # `requests.get(...).json()` makes a new object here, so no other function can hold it.
    is_fresh = (
        bool(functions)
        and isinstance(root, cst.Call)
        and isinstance(root.func, cst.Attribute)
        and root.func.attr.value == "json"
        and isinstance(root.func.value, cst.Call)
    )
    nodes = list(_below(functions[-1] if is_local or is_fresh else source.module))
    names = {source.text(root)}
    for node in nodes:
        if isinstance(node, cst.Assign):
            texts = {source.text(node.value), *(source.text(item.target) for item in node.targets)}
            if texts & names:
                names |= texts
    old, new = transform.from_path[0], transform.to_path[0]
    for node in nodes:
        if _changes_or_tests(source, node, names, old, new, len(transform.to_path) > 1):
            detail = "The same object is changed or tested for this field in another place"
            raise Abstain("conditions_not_met", detail)


def _check_names(source: PySource, node: cst.CSTNode, old: str) -> None:
    """The old name as a plain string near the read, as in `{"old"} <= p.keys()`, may be a test for it."""
    functions = [item for item in source.ancestors(node) if isinstance(item, cst.FunctionDef)]
    for text in _below(functions[-1] if functions else source.module):
        if isinstance(text, cst.SimpleString) and string_value(text) == old and not _is_key(source, text):
            raise Abstain("conditions_not_met", "The old field name is also used as a string here")


def _is_key(source: PySource, text: cst.SimpleString) -> bool:
    """The string reads or writes a key: `x["old"]`, `x.get("old")` or `{"old": 1}`."""
    parent = source.parent(text)
    if isinstance(parent, cst.DictElement):
        return parent.key is text
    call = source.parent(parent) if isinstance(parent, cst.Arg) else None
    if isinstance(call, cst.Call) and isinstance(call.func, cst.Attribute):
        return call.func.attr.value in (*_READERS, "pop", "setdefault") and call.args[0] is parent
    return isinstance(parent, cst.Index)


def _changes_or_tests(
    source: PySource, node: cst.CSTNode, names: set[str], old: str, new: str, is_deeper: bool
) -> bool:
    if isinstance(node, cst.Subscript):
        written = _subscript_key(node) in (old, new, None) and is_written(source, node)
        return written and source.text(node.value) in names
    if isinstance(node, cst.AugAssign):
        return source.text(node.target) in names
    if isinstance(node, cst.Comparison):
        return string_value(node.left) == old and any(
            isinstance(item.operator, cst.In | cst.NotIn) and source.text(item.comparator) in names
            for item in node.comparisons
        )
    if isinstance(node, cst.Call) and isinstance(node.func, cst.Attribute):
        if source.text(node.func.value) not in names:
            return False
        method = node.func.attr.value
        if method in ("update", "clear", "popitem"):
            return True
        key = string_value(node.args[0].value) if node.args else None
        # `.get` keeps the old key when the new path is longer, so a guard built on it would stop working.
        return key in (old, new, None) and (
            method in ("pop", "setdefault") or (method == "get" and is_deeper)
        )
    return False


# --- set_version_pin ---


def _set_version_pin(
    source: PySource, site: CallSite, transform: SetVersionPin, others: OtherFiles
) -> list[Replacement]:
    node = source.find(site.start_byte, site.end_byte, cst.BaseExpression)  # type: ignore[type-abstract]
    text = string_value(node)
    if not isinstance(node, cst.SimpleString) or text is None:
        raise Abstain("ambiguous_value", "The version is not one string literal")
    if text not in transform.from_values:
        raise Abstain("conditions_not_met", "The version is not one of the expected ones")
    if node.prefix or len(node.quote) != 1:
        raise Abstain("unsupported_syntax", "The literal has a prefix or triple quotes")
    parent = source.parent(node)
    if isinstance(parent, cst.Assign) and len(parent.targets) == 1:
        target = parent.targets[0].target
        if isinstance(target, cst.Name):
            _check_constant(source, target, transform, others)
    elif not isinstance(parent, cst.DictElement | cst.Arg | cst.AnnAssign | cst.Assign):
        raise Abstain("ambiguous_value", "The version is part of a larger expression")
    elif isinstance(parent, cst.AnnAssign) and isinstance(parent.target, cst.Name):
        _check_constant(source, parent.target, transform, others)
    return [_replace(source, node, quoted(transform.to_value, node.quote))]


def _check_constant(source: PySource, target: cst.Name, transform: SetVersionPin, others: OtherFiles) -> None:
    shared = Abstain("ambiguous_value", "The constant with the version is also used for something else")
    bindings = list(source.scope(target)[target.value])
    if (
        len(bindings) != 1
        or not isinstance(bindings[0], Assignment)
        or source.is_captured(target, target.value)
    ):
        raise shared
    uses = [access.node for access in bindings[0].references]
    if not uses or not all(_is_pin_use(source, use, transform) for use in uses):
        raise shared
    if _in_dunder_all(source, target.value):
        raise shared
    if any(_uses_from(source.path, path, data, target.value) for path, data in others(target.value)):
        raise shared


def _is_pin_use(source: PySource, node: cst.CSTNode, transform: SetVersionPin) -> bool:
    parent = source.parent(node)
    if isinstance(parent, cst.DictElement):
        return parent.value is node and (string_value(parent.key) or "").lower() == transform.name.lower()
    if isinstance(parent, cst.Arg):
        return parent.keyword is not None and parent.keyword.value == transform.name
    if isinstance(parent, cst.Assign) and len(parent.targets) == 1:
        target = parent.targets[0].target
        if isinstance(target, cst.Attribute):
            return target.attr.value == transform.name
        if isinstance(target, cst.Subscript):
            return (_subscript_key(target) or "").lower() == transform.name.lower()
    return False
