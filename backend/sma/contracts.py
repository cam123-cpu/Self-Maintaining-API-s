"""Shared data contracts (docs/ARCHITECTURE.md section 7 and 8). Frozen after review; ask B1 for changes.

Conventions
- Models are immutable. Lists are tuples; a list is accepted as input.
- Every `*_byte` offset counts UTF-8 bytes in the raw file, BOM included. Spans are half-open.
- File contents, specs, SDK archives and patches live in the artifact store under their SHA-256.
- Money is an integer number of micro-dollars (1 USD = 1_000_000).
- Text from a provider, a customer or a model is data. Escape it at the point of display.
"""

import base64
import binascii
import hashlib
import json
import re
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Any, ClassVar, Final, Literal, Protocol, Self, get_args

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)


class Contract(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


# --- Shared field types ---


def _check_path(value: str) -> str:
    parts = value.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError("path must be relative, normalized and must not climb")
    if any(char in value for char in "\\:") or any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError("path must use '/' and hold no ':' or control characters")
    return value


def _to_utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


def _not_blank(value: str) -> str:
    if not value.strip():
        raise ValueError("must not be blank")
    return value


Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
GitSha = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]
RelPath = Annotated[str, StringConstraints(min_length=1, max_length=1024), AfterValidator(_check_path)]
UtcTime = Annotated[AwareDatetime, AfterValidator(_to_utc)]
HttpsUrl = Annotated[str, StringConstraints(pattern=r'^https://[^\s<>"\\]+$', max_length=2048)]
Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9._-]*$", max_length=100)]
ShortText = Annotated[str, StringConstraints(min_length=1, max_length=300), AfterValidator(_not_blank)]
Detail = Annotated[str, StringConstraints(min_length=1, max_length=8000), AfterValidator(_not_blank)]
Snippet = Annotated[str, StringConstraints(max_length=20_000)]
ReasonCode = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$", max_length=64)]
Offset = Annotated[int, Field(ge=0)]
Count = Annotated[int, Field(ge=0)]
MicroUsd = Annotated[int, Field(ge=0)]

ReleaseId = Annotated[str, StringConstraints(pattern=r"^rel_[0-9a-f]{16}$")]
ChangeId = Annotated[str, StringConstraints(pattern=r"^chg_[0-9a-f]{16}$")]
SnapshotId = Annotated[str, StringConstraints(pattern=r"^snap_[0-9a-f]{16}$")]
SiteId = Annotated[str, StringConstraints(pattern=r"^site_[0-9a-f]{16}$")]
RepoId = Annotated[str, StringConstraints(pattern=r"^repo_[a-z0-9][a-z0-9_-]{0,63}$")]
RunId = Annotated[str, StringConstraints(pattern=r"^run_[a-z0-9]{8,32}$")]
DetectionId = Annotated[str, StringConstraints(pattern=r"^det_[a-z0-9]{8,32}$")]

Language = Literal["python", "typescript", "javascript"]
Surface = Literal["openapi", "python_sdk", "ts_sdk"]


# --- Hashing and IDs: the only implementations ---


def canonical_json(value: Any) -> bytes:
    """Stable UTF-8 JSON used under every hash."""
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode()


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _short_id(prefix: str, *parts: Any) -> str:
    return f"{prefix}_{sha256_hex(canonical_json(list(parts)))[:16]}"


def compute_release_id(
    provider: str,
    package: str,
    surface: str,
    from_identity: "ArtifactIdentity",
    to_identity: "ArtifactIdentity",
) -> str:
    """Covers what both artifacts proved to be. Every change fingerprint covers this ID in turn."""
    sides = [identity.model_dump(mode="json") for identity in (from_identity, to_identity)]
    return _short_id("rel", provider, package, surface, *sides)


def compute_site_id(change_id: str, path: str, start_byte: int, end_byte: int) -> str:
    """The ID names the site in the original snapshot and does not change when edits shift it."""
    return _short_id("site", change_id, path, start_byte, end_byte)


def compute_patch_id(patch: str) -> str:
    return sha256_hex(patch.encode())


# --- Transforms ---

PathKey = Annotated[str, StringConstraints(min_length=1, max_length=200)]
Identifier = Annotated[str, StringConstraints(pattern=r"^[A-Za-z_$][A-Za-z0-9_$]*$", max_length=200)]


class RenameSymbol(Contract):
    """Replace the last name of `location.symbol` with `new_name`. Everything before it stays.

    `Stripe.ErrorType.X` -> `Stripe.errors.X` is a rename of the namespace `Stripe.ErrorType`.
    Site: the identifier token alone, one site per token. An import specifier is a site too.
    A move to another module or another parent object is not expressible: use the model or a report.

    Both languages: the token must resolve to `location.symbol` through imports or `access`; a matching
    name alone (`redis.del()`) is never enough. Abstain with
    - `name_conflict` if a directly imported name changes and `new_name` is already bound in that file;
    - `linked_site_abstained` for every token of an import binding in a file if one cannot be edited;
    - `dynamic_code` for `getattr`, `obj[name]`, or a name in a string.
    Python: `import x as y` and `from x import Old as Y` change only the import token. `__all__` entries and
    re-exports (`from x import Old` in `__init__.py`) abstain with `public_reexport`.
    TypeScript: `import { Old as Y }` and `const { Old: Y } = require()` change only the source name. A
    shorthand `const { old } = client` becomes `{ new: old }`. `export { Old } from` abstains with
    `public_reexport`. Subclass overrides and `declare module` blocks abstain with `unsupported_syntax`.
    """

    type: Literal["rename_symbol"] = "rename_symbol"
    new_name: Identifier


class OldArg(Contract):
    """One argument of the old call. It is found by `position` first, then by `keyword` (Python only)."""

    ref: Identifier
    position: Count | None = None
    keyword: Identifier | None = None
    required: bool = True
    # `string`: literal, template or f-string, or a value the TypeScript checker proves is a string.
    # `object`: an object literal whose keys are all in `object_keys`, with at least one key.
    value: Literal["any", "string", "object"] = "any"
    object_keys: tuple[PathKey, ...] = ()

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.position is None and self.keyword is None:
            raise ValueError("an old argument needs a position or a keyword")
        if (self.value == "object") != bool(self.object_keys):
            raise ValueError("object_keys is required for, and only for, value='object'")
        return self


class PassArg(Contract):
    """Copy the source text of an old argument. `keyword` makes it a Python keyword argument."""

    type: Literal["pass"] = "pass"
    ref: Identifier
    keyword: Identifier | None = None


class ObjectEntry(Contract):
    key: PathKey
    ref: Identifier


class ObjectArg(Contract):
    """A new object literal (TypeScript/JavaScript only)."""

    type: Literal["object"] = "object"
    entries: tuple[ObjectEntry, ...] = Field(min_length=1)


class UndefinedArg(Contract):
    """The literal `undefined` (TypeScript/JavaScript only)."""

    type: Literal["undefined"] = "undefined"


NewArg = Annotated[PassArg | ObjectArg | UndefinedArg, Field(discriminator="type")]


