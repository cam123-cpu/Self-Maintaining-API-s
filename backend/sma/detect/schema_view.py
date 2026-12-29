"""One flat view of a JSON Schema for OpenAPI 3.0 and 3.1: references, `allOf` and null resolved."""

from dataclasses import dataclass, field
from typing import Any

from sma.detect.load import Document, look_up
from sma.errors import InputLimitExceeded

MAX_REFERENCE_HOPS = 32
MAX_ALL_OF_DEPTH = 24
LIMIT_KEYS = (
    "maximum",
    "exclusiveMaximum",
    "maxLength",
    "maxItems",
    "maxProperties",
    "minimum",
    "exclusiveMinimum",
    "minLength",
    "minItems",
    "minProperties",
    "multipleOf",
    "pattern",
    "uniqueItems",
)
# Compared only for equality. A difference is reported as `unknown`.
OPAQUE_KEYS = (
    "$dynamicRef",
    "$recursiveRef",
    "contains",
    "contentSchema",
    "dependentRequired",
    "dependentSchemas",
    "discriminator",
    "else",
    "if",
    "maxContains",
    "minContains",
    "not",
    "patternProperties",
    "prefixItems",
    "propertyNames",
    "then",
    "unevaluatedItems",
    "unevaluatedProperties",
)


@dataclass
class Placed:
    """A schema node and where it is in its file."""

    node: Any
    at: str


@dataclass
class View:
    types: frozenset[str] = frozenset()  # without "null"; empty means any type
    nullable: bool = False
    format: str | None = None
    props: dict[str, Placed] = field(default_factory=dict)
    required: frozenset[str] = frozenset()
    items: Placed | None = None
    extra: Placed | bool | None = None  # additionalProperties
    variants: list[Placed] = field(default_factory=list)
    enum: list[str] | None = None
    default: str | None = None
    limits: dict[str, Any] = field(default_factory=dict)
    deprecated: bool = False
    opaque: dict[str, Any] = field(default_factory=dict)

    @property
    def is_open(self) -> bool:
        """Says nothing about its value."""
        return not (self.types or self.props or self.items or self.variants or self.enum or self.opaque)


def resolve(document: Document, placed: Placed) -> Placed:
    """Follow references. A missing target becomes an opaque schema, so any change to it is `unknown`."""
    node, at = placed.node, placed.at
    for _ in range(MAX_REFERENCE_HOPS):
        reference = node.get("$ref") if isinstance(node, dict) else None
        if not isinstance(reference, str):
            return Placed(node, at)
        target = look_up(document.root, reference)
        if target is None:
            return Placed({"not": {"unresolved": reference}}, at)
        siblings = {key: value for key, value in node.items() if key != "$ref"}
        if siblings and not document.is_30:
            return Placed({"allOf": [target, siblings]}, reference)
        node, at = target, reference
    raise InputLimitExceeded("a chain of references is too long or refers to itself")


def view(document: Document, placed: Placed, depth: int = 0) -> View:
    if depth > MAX_ALL_OF_DEPTH:
        raise InputLimitExceeded("`allOf` or a union is nested too deeply")
    placed = resolve(document, placed)
    node, at = placed.node, placed.at
    if node is True or node == {}:
        return View()
    if not isinstance(node, dict):
        return View(opaque={"not": node})
    result = _own_view(node, at)
    for index, part in enumerate(_list(node, "allOf")):
        result = _both(result, view(document, Placed(part, f"{at}/allOf/{index}"), depth + 1))
    for key in ("oneOf", "anyOf"):
        members = [Placed(part, f"{at}/{key}/{i}") for i, part in enumerate(_list(node, key))]
        kept = [member for member in members if not _is_null(document, member)]
        if len(kept) < len(members):
            result.nullable = True
        if len(kept) == 1:
            nullable = result.nullable
            result = _both(result, view(document, kept[0], depth + 1))
            result.nullable = result.nullable or nullable
        elif not result.variants:
            result.variants = kept
        elif kept:
            result.opaque[key] = [member.node for member in kept]
    return result


def _list(node: dict[str, Any], key: str) -> list[Any]:
    value = node.get(key)
    return value if isinstance(value, list) else []


