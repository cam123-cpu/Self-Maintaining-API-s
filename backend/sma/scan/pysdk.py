"""Look up names and signatures in a wheel by reading its source. Nothing is imported or run."""

import ast
import io
import zipfile
from dataclasses import dataclass

_MAX_FILE = 8 * 1024 * 1024
_MAX_STEPS = 60
_HARMLESS_DECORATORS = {
    "overload",
    "classmethod",
    "staticmethod",
    "abstractmethod",
    "deprecated",
    "required_args",
    "override",
}

_Function = ast.FunctionDef | ast.AsyncFunctionDef


@dataclass(frozen=True)
class Definition:
    module: str
    node: ast.AST
    owner: ast.ClassDef | None = None


class WheelIndex:
    def __init__(self, data: bytes) -> None:
        self._archive = zipfile.ZipFile(io.BytesIO(data))
        self._names = set(self._archive.namelist())
        self._modules: dict[str, ast.Module | None] = {}
        self._steps = 0

    def find(self, module: str, name: str) -> list[Definition] | None:
        """All definitions of a dotted name. Empty: it does not exist. None: we cannot tell."""
        self._steps = 0
        return self._find(module, name.split("."))

    def find_path(self, path: str) -> list[Definition] | None:
        """Like `find` for a dotted path such as "stripe.TransferReversal": the longest module wins."""
        self._steps = 0
        parts = path.split(".")
        for size in range(len(parts) - 1, 0, -1):
            module = ".".join(parts[:size])
            if self._file(module) is not None:
                return self._find(module, parts[size:])
        return None

    def _file(self, module: str) -> str | None:
        base = module.replace(".", "/")
        return next((name for name in (f"{base}.py", f"{base}/__init__.py") if name in self._names), None)

    def _tree(self, module: str) -> ast.Module | None:
        if module not in self._modules:
            name = self._file(module)
            tree = None
            if name is not None and self._archive.getinfo(name).file_size <= _MAX_FILE:
                try:
                    tree = ast.parse(self._archive.read(name))
                except (SyntaxError, ValueError, RecursionError, zipfile.BadZipFile):
                    tree = None
            self._modules[module] = tree
        return self._modules[module]

    def _find(self, module: str, parts: list[str]) -> list[Definition] | None:
        self._steps += 1
        tree = self._tree(module)
        if tree is None or self._steps > _MAX_STEPS:
            return None
        found = self._in_body(module, tree.body, parts[0], None)
        if found is None:
            return None
        for name in parts[1:]:
            owner = next((item for item in found if isinstance(item.node, ast.ClassDef)), None)
            if owner is None:
                return None if found else []
            found = self._member(owner, name)
            if found is None:
                return None
        return found

    def _member(self, owner: Definition, name: str) -> list[Definition] | None:
        self._steps += 1
        node = owner.node
        assert isinstance(node, ast.ClassDef)
        found = self._in_body(owner.module, node.body, name, node)
        if found or found is None or self._steps > _MAX_STEPS:
            return found or None
        unknown = False
        for base in node.bases:
            path = _dotted(base.value if isinstance(base, ast.Subscript) else base)
            bases = self._find(owner.module, path.split(".")) if path else None
            parent = next((item for item in bases or [] if isinstance(item.node, ast.ClassDef)), None)
            if parent is None:
                unknown = unknown or path not in ("object", "Generic", "Protocol")
                continue
            inherited = self._member(parent, name)
            if inherited:
                return inherited
            unknown = unknown or inherited is None
        return None if unknown else []

    def _in_body(
        self, module: str, body: list[ast.stmt], name: str, owner: ast.ClassDef | None
    ) -> list[Definition] | None:
        found: list[Definition] = []
        unclear = False
        for node in _flat(body):
            if isinstance(node, _Function | ast.ClassDef) and node.name == name:
                found.append(Definition(module, node, owner))
            elif isinstance(node, _Function) and node.name == "__getattr__":
                unclear = True
            elif isinstance(node, ast.Assign | ast.AnnAssign):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                if any(isinstance(item, ast.Name) and item.id == name for item in targets):
                    found.append(Definition(module, node, owner))
            elif isinstance(node, ast.ImportFrom):
                source = _absolute(module, node, self._file(module) or "")
                for alias in node.names:
                    if alias.name == "*":
                        inner = self._find(source, [name])
                        unclear = unclear or inner is None
                        found += inner or []
                    elif (alias.asname or alias.name) == name:
                        inner = self._find(source, [alias.name])
                        if inner is None and self._file(f"{source}.{alias.name}") is None:
                            return None
                        found += inner or []
        if found:
            return found
        return None if unclear else []


def bind(definition: Definition, positional: int, keywords: list[str]) -> bool | None:
    """Do these arguments fit the signature? None when it cannot be decided."""
    node = definition.node
    if not isinstance(node, _Function):
        return None
    names = {
        (_dotted(item.func if isinstance(item, ast.Call) else item) or "?") for item in node.decorator_list
    }
    short = {name.rsplit(".", 1)[-1] for name in names}
    if short - _HARMLESS_DECORATORS:
        return None
    accepted = [arg.arg for arg in (*node.args.posonlyargs, *node.args.args)]
    required = len(accepted) - len(node.args.defaults)
    if definition.owner is not None and "staticmethod" not in short:
        accepted, required = accepted[1:], required - 1
    if positional > len(accepted) and node.args.vararg is None:
        return False
    given = set(accepted[:positional])
    keyword_only = [arg.arg for arg in node.args.kwonlyargs]
    needed = [
        arg for arg, default in zip(keyword_only, node.args.kw_defaults, strict=True) if default is None
    ]
    names_only = {arg.arg for arg in node.args.posonlyargs}
    absorbed = False
    for keyword in keywords:
        if keyword in given:
            return False
        if keyword in keyword_only or (keyword in accepted and keyword not in names_only):
            given.add(keyword)
        elif node.args.kwarg is None:
            return False
        else:
            absorbed = True
    if any(name not in given for name in (*accepted[:required], *needed)):
        return False
    return None if absorbed else True


def _flat(body: list[ast.stmt]) -> list[ast.stmt]:
    """Statements of a body, including those inside `if`, `try` and `with`."""
    found: list[ast.stmt] = []
    for node in body:
        found.append(node)
        if isinstance(node, ast.If):
            found += _flat([*node.body, *node.orelse])
        elif isinstance(node, ast.Try):
            found += _flat(
                [*node.body, *(line for item in node.handlers for line in item.body), *node.orelse]
            )
        elif isinstance(node, ast.With):
            found += _flat(node.body)
    return found


def _dotted(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return f"{base}.{node.attr}" if base else None
    return None


def _absolute(module: str, node: ast.ImportFrom, file: str) -> str:
    if not node.level:
        return node.module or ""
    parts = module.split(".")
    if not file.endswith("__init__.py"):
        parts = parts[:-1]
    base = parts[: len(parts) - node.level + 1]
    return ".".join([*base, *([node.module] if node.module else [])])