class RewriteArgs(Contract):
    """Rebuild the argument list of calls to `location.symbol`.

    Site: the whole call expression. The callee and the parentheses are not edited.

    Both languages: each argument at the site must match exactly one entry of `old_args`, or be named in
    `keep_keywords`; each required entry must be present. A call that already has the new form must not match.
    An absent optional argument is left out, allowed only when nothing positional follows it. Abstain with
    - `dynamic_arguments` for `*args`, `**kwargs`, spread, or a computed object key;
    - `conditions_not_met` if an argument is unmatched or its `value` test is not proven;
    - `side_effects` if arguments change order and more than one is not a name, attribute chain or literal;
    - `comment_would_be_lost` if a comment sits between arguments that move.
    Python: a positional and a keyword form of the same argument are both matched. `keep_keywords` stay
    unchanged, after the new arguments.
    TypeScript: only positional arguments exist, so `keyword` and `keep_keywords` must be empty. A call with
    explicit type arguments abstains with `unsupported_syntax`.
    """

    type: Literal["rewrite_args"] = "rewrite_args"
    old_args: tuple[OldArg, ...] = Field(min_length=1)
    new_args: tuple[NewArg, ...] = Field(min_length=1)
    keep_keywords: tuple[Identifier, ...] = ()

    @model_validator(mode="after")
    def _check(self) -> Self:
        old_refs = [arg.ref for arg in self.old_args]
        _unique(old_refs, "old_args ref")
        _unique([arg.position for arg in self.old_args if arg.position is not None], "old_args position")
        keywords = [arg.keyword for arg in self.old_args if arg.keyword is not None]
        _unique([*keywords, *self.keep_keywords], "keyword")
        used: list[str] = []
        seen_keyword = False
        for arg in self.new_args:
            if isinstance(arg, PassArg):
                used.append(arg.ref)
                if seen_keyword and arg.keyword is None:
                    raise ValueError("a positional argument cannot follow a keyword argument")
                seen_keyword = seen_keyword or arg.keyword is not None
            elif isinstance(arg, ObjectArg):
                used.extend(entry.ref for entry in arg.entries)
                _unique([entry.key for entry in arg.entries], "object key")
        if sorted(used) != sorted(old_refs):
            raise ValueError("each old argument must be used exactly once in new_args")
        return self


class RenameRequestField(Contract):
    """Rename one key of a JSON request body sent to `location.method` + `location.path`.

    `container` leads from the body root to the object holding the key; "*" means every array element.
    `wrap="list"` also turns the value `v` into `[v]`.
    Site: the whole HTTP call. The edited key must be in the site's window.

    Both languages: method and URL must resolve to the operation, and the body must be a literal at the call
    or a local variable assigned once to a literal and only read before the call. Abstain with
    - `dynamic_arguments` for `**body`, spread or computed keys in the body;
    - `name_conflict` if `new_name` is already in the same object;
    - `ambiguous_value` if `wrap="list"` and the value's own text shows None, null, undefined or a list;
    - `conditions_not_met` for a body that is built, mutated or passed in from another function.
    Python: a `dict` display passed as `json=`. `data=`, `dict(...)` and `json.dumps` of a variable abstain.
    TypeScript: an object literal, directly or inside `JSON.stringify(...)`. Shorthand `{ old }` becomes
    `{ new: old }`. A body with an explicit type annotation abstains with `unsupported_syntax`.
    """

    type: Literal["rename_request_field"] = "rename_request_field"
    container: tuple[PathKey, ...] = ()
    old_name: PathKey
    new_name: PathKey
    wrap: Literal["none", "list"] = "none"

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.old_name == self.new_name:
            raise ValueError("old_name and new_name are equal")
        return self


class MoveResponseField(Contract):
    """Read a JSON response field from a new place: `body[from]` -> `body[to]`.

    `container` leads from the body root to the common parent; "*" means every array element. `from_path` and
    `to_path` start there and hold object keys only. Choosing an array index is a business choice.
    Site: the full access expression up to and including the last key of `from_path`.

    Both languages: the object must come from the operation's response through at most two tracked
    assignments. Only reads are edited. Abstain with
    - `conditions_not_met` if the object is reassigned, or the access is a write, delete or membership test;
    - `dynamic_code` for a computed key.
    Python: `x["a"]` becomes `x["b"]["c"]`. `x.get("a")` and `x.get("a", d)` are edited only when `to_path`
    has one key; otherwise abstain with `ambiguous_value`, since a missing parent would change the result.
    Attribute access on a parsed model abstains with `unsupported_syntax`.
    TypeScript: `x.a` and `x["a"]` are edited, as `.b` or `["b"]` when `b` is not an identifier. Optional
    access `x?.a` or `x.a?.b` and destructuring are edited only when `to_path` has one key. A value cast to a
    declared type abstains with `unsupported_syntax`, because the type would also need to change.
    """

    type: Literal["move_response_field"] = "move_response_field"
    container: tuple[PathKey, ...] = ()
    from_path: tuple[PathKey, ...] = Field(min_length=1)
    to_path: tuple[PathKey, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.from_path == self.to_path:
            raise ValueError("from_path and to_path are equal")
        if "*" in self.from_path or "*" in self.to_path:
            raise ValueError("'*' is allowed only in container")
        return self


class SetVersionPin(Contract):
    """Replace a literal API version. This is the only transform that moves a pin.

    Site: the string literal that holds the version, quotes included. The quote style is kept.

    Both languages: the literal must equal one of `from_values`; anything else abstains with
    `conditions_not_met`. A value from a variable, environment or f-string abstains with `ambiguous_value`,
    unless it is a constant in the same file used for nothing else. The planner adds the rule that every other
    site is fixed and the scan is complete.
    `http_header`: header name, compared without case, in a headers literal that reaches a request to one of
    `Release.base_urls`. Python: `headers=` or a session's `.headers`. TypeScript: `headers` of `fetch`, or of
    an `axios` call or instance.
    `client_option`: argument or option key of the constructor in `location.symbol`. Python: keyword argument.
    TypeScript: key of an object literal argument.
    `module_attribute`: assignment to `location.symbol`, such as `stripe.api_version = "..."`. Python only.
    """

    type: Literal["set_version_pin"] = "set_version_pin"
    pin: Literal["http_header", "client_option", "module_attribute"]
    name: Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_-]*$", max_length=100)]
    from_values: tuple[ShortText, ...] = Field(min_length=1)
    to_value: ShortText

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.to_value in self.from_values:
            raise ValueError("to_value is also in from_values")
        return self


Transform = Annotated[
    RenameSymbol | RewriteArgs | RenameRequestField | MoveResponseField | SetVersionPin,
    Field(discriminator="type"),
]


# --- Changes and releases ---

ChangeKind = Literal[
    "operation.removed",
    "operation.moved",
    "request.field_removed",
    "request.field_renamed",
    "request.field_required",
    "request.type_changed",
    "request.constraint_tightened",
    "request.default_changed",
    "response.field_removed",
    "response.field_renamed_or_moved",
    "response.type_changed",  # includes "became nullable"
    "response.enum_added",
    "response.status_or_media_changed",
    "auth.changed",
    "server.changed",  # base URL or API version pin
    "sdk.symbol_removed_or_renamed",
    "sdk.signature_changed",
    "sdk.type_changed",
    "lifecycle.deprecated",
    "behavior.changed",
    "unknown",  # not one of the 20 kinds: a rule we do not map yet
]
ContractEffect = Literal["breaking", "conditional", "behavioral", "deprecation", "additive", "unknown"]

TRANSFORM_KINDS: Final[dict[str, frozenset[str]]] = {
    "rename_symbol": frozenset({"sdk.symbol_removed_or_renamed", "lifecycle.deprecated"}),
    "rewrite_args": frozenset({"sdk.signature_changed"}),
    "rename_request_field": frozenset(
        {"request.field_renamed", "request.field_removed", "lifecycle.deprecated"}
    ),
    "move_response_field": frozenset(
        {"response.field_renamed_or_moved", "response.field_removed", "lifecycle.deprecated"}
    ),
    "set_version_pin": frozenset({"server.changed"}),
}

_ACCESS = r"^[@A-Za-z0-9_./-]+:[A-Za-z_$][\w$]*(\(\))?(\.[A-Za-z_$][\w$]*(\(\))?)*$"
AccessPath = Annotated[str, StringConstraints(pattern=_ACCESS, max_length=500)]


