"""Read an OpenAPI file into a small, comparable tree. Runs in the child process, so no pydantic here.

The tree has no documentation keys, so two subtrees that mean the same are equal with `==`. Descriptions are
kept apart, because rename pairing uses them.
"""

import json
import re
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import unquote

import yaml

from sma.errors import InputLimitExceeded, InvalidSpec, ReferenceRefused

MAX_JSON_BYTES = 40_000_000
MAX_YAML_BYTES = 8_000_000  # YAML needs about ten times the time and memory of JSON
MAX_DEPTH = 100
MAX_NODES = 6_000_000
MAX_ALIASES = 200

_DOC_KEYS = frozenset({"description", "summary", "title", "example", "examples", "externalDocs", "tags"})
_DATA_KEYS = frozenset({"default", "const"})
# Objects whose keys are names chosen by the provider, not OpenAPI keywords.
_NAME_MAPS = frozenset(
    {
        "$defs",
        "callbacks",
        "content",
        "definitions",
        "dependentSchemas",
        "encoding",
        "headers",
        "links",
        "mapping",
        "parameters",
        "pathItems",
        "paths",
        "patternProperties",
        "properties",
        "requestBodies",
        "responses",
        "schemas",
        "scopes",
        "securitySchemes",
        "variables",
        "webhooks",
    }
)


@dataclass
class Document:
    root: dict[str, Any]
    is_30: bool
    title: Any = None  # `info.title` as it is in the file
    doubt: str | None = None  # why another reader may find another title, version or server
    clashes: set[str] = field(default_factory=set)  # one key here, two in the file: 200 and '200'
    titles: dict[int, str] = field(default_factory=dict)  # by id() of a node in `root`
    descriptions: dict[int, str] = field(default_factory=dict)
    references: set[str] = field(default_factory=set)


def load_document(data: bytes) -> Document:
    raw = _parse(data)
    if not isinstance(raw, dict):
        raise InvalidSpec("the file is not an OpenAPI object")
    version = raw.get("openapi")
    if not isinstance(version, str) or not re.fullmatch(r"3\.[01](\.\d+)?", version):
        raise InvalidSpec("only OpenAPI 3.0 and 3.1 are supported")
    if not isinstance(raw.get("paths", {}), dict):
        raise InvalidSpec("`paths` is not an object")
    info = raw.get("info")
    title = info.get("title") if isinstance(info, dict) else None
    document = Document(root={}, is_30=version.startswith("3.0"), title=title, doubt=_identity_doubt(raw))
    document.root = _Cleaner(document).clean(raw, names=False, depth=0)
    return document


_MERGE = "<<"


class _Repeating(dict[Any, Any]):
    """An object of the file that names a key twice, or merges others. It keeps the last value of a key."""

    repeated: frozenset[str]


def _with_repeats(result: dict[Any, Any], names: Sequence[str]) -> dict[Any, Any]:
    if len(set(names)) == len(names) and _MERGE not in names:
        return result
    repeating = _Repeating(result)
    counts = Counter(names)
    repeating.repeated = frozenset(name for name in counts if counts[name] > 1 or name == _MERGE)
    return repeating


def _identity_doubt(raw: dict[Any, Any]) -> str | None:
    """Which value wins depends on the reader, so a file must not say twice what it is.

    A YAML merge (`<<`) can hide a second value, and not every reader knows it, so it is refused here too.
    """
    servers = raw.get("servers")
    places = [(raw, {"openapi", "info", "servers"}), (raw.get("info"), {"title", "version"})]
    places += [(server, {"url"}) for server in (servers if isinstance(servers, list) else [])]
    for node, names in places:
        found = node.repeated if isinstance(node, _Repeating) else frozenset()
        if _MERGE in found:
            return "it merges other values (`<<`) into its title, version or servers"
        if found & names:
            return f"it states `{min(found & names)}` more than once"
    return None


def _parse(data: bytes) -> Any:
    text_start = data.removeprefix(b"\xef\xbb\xbf").lstrip()[:1]
    is_json = text_start == b"{"
    limit = MAX_JSON_BYTES if is_json else MAX_YAML_BYTES
    if len(data) > limit:
        raise InputLimitExceeded(f"the file is larger than {limit} bytes")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise InvalidSpec("the file is not UTF-8") from error
    try:
        return (
            json.loads(text, parse_constant=_no_constant, object_pairs_hook=_json_object)
            if is_json
            else _parse_yaml(text)
        )
    except RecursionError as error:
        raise InputLimitExceeded("the file is nested too deeply") from error
    except (ValueError, yaml.YAMLError) as error:
        raise InvalidSpec(f"the file is not valid {'JSON' if is_json else 'YAML'}") from error


def _json_object(pairs: list[tuple[str, Any]]) -> dict[Any, Any]:
    result = dict(pairs)
    return result if len(result) == len(pairs) else _with_repeats(result, [key for key, _ in pairs])


def _no_constant(name: str) -> Any:
    raise ValueError(f"{name} is not JSON")


_BaseLoader: Any = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


