"""Turn two files into a Release: diff in a child process, merge the reviewed pack, build contracts."""

import hashlib
import tempfile
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from sma.contracts import (
    ArtifactIdentity,
    ChangeBody,
    ChangeLocation,
    ChangeSpec,
    Evidence,
    MoveResponseField,
    Release,
    RenameRequestField,
    RenameSymbol,
    Replacement,
    Surface,
    SymbolRef,
    Transform,
    compute_release_id,
    make_change,
)
from sma.detect import oasdiff
from sma.detect.catalog import Product, find_product
from sma.detect.findings import Finding
from sma.detect.isolate import run_job
from sma.detect.limits import MAX_INPUT_BYTES
from sma.errors import DetectError, InputLimitExceeded, InvalidSpec
from sma.interfaces import artifacts
from sma.packs import PROOFLESS_KINDS, Pack, PackChange, find_pack, to_pointer

_SUFFIXES: dict[str, Surface] = {
    ".json": "openapi",
    ".yaml": "openapi",
    ".yml": "openapi",
    ".whl": "python_sdk",
    ".tgz": "ts_sdk",
}
_EFFECTS = ("breaking", "conditional", "behavioral", "deprecation", "unknown", "additive")


@dataclass(frozen=True)
class _Source:
    old_sha: str
    new_sha: str
    surface: Surface
    release_id: str


# Asks whether a place exists in the old and in the new file. For an SDK: a dotted name, then the modules that
# may offer it. For a spec: method, path, direction and pointer.
_Question = tuple[str, ...]
_Answers = dict[_Question, list[bool]]


def build(provider: str, from_version: str, to_version: str, old_path: Path, new_path: Path) -> Release:
    surface = _surface(old_path)
    if _surface(new_path) != surface:
        raise InvalidSpec("the two files are of different kinds")
    product = find_product(provider, surface)
    old, new = _read(old_path), _read(new_path)
    shas = hashlib.sha256(old).hexdigest(), hashlib.sha256(new).hexdigest()
    inputs = [
        {"path": str(path.resolve()), "sha256": sha, "expected": _expected(product, version)}
        for path, sha, version in zip((old_path, new_path), shas, (from_version, to_version), strict=True)
    ]
    pack = find_pack(provider, surface, from_version, to_version)
    questions = _questions(pack)
    reply = _run(product, inputs, questions)
    old_identity, new_identity = _identities(reply)
    release_id = compute_release_id(provider, product.package, surface, old_identity, new_identity)
    source = _Source(*shas, surface, release_id)
    findings = [Finding(**item) for item in reply["findings"]]
    notes = [*reply["notes"], *_ignored_note(reply["ignored"])]
    if surface == "openapi":
        check = _cross_check(old, new, old_path.suffix, findings)
        findings += check.missed
        notes.append(check.note)
    answers = dict(zip(questions, reply["probes"], strict=True))
    changes, pack_notes = _merge(source, pack, findings, answers)
    base_urls = product.base_urls or tuple(reply["servers"])
    if surface == "openapi" and not base_urls:
        raise InvalidSpec("the file names no https server, and the catalog has no address for this API")
    try:
        release = Release(
            id=release_id,
            provider=provider,
            package=product.package,
            surface=surface,
            from_version=from_version,
            to_version=to_version,
            from_sha=source.old_sha,
            to_sha=source.new_sha,
            from_identity=old_identity,
            to_identity=new_identity,
            base_urls=base_urls if surface == "openapi" else (),
            effective_at=pack.effective_at if pack else None,
            crosscheck_notes=tuple([*notes, *pack_notes]),
            changes=tuple(sorted(changes, key=_order)),
        )
    except ValidationError as error:
        raise DetectError("the versions or changes do not form a valid release") from error
    for data in (old, new):
        artifacts().put(data)
    return release


_oasdiff_command = oasdiff.installed_command


def _cross_check(old: bytes, new: bytes, suffix: str, findings: Sequence[Finding]) -> oasdiff.CrossCheck:
    """oasdiff gets a private copy of the checked bytes. The caller's files may have changed since."""
    with tempfile.TemporaryDirectory(prefix="sma-oasdiff-", ignore_cleanup_errors=True) as folder:
        paths = [Path(folder, f"{age}{suffix}") for age in ("old", "new")]
        for path, data in zip(paths, (old, new), strict=True):
            path.write_bytes(data)
        return oasdiff.cross_check(paths[0], paths[1], findings, _oasdiff_command())


def _surface(path: Path) -> Surface:
    try:
        return _SUFFIXES[path.suffix.lower()]
    except KeyError:
        raise InvalidSpec("expected a .json, .yaml, .whl or .tgz file") from None


def _read(path: Path) -> bytes:
    try:
        with path.open("rb") as file:
            data = file.read(MAX_INPUT_BYTES + 1)
    except OSError as error:
        raise DetectError("an input file cannot be read") from error
    if len(data) > MAX_INPUT_BYTES:
        raise InputLimitExceeded(f"a file is larger than {MAX_INPUT_BYTES} bytes")
    return data