class SymbolRef(Contract):
    """An SDK symbol: where it is declared, and how customer code reaches it."""

    # Where the SDK declares it. Python: "twilio.twiml.voice_response". TypeScript: "openai/resources/files".
    module: Annotated[str, StringConstraints(pattern=r"^[@A-Za-z0-9_./-]+$", max_length=300)]
    # Dotted name inside the module, such as "Say.ssml_emphasis" or "Stripe.ErrorType".
    name: Annotated[
        str, StringConstraints(pattern=r"^[A-Za-z_$][\w$]*(\.[A-Za-z_$][\w$]*)*$", max_length=300)
    ]
    kind: Literal["class", "function", "method", "attribute", "namespace", "type"]
    # Routes from an import to the symbol, such as "openai:OpenAI().files.del". `()` is a call or `new`.
    # The export name `default` means the default export and the value returned by `require(module)`.
    access: tuple[AccessPath, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _check(self) -> Self:
        last = self.name.rsplit(".", 1)[-1]
        for path in self.access:
            end = path.split(":", 1)[1].rsplit(".", 1)[-1]
            if end not in (last, "default"):
                raise ValueError(f"access path {path!r} does not end in {last!r}")
        return self


class ChangeLocation(Contract):
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"] | None = None
    # OpenAPI path template, relative to `Release.base_urls`, such as "/payments/{id}".
    path: Annotated[str, StringConstraints(pattern=r"^/\S*$", max_length=1000)] | None = None
    # JSON pointer from the body root ("/data/*/fee"), or the parameter name for an SDK signature.
    pointer: Annotated[str, StringConstraints(max_length=1000)] | None = None
    symbol: SymbolRef | None = None
    direction: Literal["request", "response"] | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.method is None) != (self.path is None):
            raise ValueError("method and path come together")
        return self


class Replacement(Contract):
    target: ShortText  # what to use instead, in words or as a name; shown to people and to the model
    # `inferred`: our own remove/add pairing. Unusable until an operator confirms it.
    basis: Literal["provider_quote", "reviewed_pack", "inferred"]
    quote: Snippet | None = None
    source_url: HttpsUrl | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.basis == "provider_quote" and not (self.quote and self.quote.strip()):
            raise ValueError("provider_quote needs the quote")
        if self.basis != "inferred" and self.source_url is None:
            raise ValueError(f"{self.basis} needs a source_url")
        if self.basis == "inferred" and self.quote is not None:
            raise ValueError("an inferred replacement cannot carry a provider quote")
        return self


class Evidence(Contract):
    source: Literal["old_spec", "new_spec", "old_sdk", "new_sdk", "pack", "page", "oasdiff"]
    sha256: Sha256  # of the saved source
    pointer: Annotated[str, StringConstraints(max_length=1000)] | None = None
    excerpt: Snippet | None = None
    url: HttpsUrl | None = None