def _is_null(document: Document, placed: Placed) -> bool:
    node = resolve(document, placed).node
    return isinstance(node, dict) and (node.get("type") in ("null", ["null"]) or node.get("enum") == ["null"])


def _own_view(node: dict[str, Any], at: str) -> View:
    stated = node.get("type")
    names = [stated] if isinstance(stated, str) else stated if isinstance(stated, list) else []
    types = {name for name in names if isinstance(name, str)}
    nullable = "null" in types or node.get("nullable") is True
    types.discard("null")
    props = node.get("properties")
    result = View(nullable=nullable, format=_text(node.get("format")), default=node.get("default"))
    if isinstance(props, dict):
        result.props = {name: Placed(value, f"{at}/properties/{name}") for name, value in props.items()}
        types = types or {"object"}
    if "items" in node:
        result.items = Placed(node["items"], f"{at}/items")
        types = types or {"array"}
    result.types = frozenset(types)
    result.required = frozenset(name for name in _list(node, "required") if isinstance(name, str))
    extra = node.get("additionalProperties")
    if isinstance(extra, dict) and extra:
        result.extra = Placed(extra, f"{at}/additionalProperties")
        result.types = result.types or frozenset({"object"})
    elif isinstance(extra, bool):
        result.extra = extra
    if isinstance(node.get("enum"), list):
        values = node["enum"]
        result.enum = [value for value in values if value != "null"]
        result.nullable = nullable or "null" in values
    elif "const" in node:
        result.enum = [node["const"]]
    result.limits = _limits(node)
    result.deprecated = node.get("deprecated") is True
    result.opaque = {key: node[key] for key in OPAQUE_KEYS if key in node}
    return result


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def _limits(node: dict[str, Any]) -> dict[str, Any]:
    limits = {key: node[key] for key in LIMIT_KEYS if key in node}
    for bound, exclusive in (("minimum", "exclusiveMinimum"), ("maximum", "exclusiveMaximum")):
        flag = limits.get(exclusive)
        if isinstance(flag, bool):  # OpenAPI 3.0 style
            del limits[exclusive]
            if flag and bound in limits:
                limits[exclusive] = limits.pop(bound)
    return limits


def _both(first: View, second: View) -> View:
    """A value must match both views (`allOf`)."""
    props = dict(first.props)
    for name, placed in second.props.items():
        known = props.get(name)
        props[name] = placed if known is None else Placed({"allOf": [known.node, placed.node]}, placed.at)
    if first.enum is not None and second.enum is not None:
        enum: list[str] | None = [value for value in first.enum if value in second.enum]
    else:
        enum = first.enum if first.enum is not None else second.enum
    opaque = {**first.opaque, **second.opaque}
    if first.items is not None and second.items is not None:
        opaque["items"] = second.items.node
    if first.variants and second.variants:
        opaque["variants"] = [placed.node for placed in second.variants]
    # A part that says nothing about type does not forbid null; `nullable` beside `allOf` is the 3.0 idiom.
    nullable = (
        first.nullable or second.nullable
        if not (first.types and second.types)
        else (first.nullable and second.nullable)
    )
    return View(
        types=first.types & second.types or first.types or second.types,
        nullable=nullable,
        format=first.format or second.format,
        props=props,
        required=first.required | second.required,
        items=first.items or second.items,
        extra=first.extra if first.extra is not None else second.extra,
        variants=first.variants or second.variants,
        enum=enum,
        default=first.default if first.default is not None else second.default,
        limits={**second.limits, **first.limits},
        deprecated=first.deprecated or second.deprecated,
        opaque=opaque,
    )


def describe(shape: View) -> str:
    """Short text for people, such as `array of string` or `string (date-time)`."""
    if shape.props:
        names = [name if name in shape.required else f"{name}?" for name in shape.props]
        text = f"{{ {', '.join(names[:8])}{', ...' if len(names) > 8 else ''} }}"
    elif shape.enum:
        text = " or ".join(shape.enum[:8]) + (" or ..." if len(shape.enum) > 8 else "")
    elif shape.variants:
        text = f"one of {len(shape.variants)} forms"
    else:
        text = " or ".join(sorted(shape.types)) or "any"
        if shape.format:
            text += f" ({shape.format})"
    return f"{text} or null" if shape.nullable else text
