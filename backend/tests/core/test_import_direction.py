"""Module boundaries from docs/ARCHITECTURE.md section 12."""

import ast
import importlib
import inspect
from pathlib import Path

import pytest

from sma import interfaces

PACKAGE = Path(__file__).resolve().parents[2] / "sma"
FREE = {"", "contracts", "errors", "interfaces"}  # "" is `sma` itself, for __version__
MODULES = {"detect", "safety", "scan", "fix", "llm", "verify", "publish"}
ALLOWED = {
    "": set(),
    "contracts": set(),
    "errors": set(),
    "interfaces": {"contracts", "errors"},
    "config": FREE,
    "db": FREE | {"config"},
    "packs": FREE,
    "detect": FREE | {"packs"},
    "safety": FREE,
    "scan": FREE,
    "fix": FREE,
    "llm": FREE | {"safety", "config"},
    "verify": FREE | {"scan", "safety"},
    "publish": FREE | {"safety", "config"},
    "pipeline": FREE | MODULES | {"config", "db", "packs"},
    "api": FREE | {"pipeline", "db", "config"},
    "__main__": FREE | {"api", "pipeline", "db", "config"},
}
# Only this module may hold the credential that the library is for.
RESTRICTED = {"anthropic": {"llm"}, "jwt": {"publish"}}


def imported_names(source: str, package: list[str]) -> set[str]:
    """Absolute dotted names, including `from x import y` as `x.y`."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = package[: len(package) - node.level + 1] if node.level else []
            prefix = ".".join([*base, *([node.module] if node.module else [])])
            names.update(f"{prefix}.{alias.name}" for alias in node.names)
    return names


def violations(owner: str, source: str, package: list[str]) -> list[str]:
    known = {path.stem for path in PACKAGE.iterdir()} | set(ALLOWED)
    found = []
    for name in sorted(imported_names(source, package)):
        parts = name.split(".")
        if parts[0] == "sma":
            target = parts[1] if len(parts) > 1 and parts[1] in known else ""
            if target != owner and target not in ALLOWED[owner]:
                found.append(f"{owner} may not import {name}")
        elif owner not in RESTRICTED.get(parts[0], {owner}):
            found.append(f"{owner} may not import {name}")
    return found


def test_import_direction() -> None:
    found = []
    for path in PACKAGE.rglob("*.py"):
        relative = path.relative_to(PACKAGE)
        owner = relative.parts[0].removesuffix(".py").replace("__init__", "")
        assert owner in ALLOWED, f"unknown module {owner!r}: add it to ALLOWED after asking the lead"
        package = ["sma", *relative.parts[:-1]]
        found += violations(owner, path.read_text(encoding="utf-8"), package)
    assert found == []


@pytest.mark.parametrize(
    ("owner", "source"),
    [
        ("scan", "from sma.fix import plan"),
        ("scan", "from sma import publish"),
        ("scan", "from ..llm import client"),
        ("fix", "import sma.safety.paths"),
        ("publish", "import anthropic"),
        ("llm", "import jwt"),
        ("safety", "def f():\n    from sma.verify import verify"),
    ],
)
def test_checker_finds_violations(owner: str, source: str) -> None:
    assert violations(owner, source, ["sma", owner])


def test_checker_accepts_allowed_imports() -> None:
    source = "from sma.contracts import Edit\nfrom sma.scan import scan\nfrom . import checks\nimport json"
    assert violations("verify", source, ["sma", "verify"]) == []


FUNCTIONS = [
    (protocol, name)
    for protocol in ("Detect", "Safety", "Scan", "Fix", "Llm", "Verify", "Publish")
    for name, value in vars(getattr(interfaces, f"{protocol}Module")).items()
    if inspect.isfunction(value) and not name.startswith("_")
]


@pytest.mark.parametrize(("protocol", "name"), FUNCTIONS)
def test_signature_matches_interface(protocol: str, name: str) -> None:
    try:
        module = importlib.import_module(f"sma.{protocol.lower()}")
    except ModuleNotFoundError as error:
        if error.name != f"sma.{protocol.lower()}":
            raise
        pytest.skip("not written yet")
    if not inspect.isfunction(getattr(module, name, None)):
        pytest.skip("not written yet")
    expected = list(
        inspect.signature(getattr(getattr(interfaces, f"{protocol}Module"), name)).parameters.values()
    )[1:]
    actual = list(inspect.signature(getattr(module, name)).parameters.values())
    assert [(p.name, p.default) for p in actual] == [(p.name, p.default) for p in expected]