class _SpecLoader(_BaseLoader):  # type: ignore[misc]  # C or Python loader, chosen above
    """Safe YAML that keeps dates as text, because versions and enum values look like dates."""

    def construct_scalar(self, node: yaml.Node) -> Any:
        # PyYAML also makes text of an object with a `=` in it. As a key it would pass the count of repeats.
        if not isinstance(node, yaml.ScalarNode):
            raise yaml.constructor.ConstructorError(None, None, "text was expected", node.start_mark)
        return node.value


_SpecLoader.yaml_implicit_resolvers = {
    key: [(tag, pattern) for tag, pattern in resolvers if tag != "tag:yaml.org,2002:timestamp"]
    for key, resolvers in _BaseLoader.yaml_implicit_resolvers.items()
}


def _yaml_object(loader: Any, node: yaml.MappingNode) -> Iterator[dict[Any, Any]]:
    # `<<` brings in keys that the object may set again, so count before those are merged.
    names = [
        _MERGE if key.tag == "tag:yaml.org,2002:merge" else key.value
        for key, _ in node.value
        if isinstance(key, yaml.ScalarNode)
    ]
    result = _with_repeats({}, names)
    yield result  # empty at first, because the object may contain itself
    result.update(loader.construct_mapping(node))


_SpecLoader.add_constructor("tag:yaml.org,2002:map", _yaml_object)


def _parse_yaml(text: str) -> Any:
    # Not every reader ends a line at these, or skips a byte order mark there. In a comment that hides keys.
    if re.search("[\x85\u2028\u2029\ufeff]|\r(?!\n)", text):
        raise InvalidSpec("the YAML holds a line break or mark that only some readers know")
    depth = aliases = 0
    for event in yaml.parse(text, Loader=_SpecLoader):
        if isinstance(event, yaml.CollectionStartEvent):
            depth += 1
        elif isinstance(event, yaml.CollectionEndEvent):
            depth -= 1
        elif isinstance(event, yaml.AliasEvent):
            aliases += 1
        if depth > MAX_DEPTH or aliases > MAX_ALIASES:
            raise InputLimitExceeded("the YAML is nested too deeply or uses too many aliases")
    return yaml.load(text, Loader=_SpecLoader)  # noqa: S506 - subclass of the safe loader


class _Cleaner:
    """One pass that checks limits and references while it copies what matters."""

    def __init__(self, document: Document) -> None:
        self._document = document
        self._nodes = 0

    def clean(self, node: Any, names: bool, depth: int) -> Any:
        self._nodes += 1
        if depth > MAX_DEPTH or self._nodes > MAX_NODES:
            raise InputLimitExceeded("the file is nested too deeply or has too many values")
        if isinstance(node, list):
            return [self.clean(item, False, depth + 1) for item in node]
        if not isinstance(node, dict):
            return node
        result: dict[str, Any] = {}
        for raw_key, value in node.items():
            key = str(raw_key)  # YAML reads the status 200 as a number
            if key in result:
                self._document.clashes.add(key)
            if names:
                result[key] = self.clean(value, False, depth + 1)
            elif key in _DOC_KEYS or key.startswith("x-"):
                continue
            elif key in _DATA_KEYS:
                result[key] = data_text(value)
            elif key == "enum" and isinstance(value, list):
                result[key] = [data_text(item) for item in value]
            elif key == "security" and isinstance(value, list):
                result[key] = [self.clean(item, True, depth + 1) for item in value]
            else:
                if key == "$ref":
                    self._document.references.add(_checked_reference(value))
                result[key] = self.clean(value, key in _NAME_MAPS, depth + 1)
        if not names:
            self._keep_text(node, result)
        return result

    def _keep_text(self, node: dict[Any, Any], result: dict[str, Any]) -> None:
        for key, texts in (
            ("title", self._document.titles),
            ("description", self._document.descriptions),
        ):
            text = node.get(key)
            if isinstance(text, str) and text:
                texts[id(result)] = text


def _checked_reference(value: Any) -> str:
    if not isinstance(value, str):
        raise InvalidSpec("a $ref is not a string")
    if not value.startswith("#"):
        raise ReferenceRefused(
            "the file refers to another file or address; only local references are allowed"
        )
    return value


def look_up(root: Any, reference: str) -> Any:
    """The node a local reference points to, or None. `#Name` anchors are not supported."""
    if reference == "#":
        return root
    if not reference.startswith("#/"):
        return None
    node = root
    for part in reference[2:].split("/"):
        name = unquote(part).replace("~1", "/").replace("~0", "~")
        if isinstance(node, dict) and name in node:
            node = node[name]
        elif isinstance(node, list) and name.isdecimal() and int(name) < len(node):
            node = node[int(name)]
        else:
            return None
    return node


def data_text(value: Any) -> str:
    """JSON text of an enum or default value, so that `1`, `1.0` and `true` stay different."""
    try:
        return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    except (TypeError, ValueError, RecursionError) as error:
        raise InvalidSpec("a default or enum value is not JSON") from error
