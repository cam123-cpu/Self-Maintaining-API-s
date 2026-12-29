"""Read-only download of a repository."""

from sma.contracts import Repo, RepoArchive
from sma.errors import DeliveryError
from sma.interfaces import artifacts
from sma.publish.credentials import READ, App, token_for
from sma.publish.github import GitHub


def fetch_archive(github: GitHub, app: App, repo: Repo) -> RepoArchive:
    owner, name = split_name(repo)
    where = {"owner": owner, "name": name}
    with token_for(github, app, repo, READ) as token:
        check_identity(github.call("get_repo", token, where), repo)
        head = github.call("get_branch", token, where | {"branch": repo.base_branch})
        sha = commit_of(head)
        data = github.tarball(token, owner, name, sha)
    return RepoArchive(sha256=artifacts().put(data), base_sha=sha)


def split_name(repo: Repo) -> tuple[str, str]:
    owner, _, name = (repo.full_name or "").partition("/")
    return owner, name


def commit_of(ref: object) -> str:
    target = ref.get("object") if isinstance(ref, dict) else None
    if not isinstance(target, dict) or target.get("type") != "commit":
        raise DeliveryError("GitHub's reply about a branch is not understood")
    return str(target.get("sha"))


def check_identity(found: object, repo: Repo) -> None:
    """A name can be given to another repository; the number cannot."""
    if not isinstance(found, dict) or found.get("id") != repo.numeric_id:
        raise DeliveryError("the name now belongs to another repository")
    if found.get("archived") or found.get("disabled") or found.get("fork"):
        raise DeliveryError("archived, disabled and forked repositories are not supported")
