"""Compare the public API of two Python wheels from source, with griffe. Runs in the child process.

griffe reports removed objects and changed parameters. Our own pass adds what it leaves out: attribute types,
parameter annotations, and removed parameters that `*args` or `**kwargs` would hide.
"""

import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import griffe

from sma.detect.archives import unpack_wheel
from sma.detect.findings import Finding, Findings
from sma.detect.renames import Named, pair_renames
from sma.errors import InvalidSpec

Node = griffe.Object | griffe.Alias
_KINDS = griffe.BreakageKind
_CONDITIONAL = {_KINDS.PARAMETER_CHANGED_DEFAULT: "behavioral"}


def diff_wheels(
    old: bytes, new: bytes, import_name: str, work_dir: Path, probes: list[list[str]]
) -> tuple[Findings, list[list[bool]]]:
    logging.getLogger("griffe").setLevel(logging.CRITICAL)
    before = _load(old, import_name, work_dir / "old")
    after = _load(new, import_name, work_dir / "new")
    found = _SdkDiff(before, after).run()
    return found, [
        [any(_find(root, module, name) for module in modules) for root in (before, after)]
        for name, *modules in probes
    ]


def _load(data: bytes, import_name: str, folder: Path) -> griffe.Module:
    unpack_wheel(data, folder)
    try:
        module = griffe.load(
            import_name, search_paths=[folder], allow_inspection=False, try_relative_path=False
        )
    except (griffe.GriffeError, ImportError, SyntaxError, ValueError) as error:
        raise InvalidSpec(f"the wheel has no readable package {import_name!r}") from error
    if not isinstance(module, griffe.Module):
        raise InvalidSpec(f"{import_name!r} is not a package")
    return module


def _find(root: griffe.Module, module: str, name: str) -> Node | None:
    path = f"{module}.{name}".split(".")
    if path[0] != root.name:
        return None
    try:
        found = root[path[1:]]
        return found.final_target if isinstance(found, griffe.Alias) else found
    except (KeyError, griffe.GriffeError):
        return None