class ChangeBody(Contract):
    """A change without its identity. Build a ChangeSpec with `make_change(body)`."""

    release_id: ReleaseId
    surface: Surface
    kind: ChangeKind
    location: ChangeLocation
    contract_effect: ContractEffect
    before: Snippet | None = None  # schema or signature fragment, for display
    after: Snippet | None = None
    basis: Literal["diff", "reviewed_pack", "prose"]
    replacement: Replacement | None = None
    transform: Transform | None = None
    # `both`: the new code also works on `from_version`.
    works_on: Literal["both", "new_only"]
    evidence: tuple[Evidence, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _check_body(self) -> Self:
        self._check_location()
        transform = self.transform
        if transform is None:
            return self
        if self.basis == "prose":
            raise ValueError("a prose change can never drive an edit")
        if self.replacement is None:
            raise ValueError("a transform needs a stated replacement")
        if self.contract_effect in ("additive", "unknown"):
            raise ValueError(f"a change with effect {self.contract_effect!r} cannot have a transform")
        if self.kind not in TRANSFORM_KINDS[transform.type]:
            raise ValueError(f"{transform.type} does not apply to {self.kind}")
        where = self.location
        if isinstance(transform, RenameSymbol | RewriteArgs):
            if where.symbol is None or self.surface == "openapi":
                raise ValueError(f"{transform.type} needs an SDK surface and location.symbol")
            if (
                isinstance(transform, RenameSymbol)
                and where.symbol.name.rsplit(".", 1)[-1] == transform.new_name
            ):
                raise ValueError("new_name equals the old name")
            if isinstance(transform, RewriteArgs):
                self._check_arg_language(transform)
        elif isinstance(transform, RenameRequestField | MoveResponseField):
            direction = "request" if isinstance(transform, RenameRequestField) else "response"
            if self.surface != "openapi" or where.path is None or where.direction != direction:
                raise ValueError(f"{transform.type} needs an OpenAPI operation and direction {direction!r}")
        else:
            if (transform.pin == "http_header") != (self.surface == "openapi"):
                raise ValueError("http_header pins belong to openapi; the other pins belong to an SDK")
            if transform.pin == "module_attribute" and self.surface != "python_sdk":
                raise ValueError("module_attribute pins exist only in Python")
            if self.works_on != "new_only":
                raise ValueError("moving a version pin is always works_on='new_only'")
        return self

    def _check_location(self) -> None:
        where, group = self.location, self.kind.split(".")[0]
        if self.surface == "openapi":
            if where.symbol is not None:
                raise ValueError("an openapi change has no symbol")
            if group in ("operation", "request", "response") and where.path is None:
                raise ValueError(f"{self.kind} needs method and path")
            if group == "sdk":
                raise ValueError("sdk.* kinds need an SDK surface")
        elif where.symbol is None:
            raise ValueError("an SDK change needs location.symbol")
        if group in ("request", "response") and where.direction != group:
            raise ValueError(f"{self.kind} needs direction {group!r}")

    def _check_arg_language(self, transform: RewriteArgs) -> None:
        if self.surface == "ts_sdk":
            uses_keywords = any(arg.keyword for arg in transform.old_args) or any(
                isinstance(arg, PassArg) and arg.keyword for arg in transform.new_args
            )
            if uses_keywords or transform.keep_keywords:
                raise ValueError("TypeScript calls have no keyword arguments")
        elif any(not isinstance(arg, PassArg) for arg in transform.new_args):
            raise ValueError("object and undefined arguments exist only in TypeScript")
        elif any(arg.value == "object" for arg in transform.old_args):
            raise ValueError("value='object' exists only in TypeScript")


class ChangeSpec(ChangeBody):
    # Stable across edits: hash of release, surface, kind and location. An edited change keeps its ID and gets
    # a new fingerprint, so the old approval stops matching.
    id: ChangeId
    fingerprint: Sha256

    @model_validator(mode="after")
    def _check_identity(self) -> Self:
        if self.id != compute_change_id(self):
            raise ValueError("id does not match the change")
        if self.fingerprint != compute_fingerprint(self):
            raise ValueError("fingerprint does not match the change")
        return self


def compute_change_id(change: ChangeBody) -> str:
    location = change.location.model_dump(mode="json")
    if change.location.symbol is not None:
        location["symbol"] = [change.location.symbol.module, change.location.symbol.name]
    return _short_id("chg", change.release_id, change.surface, change.kind, location)


def compute_fingerprint(change: ChangeBody) -> str:
    """SHA-256 of the whole change except `id` and `fingerprint`. Approvals are bound to it."""
    return sha256_hex(canonical_json(change.model_dump(mode="json", exclude={"id", "fingerprint"})))


def make_change(body: ChangeBody) -> ChangeSpec:
    fields = {name: getattr(body, name) for name in ChangeBody.model_fields}
    return ChangeSpec(**fields, id=compute_change_id(body), fingerprint=compute_fingerprint(body))


IdentityMethod = Literal["wheel_metadata", "npm_package_json", "openapi_info", "catalog_hash"]
_IDENTITY_METHODS: Final[dict[str, IdentityMethod]] = {
    "openapi": "openapi_info",
    "python_sdk": "wheel_metadata",
    "ts_sdk": "npm_package_json",
}


class ArtifactIdentity(Contract):
    """What one artifact proved to be before it was compared.

    Every method but `catalog_hash` repeats what the file says about itself. That rules out a mix-up. It does
    not prove who published the file.
    """

    method: IdentityMethod
    # `openapi_info`: the title in the file. `catalog_hash`: `Release.package`. SDKs: the package name, for
    # Python in its normalised form (PEP 503).
    name: ShortText
    version: ShortText
    sha256: Sha256


def _python_name(package: str) -> str:
    """The one spelling of a Python package name (PEP 503)."""
    return re.sub(r"[-_.]+", "-", package).lower()


class Release(Contract):
    """One provider package moving between two versions, on one surface."""

    id: ReleaseId
    provider: Slug
    package: ShortText  # package name as published; for openapi, the catalog's name for the API
    surface: Surface
    from_version: ShortText
    to_version: ShortText
    from_sha: Sha256  # artifact: old spec file, wheel or npm tarball
    to_sha: Sha256
    from_identity: ArtifactIdentity
    to_identity: ArtifactIdentity
    # Prefix of every raw HTTP call, such as "https://api.example.com/v1". Required for openapi.
    base_urls: tuple[HttpsUrl, ...] = ()
    effective_at: UtcTime | None = None
    crosscheck_notes: tuple[Detail, ...] = ()
    changes: tuple[ChangeSpec, ...] = ()

    @model_validator(mode="after")
    def _check(self) -> Self:
        for identity, version, sha256 in (
            (self.from_identity, self.from_version, self.from_sha),
            (self.to_identity, self.to_version, self.to_sha),
        ):
            if (identity.version, identity.sha256) != (version, sha256):
                raise ValueError("an identity must match the version and hash of its artifact")
            if identity.method not in ("catalog_hash", _IDENTITY_METHODS[self.surface]):
                raise ValueError("an identity must be proved in the way that fits the surface")
        if (self.from_identity.method, self.from_identity.name) != (
            self.to_identity.method,
            self.to_identity.name,
        ):
            raise ValueError("both artifacts must be the same package")
        expected = compute_release_id(
            self.provider, self.package, self.surface, self.from_identity, self.to_identity
        )
        if self.id != expected:
            raise ValueError("id does not match the release")
        names = {"openapi_info": self.from_identity.name, "wheel_metadata": _python_name(self.package)}
        if self.from_identity.name != names.get(self.from_identity.method, self.package):
            raise ValueError("the proved name must be the package of the release")
        if self.surface == "openapi" and not self.base_urls:
            raise ValueError("an openapi release needs base_urls")
        _unique([change.id for change in self.changes], "change id")
        if any(change.release_id != self.id or change.surface != self.surface for change in self.changes):
            raise ValueError("every change must have this release's id and surface")
        return self


class Approval(Contract):
    change_id: ChangeId
    fingerprint: Sha256
    decision: Literal["approve", "reject"]
    replacement_confirmed: bool = False
    decided_at: UtcTime

    def permits(self, change: ChangeSpec) -> bool:
        """The only test of R7: may this change be routed to a fixer?"""
        return (
            self.decision == "approve"
            and self.change_id == change.id
            and self.fingerprint == change.fingerprint
            and change.basis != "prose"
            and change.replacement is not None
            and (change.replacement.basis != "inferred" or self.replacement_confirmed)
        )


# --- Repositories and snapshots ---


class Repo(Contract):
    id: RepoId
    # GitHub's repository ID (positive), or a negative number from our database for a folder or fixture.
    numeric_id: int
    name: ShortText
    source: Literal["fixture", "local", "github"]
    root: Annotated[str, StringConstraints(min_length=1, max_length=1024)] | None = (
        None  # folder, if not on GitHub
    )
    full_name: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$")] | None = None
    base_branch: ShortText = "main"
    allow_model: bool = False
    allow_unverified_draft: bool = False
    allow_publish: bool = False

    @model_validator(mode="after")
    def _check(self) -> Self:
        github = self.source == "github"
        if github != (self.numeric_id > 0) or self.numeric_id == 0:
            raise ValueError("numeric_id is positive for GitHub and negative otherwise")
        if github != (self.full_name is not None) or github == (self.root is not None):
            raise ValueError("a GitHub repository has full_name; any other has root")
        if self.allow_publish and not github:
            raise ValueError("only a GitHub repository can be published to")
        return self


def compute_change_key(repo: Repo, release: Release) -> str:
    """One pull request per repository, base branch and target version."""
    parts = [repo.numeric_id, repo.base_branch, release.provider, release.package, release.to_version]
    return sha256_hex(canonical_json(parts))


def branch_for(change_key: str) -> str:
    return f"sma/{change_key[:16]}"


def marker_for(change_key: str) -> str:
    """Hidden line in the pull request body that lets us find our own pull request again."""
    return f"<!-- sma:change_key={change_key} -->"


SkipCode = Literal[
    # Left out on purpose. These do not make a scan incomplete.
    "secret_file",
    "vcs_dir",
    "vendored",
    # Should have been read. If the file is source code, the scanner repeats it in ScanReport.skipped.
    "too_large",
    "symlink",
    "submodule",
    "unsafe_path",
    "case_collision",
    "not_utf8",
    "parse_error",
    "timeout",
    "worker_crash",
    "limit_reached",
]


class SkippedFile(Contract):
    path: Annotated[str, StringConstraints(max_length=4096)]  # as found, so it may be unsafe: never open it
    code: SkipCode
    detail: Detail


class SnapshotFile(Contract):
    path: RelPath
    size: Count
    mode: Literal["100644", "100755"]
    sha256: Sha256


def compute_snapshot_id(
    repo_id: str, base_ref: str, base_sha: str | None, files: Iterable[SnapshotFile]
) -> str:
    return _short_id("snap", repo_id, base_ref, base_sha, compute_tree_sha(files))


def compute_tree_sha(files: Iterable[SnapshotFile]) -> str:
    """Hash of paths, modes and contents. The fixture runner matches its allowlist against this."""
    return sha256_hex(canonical_json(sorted([file.path, file.mode, file.sha256] for file in files)))


class Snapshot(Contract):
    id: SnapshotId
    repo_id: RepoId
    base_ref: ShortText
    base_sha: GitSha | None = None  # null for a local folder or fixture
    files: tuple[SnapshotFile, ...]  # sorted by path
    skipped: tuple[SkippedFile, ...] = ()

    @model_validator(mode="after")
    def _check(self) -> Self:
        paths = [file.path for file in self.files]
        if paths != sorted(paths):
            raise ValueError("files must be sorted by path")
        _unique([path.casefold() for path in paths], "path (ignoring case)")
        if self.id != compute_snapshot_id(self.repo_id, self.base_ref, self.base_sha, self.files):
            raise ValueError("id does not match the snapshot")
        return self


class RepoArchive(Contract):
    """A GitHub tarball already downloaded to the artifact store by `publish`, which holds the read token."""

    sha256: Sha256
    base_sha: GitSha


# --- Scan ---


class Span(Contract):
    start_byte: Offset
    end_byte: Offset

    @model_validator(mode="after")
    def _check_span(self) -> Self:
        if self.start_byte > self.end_byte:
            raise ValueError("start_byte is after end_byte")
        return self


class CallSite(Span):
    """One affected place. The transform docstrings say which node the span covers; without a transform it is
    the smallest expression that uses the changed thing."""

    id: SiteId
    change_id: ChangeId
    language: Language
    path: RelPath
    line: Annotated[int, Field(ge=1)]
    end_line: Annotated[int, Field(ge=1)]
    target: ShortText  # what it resolved to, such as "POST https://api.example.com/v1/users/{}"
    # `exact`: symbol or URL fully resolved. `probable`: import evidence. `possible`: text match only.
    confidence: Literal["exact", "probable", "possible"]
    reason: Detail
    window: Span  # enclosing function, or the statement at module level; edits stay inside
    import_spans: tuple[Span, ...] = ()  # import statements an edit for this site may also touch

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.start_byte == self.end_byte:
            raise ValueError("a call site cannot be empty")
        if self.end_line < self.line:
            raise ValueError("end_line is before line")
        if self.window.start_byte > self.start_byte or self.window.end_byte < self.end_byte:
            raise ValueError("window must enclose the site")
        return self


class DetectedVersion(Contract):
    value: ShortText
    source: Literal["manifest", "lockfile", "http_header", "client_option", "module_attribute"]
    path: RelPath


class ScanReport(Contract):
    snapshot_id: SnapshotId
    release_id: ReleaseId
    detected_version: DetectedVersion | None = None  # null also when two sources disagree
    sites: tuple[CallSite, ...] = ()
    skipped: tuple[SkippedFile, ...] = ()  # source files that could not be scanned
    complete: bool

    @model_validator(mode="after")
    def _check(self) -> Self:
        _unique([site.id for site in self.sites], "site id")
        if self.complete and self.skipped:
            raise ValueError("a scan with skipped source files is not complete")
        return self


class SiteContract(Contract):
    """Result of checking one site against the new spec or SDK, without running code."""

    site_id: SiteId
    status: Literal["passed", "failed", "inconclusive"]
    detail: Detail


# --- Plan and fix ---

# Reasons to leave a site alone. The planner uses the first group; fixers use all of them.
AbstentionCode = Literal[
    "not_approved",
    "replacement_unconfirmed",
    "no_replacement",
    "business_choice",
    "auth_change",
    "prose_only",
    "low_confidence",
    "model_not_allowed",
    "no_model_key",
    "pin_blocked",  # a version pin cannot move while another site is unresolved
    "dynamic_arguments",
    "dynamic_code",
    "conditions_not_met",
    "ambiguous_value",
    "name_conflict",
    "side_effects",
    "comment_would_be_lost",
    "public_reexport",
    "linked_site_abstained",
    "unsupported_syntax",
    "model_gave_up",
    "model_refused",
    "model_invalid_output",
    "model_no_progress",
    "model_forbidden_edit",
    "model_error",
    "budget_exhausted",
]
RouteReason = Literal["codemod_ready", "model_ready"] | AbstentionCode


class SiteRoute(Contract):
    site_id: SiteId
    route: Literal["codemod", "model", "report"]
    reason: RouteReason
    detail: Detail

    @model_validator(mode="after")
    def _check(self) -> Self:
        ready = {"codemod": "codemod_ready", "model": "model_ready"}.get(self.route)
        if ready is not None and self.reason != ready:
            raise ValueError(f"route {self.route!r} must have reason {ready!r}")
        if ready is None and self.reason in ("codemod_ready", "model_ready"):
            raise ValueError("a report route needs the reason it was not fixed")
        return self


class Plan(Contract):
    snapshot_id: SnapshotId
    release_id: ReleaseId
    delivery_mode: Literal["pull_request", "patch_only", "report_only", "no_action"]
    reason: Detail
    routes: tuple[SiteRoute, ...] = ()  # exactly one per scanned site
    pin_moves: tuple[SiteId, ...] = ()  # sites whose edit moves a version pin
    required_upgrade: Detail | None = None  # for patch_only: what the patch must be merged with

    @model_validator(mode="after")
    def _check(self) -> Self:
        _unique([route.site_id for route in self.routes], "route site_id")
        fixes = {route.site_id for route in self.routes if route.route != "report"}
        if self.delivery_mode == "no_action" and self.routes:
            raise ValueError("no_action means there are no affected sites")
        if self.delivery_mode in ("pull_request", "patch_only") and not fixes:
            raise ValueError(f"{self.delivery_mode} needs at least one site to fix")
        if self.delivery_mode == "report_only" and fixes:
            raise ValueError("report_only cannot route a site to a fixer")
        if (self.delivery_mode == "patch_only") != (self.required_upgrade is not None):
            raise ValueError("required_upgrade is needed for, and only for, patch_only")
        if not set(self.pin_moves) <= fixes:
            raise ValueError("a pin move must be a routed site")
        if self.pin_moves and len(fixes) != len(self.routes):
            raise ValueError("a version pin moves only when every site is fixed")
        return self


class Edit(Span):
    """Replace bytes [start_byte, end_byte) of one file. An empty span inserts."""

    path: RelPath
    file_sha256: Sha256  # of the file in the original snapshot
    replacement_b64: str
    site_id: SiteId
    author: Literal["codemod", "model"]

    @model_validator(mode="after")
    def _check(self) -> Self:
        try:
            data = base64.b64decode(self.replacement_b64, validate=True)
        except binascii.Error as error:
            raise ValueError("replacement_b64 is not valid base64") from error
        if base64.b64encode(data).decode() != self.replacement_b64:
            raise ValueError("replacement_b64 is not canonical base64")
        if self.start_byte == self.end_byte and not data:
            raise ValueError("the edit does nothing")
        return self

    @property
    def replacement(self) -> bytes:
        return base64.b64decode(self.replacement_b64)


def encode_replacement(data: bytes) -> str:
    return base64.b64encode(data).decode()


class Abstention(Contract):
    site_id: SiteId
    code: AbstentionCode
    detail: Detail


# --- Verification ---

CheckName = Literal[
    "edits_apply",
    "allowed_paths",
    "edit_windows",
    "forbidden_content",
    "secrets",
    "parses",
    "idempotent",
    "old_usage_gone",
    "new_contract",
    "types_delta",
    "tests_baseline",
    "tests_after",
    "changed_lines_executed",
    "sites_resolved",
]
CHECK_NAMES: Final[tuple[CheckName, ...]] = get_args(CheckName)
# These need no test run and no luck: anything but `passed` rejects the patch.
MUST_PASS_CHECKS: Final[tuple[CheckName, ...]] = CHECK_NAMES[:8]
# A failure of any of these means no pull request.
NO_PR_CHECKS: Final[tuple[CheckName, ...]] = (*CHECK_NAMES[:10], "tests_after")

CheckStatus = Literal["passed", "failed", "inconclusive", "not_run"]


class Check(Contract):
    name: CheckName
    status: CheckStatus
    # Evidence for `passed`, the finding for `failed`, the reason for the other two. Never empty.
    detail: Detail
    command: Annotated[str, StringConstraints(min_length=1, max_length=2000)] | None = None
    duration_ms: Count | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (
            self.status == "passed"
            and self.name in ("tests_baseline", "tests_after")
            and self.command is None
        ):
            raise ValueError("a passed test check needs the command that was run")
        return self


class CaseResult(Contract):
    name: ShortText
    status: Literal["passed", "failed", "skipped"]


class ExecutedLines(Contract):
    path: RelPath
    lines: tuple[Annotated[int, Field(ge=1)], ...]


class SuiteResult(Contract):
    """One test run, recorded by our harness and never by the tests themselves."""

    command: Annotated[str, StringConstraints(min_length=1, max_length=2000)]
    exit_code: int | None  # null when killed
    timed_out: bool = False
    duration_ms: Count
    cases: tuple[CaseResult, ...]
    executed: tuple[ExecutedLines, ...] = ()

    @model_validator(mode="after")
    def _check(self) -> Self:
        _unique([case.name for case in self.cases], "test name")
        return self


class SuiteComparison(Contract):
    before: SuiteResult
    after: SuiteResult

    def broken(self) -> tuple[str, ...]:
        """Tests that passed before and do not pass now, including tests that disappeared."""
        now = {case.name for case in self.after.cases if case.status == "passed"}
        return tuple(
            case.name for case in self.before.cases if case.status == "passed" and case.name not in now
        )


class SiteVerification(Contract):
    site_id: SiteId
    contract: CheckStatus
    executed: bool | None  # null when tests did not run


class VerificationLabel(StrEnum):
    VERIFIED = "verified"
    PARTLY_VERIFIED = "partly_verified"
    NOT_VERIFIED = "not_verified"
    REJECTED = "rejected"


_LABEL_RANK: Final = {
    VerificationLabel.REJECTED: 0,
    VerificationLabel.NOT_VERIFIED: 1,
    VerificationLabel.PARTLY_VERIFIED: 2,
    VerificationLabel.VERIFIED: 3,
}


def ceiling_label(
    checks: Sequence[Check],
    sites: Sequence[SiteVerification],
    languages: Sequence[Language],
    has_model_edits: bool,
) -> VerificationLabel:
    """The best label the ledger allows (section 4.6). Nothing may raise it (R6)."""
    status = {check.name: check.status for check in checks}
    if any(status[name] == "failed" for name in NO_PR_CHECKS):
        return VerificationLabel.REJECTED
    if any(status[name] != "passed" for name in MUST_PASS_CHECKS):
        return VerificationLabel.REJECTED
    if status["tests_after"] != "passed":
        return VerificationLabel.NOT_VERIFIED
    applicable = [name for name in CHECK_NAMES if name != "types_delta" or "typescript" in languages]
    all_passed = all(status[name] == "passed" for name in applicable)
    all_sites = bool(sites) and all(site.executed and site.contract == "passed" for site in sites)
    if all_passed and all_sites and not has_model_edits:
        return VerificationLabel.VERIFIED
    return VerificationLabel.PARTLY_VERIFIED


class VerificationReport(Contract):
    snapshot_id: SnapshotId  # the snapshot before the edits
    patch_id: Sha256  # compute_patch_id(patch)
    languages: tuple[Language, ...] = Field(min_length=1)  # of the edited files
    has_model_edits: bool
    checks: tuple[Check, ...]  # all of CHECK_NAMES, in that order
    sites: tuple[SiteVerification, ...]  # one per edited site
    tests: SuiteComparison | None = None
    label: VerificationLabel

    @model_validator(mode="after")
    def _check(self) -> Self:
        if tuple(check.name for check in self.checks) != CHECK_NAMES:
            raise ValueError("checks must hold every name in CHECK_NAMES once, in order")
        _unique([site.site_id for site in self.sites], "site_id")
        status = {check.name: check.status for check in self.checks}
        if status["tests_after"] == "passed":
            if self.tests is None:
                raise ValueError("tests_after cannot pass without test results")
            before, after = self.tests.before, self.tests.after
            if self.tests.broken() or after.timed_out or len(after.cases) < len(before.cases):
                raise ValueError("tests_after cannot pass: a test broke, disappeared or timed out")
            if not any(case.status == "passed" for case in after.cases):
                raise ValueError("tests_after cannot pass with zero passing tests")
        if self.tests is None and any(site.executed is not None for site in self.sites):
            raise ValueError("executed must be null when tests did not run")
        if status["changed_lines_executed"] == "passed" and not all(site.executed for site in self.sites):
            raise ValueError("changed_lines_executed cannot pass while a site was not executed")
        if status["new_contract"] == "passed" and any(site.contract != "passed" for site in self.sites):
            raise ValueError("new_contract cannot pass while a site did not")
        if status["new_contract"] != "failed" and any(site.contract == "failed" for site in self.sites):
            raise ValueError("new_contract must fail when a site fails")
        ceiling = ceiling_label(self.checks, self.sites, self.languages, self.has_model_edits)
        if _LABEL_RANK[self.label] > _LABEL_RANK[ceiling]:
            raise ValueError(f"label {self.label} is higher than the evidence allows ({ceiling})")
        return self


# --- Review ---


class Objection(Contract):
    site_id: SiteId
    code: Literal[
        "wrong_replacement",
        "wrong_value",
        "incomplete_change",
        "unrelated_change",
        "behavior_change",
        "unsafe_code",
        "missing_null_handling",
        "other",
    ]
    detail: Detail


class ReviewResult(Contract):
    status: Literal["no_objection", "objections", "not_run"]
    objections: tuple[Objection, ...] = ()
    not_run_reason: Detail | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.status == "objections") != bool(self.objections):
            raise ValueError("objections must be listed for, and only for, status 'objections'")
        if (self.status == "not_run") != (self.not_run_reason is not None):
            raise ValueError("not_run_reason is needed for, and only for, status 'not_run'")
        return self


