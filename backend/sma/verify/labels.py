"""The label is computed from the ledger. The rules live in `contracts.ceiling_label` and nowhere else."""

from collections.abc import Sequence

from sma.contracts import (
    Check,
    Edit,
    Language,
    SiteVerification,
    VerificationLabel,
    ceiling_label,
)
from sma.safety.paths import SCRIPT_SUFFIXES


def languages_of(edits: Sequence[Edit]) -> tuple[Language, ...]:
    """By file name, as in docs/TSWORKER_PROTOCOL.md, so that a rejected patch has a language too."""
    return tuple(sorted({_language(edit.path) for edit in edits}))


def _language(path: str) -> Language:
    if path.endswith((".js", ".jsx", ".mjs", ".cjs")):
        return "javascript"
    return "typescript" if path.endswith(SCRIPT_SUFFIXES) else "python"


def label_for(
    checks: Sequence[Check],
    sites: Sequence[SiteVerification],
    languages: Sequence[Language],
    edits: Sequence[Edit],
) -> VerificationLabel:
    return ceiling_label(checks, sites, languages, any(edit.author == "model" for edit in edits))