class _SdkDiff:
    def __init__(self, old: griffe.Module, new: griffe.Module) -> None:
        self._old, self._new = old, new
        self._found = Findings()
        self._exports = _root_exports(old)
        self._other_returns: set[str] = set()

    def run(self) -> Findings:
        for old, new in self._roots():
            for breakage in griffe.find_breaking_changes(old, new):
                self._breakage(breakage)
            if old.is_class:
                self._member(old, new)
        for old in _public_members(self._old, set()):
            self._compare_with_new(old)
        for exported in self._exports.values():
            self._compare_with_new(exported)
            for member in _public_members(exported, set()):
                self._compare_with_new(member)
        if self._other_returns:
            count = len(self._other_returns)
            self._found.note(f"{count} function(s) have a different return annotation; check them by hand")
        return self._found

    def _roots(self) -> Iterator[tuple[Node, Node]]:
        """The package, and classes it re-exports from private modules, which griffe skips as not public."""
        yield self._old, self._new
        for name, old in self._exports.items():
            new = _target(self._new, name)
            if new is None:
                self._gone(old)
            elif old.is_class and new.is_class:
                yield old, new

    def _compare_with_new(self, old: Node) -> None:
        new = _find(self._new, old.module.path, _local_name(old))
        if new is not None:
            self._member(old, new)

    def _breakage(self, breakage: griffe.Breakage) -> None:
        obj = breakage.obj
        if breakage.kind is _KINDS.ATTRIBUTE_CHANGED_VALUE:
            self._found.ignore("changed constant values")
        elif breakage.kind in (_KINDS.OBJECT_REMOVED, _KINDS.OBJECT_CHANGED_KIND):
            self._removed(breakage)
        elif breakage.kind is _KINDS.CLASS_REMOVED_BASE:
            self._add(obj, "sdk.type_changed", "conditional", f"base classes {breakage.old_value}",
                      f"base classes {breakage.new_value}")  # fmt: skip
        elif breakage.kind is _KINDS.RETURN_CHANGED_TYPE:
            self._add(obj, "sdk.type_changed", "conditional", f"returns {breakage.old_value}",
                      f"returns {breakage.new_value}")  # fmt: skip
        else:
            new = _find(self._new, obj.module.path, _local_name(obj))
            effect = _CONDITIONAL.get(breakage.kind, "breaking")
            self._add(obj, "sdk.signature_changed", effect, _signature(obj),
                      _signature(new) if new is not None else None)  # fmt: skip

    def _removed(self, breakage: griffe.Breakage) -> None:
        gone = breakage.old_value if breakage.kind is _KINDS.OBJECT_REMOVED else breakage.obj
        self._gone(gone if isinstance(gone, griffe.Object | griffe.Alias) else breakage.obj)

    def _gone(self, gone: Node) -> None:
        new_name = self._renamed(gone)
        self._add(gone, "sdk.symbol_removed_or_renamed", "breaking", _signature(gone), new_name, new_name)

    def _renamed(self, gone: Node) -> str | None:
        old_parent = gone.parent
        new_parent = old_parent and self._counterpart(old_parent)
        if old_parent is None or new_parent is None:
            return None
        removed = {
            name: _named(item) for name, item in old_parent.members.items()
            if name not in new_parent.members and item.is_public
        }  # fmt: skip
        added = {
            name: _named(item) for name, item in new_parent.members.items()
            if name not in old_parent.members and item.is_public
        }  # fmt: skip
        return pair_renames(removed, added).get(gone.name)

    def _counterpart(self, node: Node) -> Node | None:
        if node.path == self._new.path:
            return self._new
        return _find(self._new, node.module.path, _local_name(node)) if _local_name(node) else _find_module(
            self._new, node.path
        )  # fmt: skip

    def _member(self, old: Node, new: Node) -> None:
        if old.is_attribute and new.is_attribute:
            texts = [_text(_fields(item).annotation) for item in (old, new)]
            if None not in texts and texts[0] != texts[1]:
                self._add(old, "sdk.type_changed", "conditional", *(f"{old.name}: {text}" for text in texts))
            return
        if not (old.is_function and new.is_function):
            return
        returns = [_text(_fields(item).returns) for item in (old, new)]
        if None not in returns and returns[0] != returns[1]:
            self._other_returns.add(old.path)
        if (effect := _parameter_effect(old, new)) is not None:
            self._add(old, "sdk.signature_changed", effect, _signature(old), _signature(new))

    def _add(
        self, obj: Node, kind: str, effect: str, before: str, after: str | None, renamed_to: str | None = None
    ) -> None:
        name = _local_name(obj)
        if not name or any(not part.isidentifier() for part in name.split(".")):
            return
        module = obj.module.path
        symbol = {"module": module, "name": name, "kind": _kind(obj), "access": self._access(obj, name)}
        self._found.add(
            Finding(kind, effect, symbol=symbol, before=before, after=after, old_at=obj.path,
                    new_at=obj.path, renamed_to=renamed_to)
        )  # fmt: skip

    def _access(self, obj: Node, name: str) -> list[str]:
        """How code reaches the symbol through imports. Routes through client objects come from packs."""
        first, _, rest = name.partition(".")
        # A member of a class is reached on the class and on an instance.
        tails = (
            [f"{first}().{rest}", f"{first}.{rest}"]
            if rest and obj.parent and obj.parent.is_class
            else [name]
        )
        top = _target(self._old, first)
        is_exported = top is not None and top.path == f"{obj.module.path}.{first}"
        modules = list(dict.fromkeys([*([self._old.path] if is_exported else []), obj.module.path]))
        return [f"{module}:{tail}" for module in modules for tail in tails]


def _find_module(root: griffe.Module, path: str) -> Node | None:
    try:
        found: Node = root[path.split(".")[1:]]
        return found
    except (KeyError, griffe.GriffeError):
        return None