# --- Bundle and delivery ---

RunOutcome = Literal[
    "no_action", "pull_request", "draft_pull_request", "patch_only", "report_only", "rejected"
]


class RunBundle(Contract):
    """Everything about one finished fix attempt. Input of `publish.compose`.

    `plan` is the final plan, made again after any fixer abstained: a site is routed to a fixer exactly when
    it has an edit, and every other site has an Abstention.
    """

    run_id: RunId
    repo: Repo
    release: Release
    approvals: tuple[Approval, ...] = ()
    snapshot: Snapshot
    after: Snapshot | None = None  # null when there are no edits
    scan: ScanReport
    plan: Plan
    edits: tuple[Edit, ...] = ()
    abstentions: tuple[Abstention, ...] = ()
    patch: str = ""  # unified diff, for people; blobs come from `after`
    verification: VerificationReport | None = None
    review: ReviewResult | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        snapshot_ids = {self.snapshot.id, self.scan.snapshot_id, self.plan.snapshot_id}
        if len(snapshot_ids) != 1 or self.snapshot.repo_id != self.repo.id:
            raise ValueError("snapshot, scan, plan and repo do not belong together")
        if {self.scan.release_id, self.plan.release_id} != {self.release.id}:
            raise ValueError("scan and plan must be for this release")
        has_edits = bool(self.edits)
        if has_edits != bool(self.patch) or has_edits != (self.after is not None):
            raise ValueError("edits, patch and after come together")
        if has_edits != (self.verification is not None):
            raise ValueError("edits must have a verification report, and only edits can have one")
        self._check_sites()
        self._check_edits()
        return self

    def _check_sites(self) -> None:
        sites = {site.id for site in self.scan.sites}
        edited = {edit.site_id for edit in self.edits}
        abstained = [item.site_id for item in self.abstentions]
        _unique(abstained, "abstention site_id")
        if edited & set(abstained) or edited | set(abstained) != sites:
            raise ValueError("every site must have edits or an abstention, and never both")
        routes = {route.site_id: route.route for route in self.plan.routes}
        if set(routes) != sites or {key for key, route in routes.items() if route != "report"} != edited:
            raise ValueError("the plan must route exactly the edited sites to a fixer")
        reasons = {route.site_id: route.reason for route in self.plan.routes}
        if any(reasons[item.site_id] != item.code for item in self.abstentions):
            raise ValueError("an abstention must carry the reason in the plan")
        if self.plan.pin_moves and not self.scan.complete:
            raise ValueError("a version pin moves only after a complete scan")
        if self.plan.delivery_mode == "no_action" and not self.scan.complete:
            raise ValueError("an incomplete scan can never mean no_action")

    def _check_edits(self) -> None:
        changes = {change.id: change for change in self.release.changes}
        sites = {site.id: site for site in self.scan.sites}
        if any(site.change_id not in changes for site in sites.values()):
            raise ValueError("a site points to a change outside this release")
        routes = {route.site_id: route.route for route in self.plan.routes}
        hashes = {file.path: file.sha256 for file in self.snapshot.files}
        for edit in self.edits:
            site = sites[edit.site_id]
            change = changes[site.change_id]
            if edit.path != site.path or hashes.get(edit.path) != edit.file_sha256:
                raise ValueError("an edit must be in its site's file, as it is in the snapshot")
            if edit.author != routes[site.id]:
                raise ValueError("an edit's author must match its route")
            if not any(approval.permits(change) for approval in self.approvals):
                raise ValueError("an edit needs a matching approval of its change")
            if edit.author == "codemod" and (site.confidence != "exact" or change.transform is None):
                raise ValueError("a codemod edits only exact sites of a change with a transform")
            if edit.author == "model" and (site.confidence == "possible" or not self.repo.allow_model):
                raise ValueError("a model edit needs an exact or probable site and allow_model")
            is_pin = isinstance(change.transform, SetVersionPin)
            if is_pin != (site.id in self.plan.pin_moves):
                raise ValueError("plan.pin_moves must list exactly the edited pin sites")
        report = self.verification
        if report is None:
            return
        if report.snapshot_id != self.snapshot.id or report.patch_id != compute_patch_id(self.patch):
            raise ValueError("the verification report is for another patch")
        if {item.site_id for item in report.sites} != {edit.site_id for edit in self.edits}:
            raise ValueError("the verification report must cover exactly the edited sites")
        if report.has_model_edits != any(edit.author == "model" for edit in self.edits):
            raise ValueError("has_model_edits does not match the edits")
        resolved = next(check for check in report.checks if check.name == "sites_resolved")
        if resolved.status == "passed" and self.abstentions:
            raise ValueError("sites_resolved cannot pass with an abstention")


