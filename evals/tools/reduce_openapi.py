"""Cut a large OpenAPI JSON file down to a few operations and the components they need.

python evals/tools/reduce_openapi.py full.json small.json "GET /rate_limit" "POST /user/repos"

Used once to make `fixtures/specs/github/`. Examples and long descriptions are dropped; nothing is reworded.
"""

import json
import sys
from pathlib import Path
from typing import Any

MAX_DESCRIPTION = 160
_DROPPED = frozenset({"example", "examples", "externalDocs", "x-github", "headers"})


def _strip(node: Any, names: bool = False) -> Any:
    if isinstance(node, list):
        return [_strip(item) for item in node]
    if not isinstance(node, dict):
        return node
    result = {}
    for key, value in node.items():
        if not names and (key in _DROPPED or (key == "description" and len(str(value)) > MAX_DESCRIPTION)):
            continue
        result[key] = _strip(value, not names and key in ("properties", "schemas"))
    if not names and "content" in result and "description" not in result:
        result["description"] = "Shortened."  # a response must have one
    return result


def _references(node: Any) -> set[str]:
    if isinstance(node, list):
        return set().union(*map(_references, node))
    if not isinstance(node, dict):
        return set()
    own = {node["$ref"]} if isinstance(node.get("$ref"), str) else set()
    return own.union(*map(_references, node.values()))


def reduce(document: dict[str, Any], operations: list[str]) -> dict[str, Any]:
    paths: dict[str, Any] = {}
    for operation in operations:
        method, path = operation.split(" ")
        kept = _strip(document["paths"][path][method.lower()])
        kept["responses"] = {code: body for code, body in kept["responses"].items() if code.startswith("2")}
        paths.setdefault(path, {})[method.lower()] = kept
    components: dict[str, Any] = {}
    pending = _references(paths)
    while pending:
        _, _, section, name = pending.pop().split("/")
        if name in components.setdefault(section, {}):
            continue
        components[section][name] = _strip(document["components"][section][name])
        pending |= _references(components[section][name])
    return {
        "openapi": document["openapi"],
        "info": _strip(document["info"]),
        "servers": document["servers"],
        "paths": paths,
        "components": {section: dict(sorted(items.items())) for section, items in sorted(components.items())},
    }


def main() -> None:
    source, target, *operations = sys.argv[1:]
    document = json.loads(Path(source).read_bytes())
    text = json.dumps(reduce(document, operations), indent=1, ensure_ascii=False)
    Path(target).write_text(text + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