def _root_exports(root: griffe.Module) -> dict[str, Node]:
    """What `import package` offers directly from its own private modules, by name."""
    result = {}
    for name in root.members:
        found = None if name.startswith("_") else _target(root, name)
        if found is not None and "._" in found.module.path:
            result[name] = found
    return result


def _target(root: griffe.Module, name: str) -> Node | None:
    """The class or function behind a name of the package itself, if this package defines it."""
    member = root.members.get(name)
    try:
        found = member.final_target if isinstance(member, griffe.Alias) else member
    except griffe.GriffeError:
        return None
    if found is None or found.is_module or not found.path.startswith(f"{root.name}."):
        return None
    return found


def _public_members(node: Node, seen: set[str]) -> Iterator[Node]:
    if node.path in seen:
        return
    seen.add(node.path)
    for member in node.members.values():
        if isinstance(member, griffe.Alias) or not member.is_public:
            continue
        yield member
        if member.is_class or member.is_module:
            yield from _public_members(member, seen)


def _fields(node: Node) -> Any:
    """griffe declares `annotation`, `returns` and `parameters` only on some of its node types."""
    return node


def _text(expression: Any) -> str | None:
    return None if expression is None else str(expression)


def _local_name(node: Node) -> str:
    return "" if node.is_module else node.path.removeprefix(f"{node.module.path}.")


def _kind(node: Node) -> str:
    if node.is_class:
        return "class"
    if node.is_function:
        return "method" if node.parent is not None and node.parent.is_class else "function"
    return "namespace" if node.is_module else "attribute"


def _named(node: Node) -> Named:
    return Named(type_text=_signature(node).partition("(")[2] or _kind(node))


def _signature(node: Node) -> str:
    try:
        if node.is_function:
            return f"{node.name}({', '.join(_parameter_texts(node))})"
        if node.is_attribute and (annotation := _text(_fields(node).annotation)) is not None:
            return f"{node.name}: {annotation}"
    except griffe.GriffeError:
        pass  # an alias to another package: only its name is known
    return node.name


def _parameter_texts(node: Node) -> list[str]:
    """As written in Python, with the `/` and `*` that decide how arguments may be passed."""
    texts: list[str] = []
    has_star = False
    items = [item for item in _fields(node).parameters if item.name not in ("self", "cls")]
    for index, item in enumerate(items):
        kind = item.kind.value if item.kind else ""
        if kind == "keyword-only" and not has_star:
            texts.append("*")
        has_star = has_star or kind in ("keyword-only", "variadic positional")
        texts.append(_parameter_text(item))
        after = items[index + 1].kind if index + 1 < len(items) else None
        if kind == "positional-only" and (after is None or after.value != kind):
            texts.append("/")
    return texts


def _parameter_text(item: Any) -> str:
    stars = {"variadic positional": "*", "variadic keyword": "**"}.get(
        item.kind.value if item.kind else "", ""
    )
    text = f"{stars}{item.name}"
    if item.annotation is not None:
        text += f": {item.annotation}"
    return text if item.default is None or stars else f"{text} = {item.default}"


def _parameter_effect(old: Node, new: Node) -> str | None:
    """`breaking` when a call that worked may fail; `conditional` when only a type or hidden name changed."""
    after = {item.name: item for item in _fields(new).parameters}
    before = {item.name: item for item in _fields(old).parameters}
    effects = set()
    for name, item in before.items():
        other = after.get(name)
        if other is None:
            effects.add("conditional")  # griffe already reports it as breaking when `**kwargs` cannot take it
        elif item.kind != other.kind or (other.required and not item.required):
            effects.add("breaking")
        elif None not in (item.annotation, other.annotation) and str(item.annotation) != str(
            other.annotation
        ):
            effects.add("conditional")
    if any(
        name not in before and item.required and "variadic" not in item.kind.value
        for name, item in after.items()
    ):
        effects.add("breaking")
    return "breaking" if "breaking" in effects else "conditional" if effects else None
