"""Which snapshots may run: our own fixtures, named by the hash of their whole tree (rule R5).

After a deliberate change to a fixture, a person runs `python -m sma.verify.allowlist` from `backend/` and
reviews the new hashes. Nothing at run time adds to the list.
"""

import json
from pathlib import Path

from sma.contracts import Repo, compute_tree_sha, sha256_hex
from sma.interfaces import ArtifactStore, set_artifact_store
from sma.safety import take_snapshot

LIST_FILE = Path(__file__).with_name("fixture_hashes.json")
FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "repos"


def allowed_trees() -> frozenset[str]:
    return frozenset(json.loads(LIST_FILE.read_text(encoding="utf-8")).values())


def current_trees() -> dict[str, str]:
    """Hash every fixture on disk. Needs an artifact store."""
    folders = sorted(path for path in FIXTURES.iterdir() if path.is_dir()) if FIXTURES.is_dir() else []
    trees: dict[str, str] = {}
    for folder in folders:
        repo = Repo(id="repo_fixture", numeric_id=-1, name=folder.name, source="fixture", root=str(folder))
        trees[folder.name] = compute_tree_sha(take_snapshot(repo).files)
    return trees


class _HashOnly:
    """An artifact store that keeps nothing: only the hashes are needed."""

    def put(self, data: bytes) -> str:
        return sha256_hex(data)

    def get(self, sha256: str) -> bytes:
        raise KeyError(sha256)


def main() -> None:
    store: ArtifactStore = _HashOnly()
    set_artifact_store(store)
    trees = current_trees()
    LIST_FILE.write_text(json.dumps(trees, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(trees)} fixtures written to {LIST_FILE}")


if __name__ == "__main__":
    main()