def decide_outcome(bundle: RunBundle) -> RunOutcome:
    """The table in section 4.8. The pipeline and `publish.compose` both use this one."""
    if bundle.plan.delivery_mode == "no_action":
        return "no_action"
    if bundle.verification is None:
        return "report_only"
    label = bundle.verification.label
    if label == VerificationLabel.REJECTED:
        return "rejected"
    if bundle.review is not None and bundle.review.status == "objections":
        return "report_only"
    if bundle.plan.delivery_mode == "patch_only":
        return "patch_only"
    if label == VerificationLabel.VERIFIED:
        return "pull_request"
    if label == VerificationLabel.PARTLY_VERIFIED or bundle.repo.allow_unverified_draft:
        return "draft_pull_request"
    return "patch_only"


class FileChange(Contract):
    path: RelPath
    mode: Literal["100644", "100755"]
    before_sha256: Sha256
    after_sha256: Sha256  # new content, in the artifact store


class PullRequestDraft(Contract):
    change_key: Sha256
    repo_id: RepoId
    branch: Annotated[str, StringConstraints(pattern=r"^sma/[0-9a-f]{16}$")]
    base_branch: ShortText
    base_sha: GitSha | None  # null for a repository that is not on GitHub
    title: Annotated[str, StringConstraints(min_length=1, max_length=200, pattern=r"^[^\r\n]+$")]
    body: Annotated[str, StringConstraints(min_length=1, max_length=60_000)]
    is_draft: bool
    patch: Annotated[str, StringConstraints(min_length=1)]
    files: tuple[FileChange, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.branch != branch_for(self.change_key):
            raise ValueError("branch does not match change_key")
        if marker_for(self.change_key) not in self.body:
            raise ValueError("body must contain the change_key marker")
        _unique([file.path for file in self.files], "file path")
        return self


class DeliveryTarget(Contract):
    mode: Literal["dry_run", "github"]
    repo: Repo
    out_dir: Annotated[str, StringConstraints(min_length=1)] | None = (
        None  # dry_run writes its three files here
    )

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.mode == "github" and not self.repo.allow_publish:
            raise ValueError("the repository does not allow publishing")
        if (self.mode == "dry_run") != (self.out_dir is not None):
            raise ValueError("out_dir is needed for, and only for, dry_run")
        return self


class Delivery(Contract):
    change_key: Sha256
    mode: Literal["dry_run", "github"]
    # A dry run stays `planned`: nothing was sent.
    state: Literal["planned", "branch_pushed", "open", "merged", "closed_by_human", "blocked"]
    url: Annotated[str, StringConstraints(pattern=r"^https://github\.com/[^\s<>\"]+$")] | None = None
    detail: Detail | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.mode == "dry_run" and (self.url is not None or self.state not in ("planned", "blocked")):
            raise ValueError("a dry run has no URL and is only planned or blocked")
        if self.state in ("open", "merged", "closed_by_human") and self.url is None:
            raise ValueError(f"state {self.state!r} needs a URL")
        if self.state == "blocked" and self.detail is None:
            raise ValueError("a blocked delivery needs a reason")
        return self


# --- Injected services ---


class Budget(Protocol):
    """Hard spending cap of one run. Safe to use from one thread."""

    @property
    def remaining_micro_usd(self) -> int: ...

    def reserve(self, worst_case_micro_usd: int) -> str:
        """Hold money before a model call and return a reservation ID. Raises errors.BudgetExceeded."""
        ...

    def settle(self, reservation_id: str, actual_micro_usd: int) -> None:
        """Replace the hold with the real cost. If the cost is unknown, settle the full reserved amount."""
        ...


class TestRunner(Protocol):
    """Runs a repository's tests. v1 ships only the fixture runner, which is not a security boundary."""

    __test__: ClassVar[bool] = False  # not a pytest class

    @property
    def is_security_boundary(self) -> bool:
        """False: the runner must refuse any snapshot that is not one of our own fixtures (by tree hash)."""
        ...

    def run(self, snapshot: Snapshot, original: Snapshot, timeout_s: int = 600) -> SuiteResult:
        """Run the suite once on `snapshot`. `original` is the unedited snapshot: the fixture check uses its
        tree hash, and `snapshot` may differ from it only in the content of existing files.
        Raises errors.RunnerRefused or errors.RunnerError."""
        ...


# --- HTTP API (section 8) ---

RunStatus = Literal["queued", "running", "finished", "tool_error", "cancelled"]
StageName = Literal["snapshot", "scan", "plan", "fix", "verify", "review", "deliver"]
STAGE_NAMES: Final[tuple[StageName, ...]] = get_args(StageName)


class ErrorBody(Contract):
    code: ReasonCode
    message: Detail


class ErrorResponse(Contract):
    """Codes: not_found, invalid_request, stale_fingerprint (409), run_active (409), release_outdated
    (409), forbidden_host,
    forbidden_origin, missing_client_header, kill_switch_engaged (409), internal_error."""

    error: ErrorBody


class ModelStatus(Contract):
    available: bool
    model_id: ShortText
    detail: Detail


class PublishStatus(Contract):
    mode: Literal["dry_run", "github"]
    detail: Detail


class NetworkStatus(Contract):
    offline: bool
    files_fetched_at: UtcTime | None = None


class KillSwitchState(Contract):
    engaged: bool
    changed_at: UtcTime | None = None


class ToolStatus(Contract):
    name: ShortText
    available: bool
    version: ShortText | None = None
    detail: Detail | None = None


class StatusResponse(Contract):
    app_version: ShortText
    model: ModelStatus
    publish: PublishStatus
    test_execution: Literal["off", "fixtures"]
    network: NetworkStatus
    kill_switch: KillSwitchState
    tools: tuple[ToolStatus, ...]
    active_run_id: RunId | None = None


class KillSwitchRequest(Contract):
    engaged: bool


class EffectCount(Contract):
    effect: ContractEffect
    count: Count


class ReleaseSummary(Contract):
    id: ReleaseId
    provider: Slug
    package: ShortText
    surface: Surface
    from_version: ShortText
    to_version: ShortText
    effective_at: UtcTime | None = None
    created_at: UtcTime
    changes_total: Count
    by_effect: tuple[EffectCount, ...]
    fixable: Count  # changes with a transform
    awaiting_decision: Count  # changes with a replacement and no current decision


class DetectRequest(Contract):
    provider: Slug
    from_version: ShortText
    to_version: ShortText

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.from_version == self.to_version:
            raise ValueError("the two versions are equal")
        return self


class Detection(Contract):
    """Reply to `POST /api/releases/detect` (202). Poll `GET /api/releases` until it has finished."""

    id: DetectionId
    provider: Slug
    from_version: ShortText
    to_version: ShortText
    status: Literal["queued", "running", "finished", "failed"]
    created_at: UtcTime
    release_id: ReleaseId | None = None
    error: ErrorBody | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.status == "finished") != (self.release_id is not None):
            raise ValueError("release_id is needed for, and only for, status 'finished'")
        if (self.status == "failed") != (self.error is not None):
            raise ValueError("error is needed for, and only for, status 'failed'")
        return self


