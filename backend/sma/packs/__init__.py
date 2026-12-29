"""Reviewed change packs: hand-written, source-linked statements about one release.

A pack supplies the replacement. The diff supplies the proof that something changed: an entry that the two
files do not confirm is dropped by `detect`, except for entries that no file can show (`PROOFLESS_KINDS`).
"""

from functools import cache
from pathlib import Path
from typing import Final, Literal, Self

from pydantic import Field, model_validator

from sma.contracts import (
    ChangeKind,
    ChangeLocation,
    Contract,
    ContractEffect,
    HttpsUrl,
    MoveResponseField,
    RenameRequestField,
    Replacement,
    ShortText,
    Slug,
    Snippet,
    Surface,
    Transform,
    UtcTime,
)

PACK_DIR = Path(__file__).parent
PROOFLESS_KINDS: Final = frozenset({"server.changed", "behavior.changed"})


class PackChange(Contract):
    kind: ChangeKind
    location: ChangeLocation
    contract_effect: ContractEffect
    replacement: Replacement | None = None
    transform: Transform | None = None
    works_on: Literal["both", "new_only"]
    before: Snippet | None = None  # replaces the text from the diff
    after: Snippet | None = None
    note: ShortText | None = None  # for reviewers; not shown to users

    @model_validator(mode="after")
    def _check(self) -> Self:
        transform = self.transform
        if isinstance(transform, RenameRequestField):
            self._check_pointer((*transform.container, transform.old_name))
        elif isinstance(transform, MoveResponseField):
            self._check_pointer((*transform.container, *transform.from_path))
        return self

    def _check_pointer(self, parts: tuple[str, ...]) -> None:
        if self.location.pointer != to_pointer(parts):
            raise ValueError("the transform and location.pointer name different fields")


class Pack(Contract):
    provider: Slug
    package: ShortText
    surface: Surface
    from_version: ShortText
    to_version: ShortText
    effective_at: UtcTime | None = None
    source_url: HttpsUrl
    changes: tuple[PackChange, ...] = Field(min_length=1)


def to_pointer(parts: tuple[str, ...]) -> str:
    return "".join(f"/{part.replace('~', '~0').replace('/', '~1')}" for part in parts)


@cache
def all_packs() -> tuple[Pack, ...]:
    return tuple(Pack.model_validate_json(path.read_bytes()) for path in sorted(PACK_DIR.glob("*.json")))


def find_pack(provider: str, surface: str, from_version: str, to_version: str) -> Pack | None:
    """Only the exact pair of versions: a statement about one release says nothing about another."""
    wanted = (provider, surface, from_version, to_version)
    for pack in all_packs():
        if (pack.provider, pack.surface, pack.from_version, pack.to_version) == wanted:
            return pack
    return None
