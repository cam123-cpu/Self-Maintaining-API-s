"""Dry-run delivery: write to disk exactly what GitHub would have received."""

import os
import tempfile
from pathlib import Path

from sma.contracts import Delivery, DeliveryTarget, PullRequestDraft
from sma.errors import DeliveryError
from sma.interfaces import StopCheck


def write_dry_run(draft: PullRequestDraft, target: DeliveryTarget, check_stop: StopCheck) -> Delivery:
    if draft.repo_id != target.repo.id or target.out_dir is None:
        raise DeliveryError("the pull request is for another repository")
    folder = Path(target.out_dir)
    for name, text in (
        ("pr.md", f"# {draft.title}\n\n{draft.body}"),
        ("pr.json", draft.model_dump_json(indent=2) + "\n"),
        ("change.patch", draft.patch),
    ):
        check_stop()
        try:
            _write(folder, name, text.encode("utf-8"))
        except OSError as error:
            raise DeliveryError(f"{name} could not be written") from error
    return Delivery(
        change_key=draft.change_key,
        mode="dry_run",
        state="planned",
        detail="Dry run. Nothing was sent to GitHub",
    )


def _write(folder: Path, name: str, data: bytes) -> None:
    """Replace the file in one step, so a reader never sees half of it."""
    folder.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=folder, prefix=name)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
        os.replace(temporary, folder / name)
    except OSError:
        Path(temporary).unlink(missing_ok=True)
        raise