def _expected(product: Product, version: str) -> dict[str, Any]:
    """What the child process holds a file against. Everything here comes from the catalog or the request."""
    return {
        "identity": product.identity,
        "name": product.package,
        "version": version,
        "title": product.title,
        "base_urls": product.base_urls,
        "pins": product.pins(version),
        "excerpts": [item.sha256 for item in product.excerpts],
    }


def _identities(reply: dict[str, Any]) -> list[ArtifactIdentity]:
    try:
        return [ArtifactIdentity.model_validate(item) for item in reply["identities"]]
    except ValidationError as error:
        raise DetectError("the name or version of a file cannot be handled") from error


def _run(
    product: Product, inputs: Sequence[dict[str, Any]], questions: Sequence[_Question]
) -> dict[str, Any]:
    # A killed child may hold files open for a moment, and that must not hide the real error.
    with tempfile.TemporaryDirectory(prefix="sma-detect-", ignore_cleanup_errors=True) as work_dir:
        return run_job(
            {
                "kind": product.surface,
                "old": inputs[0],
                "new": inputs[1],
                "import_name": product.import_name,
                "probes": questions,
                "work_dir": work_dir,
            }
        )


def _ignored_note(ignored: dict[str, int]) -> list[str]:
    if not ignored:
        return []
    listed = ", ".join(f"{what}: {count}" for what, count in sorted(ignored.items()))
    return [f"Not listed, because they cannot break an existing caller: {listed}"]


# --- Merging the reviewed pack ---


def _questions(pack: Pack | None) -> list[_Question]:
    found = [ask(entry) for entry in (pack.changes if pack else ()) for ask in (_old_name, _target)]
    return list(dict.fromkeys(question for question in found if question is not None))


def _old_name(entry: PackChange) -> _Question | None:
    symbol = entry.location.symbol
    return None if symbol is None else (symbol.name, *_modules(symbol))


def _target(entry: PackChange) -> _Question | None:
    """Where the transform's new name has to be. Other transforms name nothing that can be looked up."""
    where, transform = entry.location, entry.transform
    if isinstance(transform, RenameSymbol) and where.symbol is not None:
        parent, dot, _ = where.symbol.name.rpartition(".")
        return (f"{parent}{dot}{transform.new_name}", *_modules(where.symbol))
    if isinstance(transform, RenameRequestField):
        target = to_pointer((*transform.container, transform.new_name))
    elif isinstance(transform, MoveResponseField):
        target = to_pointer((*transform.container, *transform.to_path))
    else:
        return None
    return (where.method or "", where.path or "", where.direction or "", target)


def _modules(symbol: SymbolRef) -> list[str]:
    """The declaring module, and modules that offer the symbol under its own name."""
    offered = [
        module for module, _, tail in (path.partition(":") for path in symbol.access) if tail == symbol.name
    ]
    return list(dict.fromkeys([symbol.module, *offered]))


def _merge(
    source: _Source,
    pack: Pack | None,
    findings: list[Finding],
    answers: _Answers,
) -> tuple[list[ChangeSpec], list[str]]:
    left = list(findings)
    changes, notes = [], []
    if pack is None:
        notes.append("There is no reviewed change pack for these two versions")
        return [_from_finding(source, item) for item in left], notes
    for entry in pack.changes:
        proof = _proof(source, entry, left)
        problem = _problem(source, entry, proof, answers)
        if problem is not None:
            notes.append(f"Reviewed entry not used, {problem}: {_title(entry)}")
            continue
        left = [item for item in left if item not in proof]
        works_on = _checked_works_on(entry, answers)
        if works_on != entry.works_on:
            notes.append(
                f"The replacement is not in the old version, so it needs the new one: {_title(entry)}"
            )
        changes.append(_from_pack(source, pack, entry, proof, works_on))
    changes += [_from_finding(source, item) for item in left]
    return changes, notes


def _title(entry: PackChange) -> str:
    where = entry.location
    name = (
        where.symbol.name
        if where.symbol
        else f"{where.method or ''} {where.path or ''} {where.pointer or ''}"
    )
    return f"{entry.kind} {' '.join(name.split())}".strip()


def _proof(source: _Source, entry: PackChange, findings: Iterable[Finding]) -> list[Finding]:
    """The differences at the same place. They describe one event, whatever their kind."""
    where = entry.location
    if source.surface == "openapi":
        place = (where.method, where.path, where.pointer, where.direction)
        return [f for f in findings if (f.method, f.path, f.pointer, f.direction) == place]
    if where.symbol is None:
        return []
    symbol = (where.symbol.module, where.symbol.name)
    return [f for f in findings if f.symbol and (f.symbol["module"], f.symbol["name"]) == symbol]


