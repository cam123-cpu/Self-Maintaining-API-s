"""The only module that can change anything on GitHub. It never calls a model and has no way to merge."""

from sma.config import Settings, get_settings
from sma.contracts import Delivery, DeliveryTarget, PullRequestDraft, Repo, RepoArchive
from sma.errors import PublishDisabled
from sma.interfaces import StopCheck
from sma.publish.compose import compose
from sma.publish.credentials import App
from sma.publish.delivery import deliver_to_github
from sma.publish.dry_run import write_dry_run
from sma.publish.github import GitHub
from sma.publish.source import fetch_archive

__all__ = ["compose", "deliver", "download_archive"]


def deliver(draft: PullRequestDraft, target: DeliveryTarget, check_stop: StopCheck) -> Delivery:
    if target.mode == "dry_run":
        return write_dry_run(draft, target, check_stop)
    settings = get_settings()
    if settings.publish != "github":
        raise PublishDisabled("SMA_PUBLISH is not set to github")
    if not target.repo.allow_publish:
        raise PublishDisabled("publishing is off for this repository")
    app = _app_for(target.repo, settings)
    with GitHub() as github:
        return deliver_to_github(github, app, draft, target.repo, check_stop)


def download_archive(repo: Repo) -> RepoArchive:
    app = _app_for(repo, get_settings())
    with GitHub() as github:
        return fetch_archive(github, app, repo)


def _app_for(repo: Repo, settings: Settings) -> App:
    if repo.source != "github" or repo.full_name is None:
        raise PublishDisabled("this is not a GitHub repository")
    if settings.offline:
        raise PublishDisabled("SMA_OFFLINE is on")
    if repo.full_name.lower() not in settings.github_allowlist:
        raise PublishDisabled("the repository is not on SMA_GITHUB_ALLOWLIST")
    if (
        settings.github_app_id is None
        or settings.github_installation_id is None
        or settings.github_private_key_file is None
    ):
        raise PublishDisabled("GitHub App credentials are not set")
    return App(settings.github_app_id, settings.github_installation_id, settings.github_private_key_file)