class OutdatedRelease(Contract):
    """Saved before artifacts had to prove their identity. It is kept, but has to be detected again."""

    id: ReleaseId
    provider: Slug
    package: ShortText
    from_version: ShortText
    to_version: ShortText
    created_at: UtcTime
    compared_again: bool  # a usable release has the same package, surface and versions


class ReleaseListResponse(Contract):
    releases: tuple[ReleaseSummary, ...]
    detections: tuple[Detection, ...] = ()  # not finished, or failed
    outdated: tuple[OutdatedRelease, ...] = ()  # cannot be opened, approved or run


class ChangeView(Contract):
    change: ChangeSpec
    title: ShortText
    fixability: Literal["codemod", "model", "report"]  # best possible route, before any scan
    approval: Approval | None = None  # latest decision; null once the change was edited

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.approval is not None and (
            self.approval.change_id != self.change.id or self.approval.fingerprint != self.change.fingerprint
        ):
            raise ValueError("the approval is for another version of the change")
        if (self.fixability == "codemod") != (self.change.transform is not None):
            raise ValueError("fixability 'codemod' means the change has a transform")
        return self


class ReleaseDetail(Contract):
    summary: ReleaseSummary
    from_identity: ArtifactIdentity
    to_identity: ArtifactIdentity
    crosscheck_notes: tuple[Detail, ...]
    changes: tuple[ChangeView, ...]