def _problem(source: _Source, entry: PackChange, proof: list[Finding], answers: _Answers) -> str | None:
    if source.surface != "ts_sdk" and entry.kind not in PROOFLESS_KINDS and not proof:
        return "the two files do not show this change"
    target = _target(entry)
    if target is not None and not answers[target][1]:
        return "its replacement is not in the new version"
    old_name = _old_name(entry)
    # Types may live in another package, so without a transform a missing name only costs certainty.
    if source.surface == "ts_sdk" and entry.transform and old_name and not answers[old_name][0]:
        return "the old version does not declare this name"
    return None


def _checked_works_on(entry: PackChange, answers: _Answers) -> str:
    target = _target(entry)
    return "new_only" if target is not None and not answers[target][0] else entry.works_on


# --- Contracts ---


def _from_pack(
    source: _Source, pack: Pack, entry: PackChange, proof: list[Finding], works_on: str
) -> ChangeSpec:
    evidence = [item for finding in proof for item in _evidence(source, finding)]
    if not evidence:
        pack_sha = hashlib.sha256(pack.model_dump_json().encode()).hexdigest()
        evidence = [Evidence(source="pack", sha256=pack_sha, url=pack.source_url)]
    fields: dict[str, Any] = {
        name: getattr(entry, name) for name in PackChange.model_fields if name != "note"
    }
    first = proof[0] if proof else None
    fields["before"] = entry.before or (first and first.before)
    fields["after"] = entry.after or (first and first.after)
    fields["works_on"] = works_on
    return _make(source, fields, "diff" if proof else "reviewed_pack", evidence)


def _from_finding(source: _Source, item: Finding) -> ChangeSpec:
    fields: dict[str, Any] = {
        "kind": item.kind,
        "location": _location(item),
        "contract_effect": item.effect,
        "before": item.before,
        "after": item.after,
        "works_on": item.works_on,
    }
    if item.renamed_to is not None:
        fields["replacement"] = Replacement(target=item.renamed_to, basis="inferred")
        fields["transform"] = _inferred_transform(item)
    try:
        return _make(source, fields, "diff", _evidence(source, item))
    except DetectError:
        # The guess may not fit a transform, for example a field with a very long name.
        plain = replace(item, renamed_to=None)
        if plain == item:
            raise
        return _from_finding(source, plain)


def _location(item: Finding) -> ChangeLocation:
    try:
        symbol = SymbolRef(**item.symbol) if item.symbol else None
        return ChangeLocation.model_validate(
            {
                "method": item.method,
                "path": item.path,
                "pointer": item.pointer,
                "symbol": symbol,
                "direction": item.direction,
            }
        )
    except ValidationError as error:
        raise InvalidSpec("a path or field name in the file cannot be handled") from error


def _inferred_transform(item: Finding) -> Transform | None:
    new_name = item.renamed_to
    if new_name is None:
        return None
    try:
        if item.symbol is not None:
            return RenameSymbol(new_name=new_name)
        if item.pointer is None or not item.pointer.startswith("/"):
            return None
        parts = [part.replace("~1", "/").replace("~0", "~") for part in item.pointer[1:].split("/")]
        *container, old_name = parts
        if item.direction == "request":
            return RenameRequestField(container=tuple(container), old_name=old_name, new_name=new_name)
        return MoveResponseField(container=tuple(container), from_path=(old_name,), to_path=(new_name,))
    except ValidationError:
        return None


def _evidence(source: _Source, item: Finding) -> list[Evidence]:
    if item.pointer == "#/oasdiff":
        return [Evidence(source="oasdiff", sha256=source.new_sha, excerpt=item.before)]
    side = "spec" if source.surface == "openapi" else "sdk"
    result = [
        Evidence.model_validate(
            {"source": f"{age}_{side}", "sha256": sha, "pointer": at[:1000], "excerpt": text}
        )
        for age, sha, at, text in (
            ("old", source.old_sha, item.old_at, item.before),
            ("new", source.new_sha, item.new_at, item.after),
        )
        if at is not None
    ]
    return result or [Evidence.model_validate({"source": f"new_{side}", "sha256": source.new_sha})]


def _make(source: _Source, fields: dict[str, Any], basis: str, evidence: list[Evidence]) -> ChangeSpec:
    try:
        return make_change(
            ChangeBody.model_validate(
                {
                    **fields,
                    "release_id": source.release_id,
                    "surface": source.surface,
                    "basis": basis,
                    "evidence": evidence,
                }
            )
        )
    except ValidationError as error:
        raise DetectError("a difference cannot be described as a change") from error


def _order(change: ChangeSpec) -> tuple[Any, ...]:
    where = change.location
    symbol = (where.symbol.module, where.symbol.name) if where.symbol else ("", "")
    fixable = change.transform is None
    place = (where.path or "", where.method or "", where.pointer or "", *symbol)
    return (fixable, _EFFECTS.index(change.contract_effect), *place, change.kind)
