from pathlib import Path

import make_samples
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from sma import contracts as c
from sma.interfaces import artifacts
from sma.publish.credentials import App
from sma.publish.fake_github import FakeGitHub

PATH = "app/payments.py"


@pytest.fixture(scope="session")
def key_file(tmp_path_factory: pytest.TempPathFactory) -> Path:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    path = tmp_path_factory.mktemp("key") / "app-key"
    path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
    )
    return path


@pytest.fixture
def app(key_file: Path) -> App:
    return App("12345", "678", key_file)


@pytest.fixture
def repo() -> c.Repo:
    return c.Repo(
        id="repo_reports-py",
        numeric_id=700100200,
        name="reports-py",
        source="github",
        full_name="acme-snacks/reports",
        allow_publish=True,
    )


@pytest.fixture
def github(store: object) -> FakeGitHub:
    fake = FakeGitHub()
    fake.commit_files("main", {PATH: make_samples.SHOP_PY.encode(), "README.md": b"hi\n"})
    return fake


@pytest.fixture
def draft(github: FakeGitHub, repo: c.Repo) -> c.PullRequestDraft:
    bundle = make_samples.BUNDLES["verified"]
    key = c.compute_change_key(repo, bundle.release)
    old, new = (
        make_samples.SHOP_PY.encode(),
        make_samples.apply(make_samples.SHOP_PY, list(bundle.edits)).encode(),
    )
    return c.PullRequestDraft(
        change_key=key,
        repo_id=repo.id,
        branch=c.branch_for(key),
        base_branch="main",
        base_sha=github.refs["refs/heads/main"],
        title="Update acmepay-api usage for 2026-10-01",
        body="Body\n" + c.marker_for(key),
        is_draft=False,
        patch=bundle.patch,
        files=(
            c.FileChange(
                path=PATH,
                mode="100644",
                before_sha256=artifacts().put(old),
                after_sha256=artifacts().put(new),
            ),
        ),
    )