class DecisionRequest(Contract):
    """Reply: the updated ChangeView. A stale fingerprint is 409."""

    decision: Literal["approve", "reject"]
    fingerprint: Sha256
    confirm_replacement: bool = False  # required to approve an inferred replacement


class RepoPatch(Contract):
    """The only two settings the web API can change."""

    allow_model: bool | None = None
    allow_unverified_draft: bool | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.allow_model is None and self.allow_unverified_draft is None:
            raise ValueError("nothing to change")
        return self


class RepoView(Contract):
    repo: Repo
    detected_version: DetectedVersion | None = None  # from the latest scan
    last_run_id: RunId | None = None


class RepoListResponse(Contract):
    repos: tuple[RepoView, ...]


class RunCreateRequest(Contract):
    """Reply: RunSummary (202)."""

    repo_id: RepoId
    release_id: ReleaseId


class RunSummary(Contract):
    id: RunId
    repo_id: RepoId
    repo_name: ShortText
    release_id: ReleaseId
    provider: Slug
    package: ShortText
    from_version: ShortText
    to_version: ShortText
    status: RunStatus
    outcome: RunOutcome | None = None
    label: VerificationLabel | None = None
    created_at: UtcTime
    finished_at: UtcTime | None = None
    sites_total: Count = 0
    sites_fixed: Count = 0
    cost_micro_usd: MicroUsd = 0

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.status == "finished") != (self.outcome is not None):
            raise ValueError("outcome is set exactly when the run finished")
        if (self.status in ("queued", "running")) == (self.finished_at is not None):
            raise ValueError("finished_at is set exactly when the run has ended")
        if self.sites_fixed > self.sites_total:
            raise ValueError("more fixed sites than sites")
        return self


class RunListResponse(Contract):
    runs: tuple[RunSummary, ...]


class StageView(Contract):
    name: StageName
    status: Literal["pending", "running", "finished", "skipped", "failed"]
    started_at: UtcTime | None = None
    finished_at: UtcTime | None = None
    detail: Detail | None = None
    artifact_sha256: Sha256 | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.status in ("failed", "skipped") and self.detail is None:
            raise ValueError(f"a {self.status} stage needs a reason")
        return self


class SiteView(Contract):
    site: CallSite
    change_title: ShortText
    group: Literal["fixed", "left_alone", "needs_model"]
    author: Literal["codemod", "model"] | None = None
    abstention: Abstention | None = None
    code_before: Snippet  # whole lines that cover the site and its edits
    code_after: Snippet | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        fixed = self.group == "fixed"
        if fixed != (self.author is not None) or fixed != (self.code_after is not None):
            raise ValueError("author and code_after are set exactly when the site is fixed")
        if fixed == (self.abstention is not None):
            raise ValueError("a site that is not fixed needs its abstention")
        if self.abstention is not None and self.abstention.site_id != self.site.id:
            raise ValueError("the abstention is for another site")
        needs_model = self.abstention is not None and self.abstention.code in (
            "model_not_allowed",
            "no_model_key",
        )
        if needs_model != (self.group == "needs_model"):
            raise ValueError("group 'needs_model' means the only thing missing is permission or a key")
        return self


class ModelUsage(Contract):
    calls: Count
    input_tokens: Count
    output_tokens: Count
    cost_micro_usd: MicroUsd


class RunDetail(Contract):
    run: RunSummary
    stages: tuple[StageView, ...]  # all of STAGE_NAMES, in order
    detected_version: DetectedVersion | None = None
    scan_complete: bool | None = None  # null before the scan has finished
    skipped: tuple[SkippedFile, ...] = ()
    delivery_mode: Literal["pull_request", "patch_only", "report_only", "no_action"] | None = None
    delivery_reason: Detail | None = None
    required_upgrade: Detail | None = None
    sites: tuple[SiteView, ...] = ()  # filled in once the fix stage has finished
    patch: str | None = None
    verification: VerificationReport | None = None
    review: ReviewResult | None = None
    delivery: Delivery | None = None
    model_usage: ModelUsage | None = None
    error: ErrorBody | None = None  # set exactly when status is tool_error

    @model_validator(mode="after")
    def _check(self) -> Self:
        if tuple(stage.name for stage in self.stages) != STAGE_NAMES:
            raise ValueError("stages must hold every name in STAGE_NAMES once, in order")
        if (self.run.status == "tool_error") != (self.error is not None):
            raise ValueError("error is set exactly when the run is a tool_error")
        if self.run.label != (self.verification.label if self.verification else None):
            raise ValueError("run.label must equal the verification label")
        return self


class PullRequestView(Contract):
    """`GET /api/runs/{id}/pull-request`. `body` and `patch` are plain text; never render them as HTML."""

    run_id: RunId
    # `none`: no pull request for this run. `reason` says why, and body or patch may still be shown.
    kind: Literal["pull_request", "draft_pull_request", "none"]
    dry_run: bool
    reason: Detail | None = None
    title: ShortText | None = None
    branch: ShortText | None = None
    base_branch: ShortText
    body: str | None = None
    patch: str | None = None
    delivery: Delivery | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.kind == "none":
            if self.reason is None:
                raise ValueError("a run without a pull request needs a reason")
            if self.delivery is not None or self.branch is not None:
                raise ValueError("a run without a pull request has no branch or delivery")
        elif None in (self.title, self.branch, self.body, self.patch):
            raise ValueError("a pull request needs title, branch, body and patch")
        return self


class EvalMetric(Contract):
    """`numerator / denominator`, always shown with both counts. Bounds are a 95% interval."""

    name: Literal[
        "codemod_false_edits",
        "no_op_edits",
        "abstention_recall",
        "site_precision",
        "site_recall",
        "strict_success",
        "migration_coverage",
        "test_pass_rate",
    ]
    numerator: Count
    denominator: Count
    low: Annotated[float, Field(ge=0, le=1)] | None = None
    high: Annotated[float, Field(ge=0, le=1)] | None = None
    gate: ShortText | None = None  # such as "0" or ">= 0.95"; null when the metric is only reported
    gate_passed: bool | None = None  # null when there is no gate or no data

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.numerator > self.denominator:
            raise ValueError("numerator is larger than denominator")
        if (self.low is None) != (self.high is None):
            raise ValueError("low and high come together")
        if self.low is not None and self.high is not None and self.low > self.high:
            raise ValueError("low is above high")
        if self.gate_passed is not None and (self.gate is None or self.denominator == 0):
            raise ValueError("a gate result needs a gate and data")
        return self


class EvalSystemResult(Contract):
    system: Literal["search_replace", "rules_only", "model_raw", "model_structured", "hybrid"]
    split: Literal["A", "B", "C", "D", "E"]
    solved: Count
    wrong_patch: Count
    abstained: Count
    tool_error: Count
    metrics: tuple[EvalMetric, ...]
    cost_micro_usd: MicroUsd = 0
    duration_ms: Count = 0


class EvalMiss(Contract):
    case_id: ShortText
    split: Literal["A", "B", "C", "D", "E"]
    system: Literal["search_replace", "rules_only", "model_raw", "model_structured", "hybrid"]
    kind: Literal["false_edit", "wrong_edit", "missed_site", "tool_error"]
    path: RelPath
    line: Annotated[int, Field(ge=1)]
    detail: Detail


class EvalReport(Contract):
    generated_at: UtcTime
    code_version: ShortText
    model_id: ShortText | None = None
    results: tuple[EvalSystemResult, ...]
    misses: tuple[EvalMiss, ...] = ()
    notes: tuple[Detail, ...] = ()


class EvalResponse(Contract):
    latest: EvalReport | None  # null until the benchmark has been run


def _unique(values: Iterable[Any], what: str) -> None:
    items = list(values)
    if len(items) != len(set(items)):
        raise ValueError(f"duplicate {what}")
