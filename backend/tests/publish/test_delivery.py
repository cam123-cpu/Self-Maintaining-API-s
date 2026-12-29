"""One branch and one pull request, whatever goes wrong."""

import json
from collections.abc import Callable
from pathlib import Path

import httpx2
import jwt
import make_samples
import pytest

from sma import contracts as c
from sma import publish
from sma.config import Settings
from sma.errors import (
    BaseBranchMoved,
    DeliveryError,
    KillSwitchEngaged,
    PublishDisabled,
    RateLimited,
)
from sma.interfaces import artifacts
from sma.publish import delivery
from sma.publish.credentials import App
from sma.publish.delivery import PartlySent, deliver_to_github
from sma.publish.fake_github import WRITES, FakeGitHub
from sma.publish.github import GitHub

MAIN, PATH = "refs/heads/main", "app/payments.py"
Send = Callable[..., c.Delivery]


@pytest.fixture
def send(github: FakeGitHub, app: App, repo: c.Repo, draft: c.PullRequestDraft) -> Send:
    def run(
        change: c.PullRequestDraft = draft,
        check_stop: Callable[[], None] = lambda: None,
        target: c.Repo = repo,
    ) -> c.Delivery:
        with GitHub(github.transport()) as client:
            return deliver_to_github(client, app, change, target, check_stop, pause=lambda seconds: None)

    return run


def assert_one_of_each(github: FakeGitHub, draft: c.PullRequestDraft) -> None:
    assert sorted(github.branches()) == ["main", draft.branch]
    assert len(github.pulls) == 1
    assert github.active_tokens == 0, "a token was not revoked"


def test_first_delivery(github: FakeGitHub, draft: c.PullRequestDraft, send: Send) -> None:
    main = github.refs[MAIN]
    result = send()
    assert (result.state, result.url) == ("open", "https://github.com/acme-snacks/reports/pull/1")
    assert_one_of_each(github, draft)
    assert github.refs[MAIN] == main
    commit = github.commits[github.refs[f"refs/heads/{draft.branch}"]]
    assert commit.parents == [main]
    files = {path: github.blobs[sha] for path, (_, sha) in github.trees[commit.tree].items()}
    assert files == {PATH: artifacts().get(draft.files[0].after_sha256), "README.md": b"hi\n"}
    pull = github.pulls[0]
    assert (pull["title"], pull["body"], pull["base"], pull["draft"]) == (
        draft.title,
        draft.body,
        "main",
        False,
    )
    writes = [name for name in github.log if name in WRITES]
    assert writes == ["create_blob", "create_tree", "create_commit", "create_ref", "create_pull"]


def test_token_is_narrow_and_kept_out_of_urls(github: FakeGitHub, repo: c.Repo, send: Send) -> None:
    send()
    assert github.tokens == [
        {"repository_ids": [repo.numeric_id], "permissions": {"contents": "write", "pull_requests": "write"}}
    ]
    assert all("fake-installation-token" not in str(request.url) for request in github.requests)
    assert github.log[0] == "mint_token" and github.log[-1] == "revoke_token"


def test_signature_of_the_app(github: FakeGitHub, app: App, send: Send) -> None:
    send()
    signed = github.requests[0].headers["authorization"].removeprefix("Bearer ")
    claims = jwt.decode(signed, options={"verify_signature": False})
    assert claims["iss"] == "12345" and 0 < claims["exp"] - claims["iat"] <= 600
    assert str(app.key_file) not in repr(app)


@pytest.mark.parametrize("route", WRITES)
@pytest.mark.parametrize("when", ["before", "after"])
def test_failure_around_every_write(
    github: FakeGitHub, draft: c.PullRequestDraft, send: Send, route: str, when: str
) -> None:
    github.faults = {route: when}
    try:
        result = send()
    except DeliveryError:
        assert github.active_tokens == 0
        result = send()
    assert github.faults == {}, "the fault never happened"
    assert result.state == "open"
    assert_one_of_each(github, draft)
    assert send().state == "open"
    assert_one_of_each(github, draft)


@pytest.mark.parametrize("when", ["before", "after"])
def test_every_write_fails_once_in_a_row(
    github: FakeGitHub, draft: c.PullRequestDraft, send: Send, when: str
) -> None:
    github.faults = dict.fromkeys(WRITES, when)
    for _ in range(len(WRITES) + 1):
        try:
            result = send()
            break
        except DeliveryError:
            continue
    assert result.state == "open" and github.faults == {}
    assert_one_of_each(github, draft)


@pytest.mark.parametrize("step", range(1, 6))
def test_two_workers_at_once(github: FakeGitHub, draft: c.PullRequestDraft, send: Send, step: int) -> None:
    """A second delivery runs to its end just before the n-th write of the first."""
    calls = 0
    inner: list[c.Delivery] = []

    def other_worker() -> None:
        nonlocal calls
        calls += 1
        if calls == step:
            inner.append(send())

    result = send(check_stop=other_worker)
    assert inner and inner[0].state == result.state == "open"
    assert result.url == inner[0].url
    assert_one_of_each(github, draft)


def test_stop_is_checked_before_every_write(
    github: FakeGitHub, draft: c.PullRequestDraft, send: Send
) -> None:
    checks = 0

    def count() -> None:
        nonlocal checks
        checks += 1

    send(check_stop=count)
    assert checks == len(WRITES)


@pytest.mark.parametrize("step", range(1, 6))
def test_kill_switch_stops_at_once(
    github: FakeGitHub, draft: c.PullRequestDraft, send: Send, step: int
) -> None:
    calls = 0

    def stop() -> None:
        nonlocal calls
        calls += 1
        if calls == step:
            raise KillSwitchEngaged("stop")

    with pytest.raises(KillSwitchEngaged):
        send(check_stop=stop)
    assert len([name for name in github.log if name in WRITES]) == step - 1
    assert github.pulls == [] and github.active_tokens == 0
    assert send().state == "open"
    assert_one_of_each(github, draft)


def test_look_up_without_writing(github: FakeGitHub, draft: c.PullRequestDraft, send: Send) -> None:
    def refuse() -> None:
        raise KillSwitchEngaged("no writes")

    with pytest.raises(KillSwitchEngaged):
        send(check_stop=refuse)
    send()
    github.log.clear()
    assert send(check_stop=refuse).state == "open"
    github.pulls[0]["state"] = "closed"
    assert send(check_stop=refuse).state == "closed_by_human"
    assert not set(github.log) & set(WRITES)


# --- People ---


def test_closed_by_a_person_stays_closed(github: FakeGitHub, draft: c.PullRequestDraft, send: Send) -> None:
    send()
    github.pulls[0]["state"] = "closed"
    del github.refs[f"refs/heads/{draft.branch}"]
    github.log.clear()
    result = send()
    assert result.state == "closed_by_human" and result.url
    assert not set(github.log) & set(WRITES)


def test_merged_is_final(github: FakeGitHub, send: Send) -> None:
    send()
    github.pulls[0] |= {"state": "closed", "merged_at": "2026-12-28T00:00:00Z"}
    assert send().state == "merged"
    assert len(github.pulls) == 1


def test_push_by_a_person_to_our_open_pull(github: FakeGitHub, draft: c.PullRequestDraft, send: Send) -> None:
    send()
    theirs = github.commit_files(draft.branch, {PATH: b"mine\n"})
    result = send()
    assert result.state == "blocked" and result.url and result.detail
    assert github.refs[f"refs/heads/{draft.branch}"] == theirs


def test_amended_commit_that_keeps_our_message(
    github: FakeGitHub, draft: c.PullRequestDraft, send: Send
) -> None:
    send()
    ref = f"refs/heads/{draft.branch}"
    message = github.commits[github.refs[ref]].message
    github.refs[ref] = github.refs[MAIN]
    github.commit_files(draft.branch, {PATH: b"mine\n"}, message)
    assert send().state == "blocked"


def test_branch_with_our_name_from_somebody_else(
    github: FakeGitHub, draft: c.PullRequestDraft, send: Send
) -> None:
    github.refs[f"refs/heads/{draft.branch}"] = github.refs[MAIN]
    theirs = github.commit_files(draft.branch, {PATH: b"mine\n"})
    result = send()
    assert result.state == "blocked" and github.pulls == []
    assert github.refs[f"refs/heads/{draft.branch}"] == theirs


def test_pull_request_from_a_fork_with_our_branch_name(
    github: FakeGitHub, draft: c.PullRequestDraft, send: Send
) -> None:
    github.refs["refs/heads/x"] = github.refs[MAIN]
    fork = github.pull("x", draft=False)
    fork["head"] |= {"ref": draft.branch, "repo": {"id": 999}}
    github.pulls.append(fork)
    assert send().url == "https://github.com/acme-snacks/reports/pull/2"


def test_only_one_open_pull_request_per_repository(
    github: FakeGitHub, draft: c.PullRequestDraft, send: Send
) -> None:
    github.refs["refs/heads/sma/" + "f" * 16] = github.refs[MAIN]
    github.pulls.append(github.pull("sma/" + "f" * 16, draft=False))
    result = send()
    assert result.state == "blocked" and "still open" in (result.detail or "")
    assert draft.branch not in github.branches()
    github.pulls[0]["state"] = "closed"
    assert send().state == "open"


# --- The repository changed ---


def test_base_branch_moved(github: FakeGitHub, draft: c.PullRequestDraft, send: Send) -> None:
    github.commit_files("main", {"new.py": b""})
    with pytest.raises(BaseBranchMoved):
        send()
    assert github.branches() == ["main"] and not set(github.log) & set(WRITES)


def test_left_over_branch_from_an_older_base(
    github: FakeGitHub, draft: c.PullRequestDraft, send: Send
) -> None:
    github.faults = {"create_pull": "before"}
    with pytest.raises(DeliveryError):
        send()
    head = github.commit_files("main", {"new.py": b""})
    result = send(draft.model_copy(update={"base_sha": head}))
    assert result.state == "blocked" and "Delete it" in (result.detail or "")


def test_another_repository_took_the_name(github: FakeGitHub, send: Send) -> None:
    github.repo_id = 5
    with pytest.raises(DeliveryError, match="another repository"):
        send()
    assert not set(github.log) & set(WRITES) and github.active_tokens == 0


@pytest.mark.parametrize("flag", ["archived", "disabled", "fork"])
def test_unsupported_repositories(github: FakeGitHub, repo: c.Repo, send: Send, flag: str) -> None:
    github.replies = {"get_repo": httpx2.Response(200, json={"id": repo.numeric_id, flag: True})}
    with pytest.raises(DeliveryError, match="not supported"):
        send()


# --- Limits and rules of the repository ---


def test_draft_is_sent_as_draft(github: FakeGitHub, draft: c.PullRequestDraft, send: Send) -> None:
    send(draft.model_copy(update={"is_draft": True}))
    assert github.pulls[0]["draft"] is True


def test_plan_without_drafts_never_gets_a_normal_pull_request(
    github: FakeGitHub, draft: c.PullRequestDraft, send: Send
) -> None:
    github.supports_drafts = False
    result = send(draft.model_copy(update={"is_draft": True}))
    assert result.state == "blocked" and draft.branch in (result.detail or "")
    assert github.pulls == []


def test_branch_creation_rule(github: FakeGitHub, send: Send) -> None:
    github.rules = ["creation"]
    assert send().state == "blocked"
    assert not set(github.log) & set(WRITES)


def test_unsigned_commit_where_signatures_are_needed(github: FakeGitHub, send: Send) -> None:
    github.signs_commits = False
    github.rules = ["required_signatures"]
    assert send().state == "blocked" and github.branches() == ["main"]
    github.rules = []
    assert send().state == "open"


@pytest.mark.parametrize("route", WRITES)
def test_rate_limit_is_passed_on_and_can_be_resumed(
    github: FakeGitHub, draft: c.PullRequestDraft, send: Send, route: str
) -> None:
    github.replies = {
        route: httpx2.Response(403, headers={"retry-after": "30"}, json={"message": "slow down"})
    }
    with pytest.raises(RateLimited) as caught:
        send()
    assert caught.value.retry_after_s == 30 and github.active_tokens == 0
    assert send().state == "open"
    assert_one_of_each(github, draft)


def test_rejected_ref_is_an_error_not_a_loop(github: FakeGitHub, send: Send) -> None:
    github.replies = {
        "create_ref": httpx2.Response(422, json={"message": "Repository rule violations found"})
    }
    with pytest.raises(DeliveryError, match="rule violations"):
        send()
    assert github.log.count("create_ref") == 1 and github.pulls == []


def test_token_with_more_rights_than_asked_is_not_used(github: FakeGitHub, send: Send) -> None:
    rights = {"contents": "write", "pull_requests": "write", "workflows": "write"}
    github.replies = {"mint_token": httpx2.Response(201, json={"token": "t", "permissions": rights})}
    with pytest.raises(DeliveryError, match="other permissions"):
        send()
    assert github.log == ["mint_token", "revoke_token"]


def test_strange_pull_request_url_is_refused(github: FakeGitHub, send: Send) -> None:
    github.replies = {"create_pull": httpx2.Response(201, json={"html_url": "https://evil.example/pull/1"})}
    with pytest.raises(DeliveryError, match="not understood"):
        send()


def test_waits_between_writes(github: FakeGitHub, app: App, repo: c.Repo, draft: c.PullRequestDraft) -> None:
    waits: list[float] = []
    with GitHub(github.transport()) as client:
        deliver_to_github(client, app, draft, repo, lambda: None, pause=waits.append)
    assert waits == [1.0] * (len(WRITES) - 1)


# --- Checks before anything is sent ---


def test_forbidden_file_is_refused_again_before_the_push(
    github: FakeGitHub, draft: c.PullRequestDraft, send: Send
) -> None:
    file = draft.files[0].model_copy(update={"path": ".github/workflows/ci.yml"})
    with pytest.raises(DeliveryError, match="never be changed"):
        send(draft.model_copy(update={"files": (file,)}))
    assert github.requests == []


def test_secret_in_the_text_is_refused_again(
    github: FakeGitHub, draft: c.PullRequestDraft, send: Send
) -> None:
    with pytest.raises(DeliveryError, match="credential"):
        send(draft.model_copy(update={"patch": "+key = 'gh" + "p_" + "a1B2c3" * 6 + "'"}))
    assert github.requests == []


def test_draft_for_another_repository_or_without_a_commit(
    github: FakeGitHub, draft: c.PullRequestDraft, repo: c.Repo, send: Send
) -> None:
    for change in ({"repo_id": "repo_other"}, {"base_branch": "dev"}, {"base_sha": None}):
        with pytest.raises(DeliveryError):
            send(draft.model_copy(update=change))
    assert github.requests == []


# --- The two public functions ---


@pytest.fixture
def settings(key_file: Path, repo: c.Repo) -> Settings:
    return Settings(
        publish="github",
        github_app_id="12345",
        github_installation_id="678",
        github_private_key_file=key_file,
        github_allowlist=frozenset({"acme-snacks/reports"}),
    )


@pytest.fixture
def wired(github: FakeGitHub, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    monkeypatch.setattr(publish, "GitHub", lambda: GitHub(github.transport()))
    monkeypatch.setattr("sma.publish.delivery.SECONDS_BETWEEN_WRITES", 0.0)
    monkeypatch.setattr(publish, "get_settings", lambda: settings)
    return lambda **changes: monkeypatch.setattr(
        publish, "get_settings", lambda: Settings(**(vars(settings) | changes))
    )


def test_deliver_with_all_switches_on(
    github: FakeGitHub, draft: c.PullRequestDraft, repo: c.Repo, wired: Callable[..., None]
) -> None:
    target = c.DeliveryTarget(mode="github", repo=repo)
    assert publish.deliver(draft, target, lambda: None).state == "open"


@pytest.mark.parametrize(
    "changes",
    [
        {"publish": "dry_run"},
        {"offline": True},
        {"github_allowlist": frozenset()},
        {"github_allowlist": frozenset({"acme-snacks/other"})},
        {"github_app_id": None},
        {"github_installation_id": None},
        {"github_private_key_file": None},
    ],
)
def test_each_switch_alone_stops_publishing(
    github: FakeGitHub, draft: c.PullRequestDraft, repo: c.Repo, wired: Callable[..., None], changes: dict
) -> None:
    wired(**changes)
    with pytest.raises(PublishDisabled):
        publish.deliver(draft, c.DeliveryTarget(mode="github", repo=repo), lambda: None)
    assert github.requests == []


def test_repository_switch(
    github: FakeGitHub, draft: c.PullRequestDraft, repo: c.Repo, wired: object
) -> None:
    target = c.DeliveryTarget(mode="github", repo=repo)
    closed = target.model_copy(update={"repo": repo.model_copy(update={"allow_publish": False})})
    with pytest.raises(PublishDisabled):
        publish.deliver(draft, closed, lambda: None)
    assert github.requests == []


def test_unusable_key_is_not_quoted(
    draft: c.PullRequestDraft, repo: c.Repo, wired: Callable[..., None], tmp_path: Path
) -> None:
    bad = tmp_path / "bad"
    bad.write_text("canary-key-text")
    for path in (bad, tmp_path / "missing"):
        wired(github_private_key_file=path)
        with pytest.raises(PublishDisabled) as caught:
            publish.deliver(draft, c.DeliveryTarget(mode="github", repo=repo), lambda: None)
        assert "canary" not in str(caught.value) and caught.value.__cause__ is None


def test_download_archive(github: FakeGitHub, repo: c.Repo, wired: Callable[..., None]) -> None:
    github.tarball = b"tar bytes"
    wired(publish="dry_run")  # reading needs no publish switch
    archive = publish.download_archive(repo)
    assert archive.base_sha == github.refs[MAIN]
    assert artifacts().get(archive.sha256) == b"tar bytes"
    assert github.tokens == [{"repository_ids": [repo.numeric_id], "permissions": {"contents": "read"}}]
    assert not set(github.log) & set(WRITES) and github.active_tokens == 0
    with pytest.raises(PublishDisabled):
        publish.download_archive(make_samples.BUNDLES["verified"].repo)


# --- Dry run ---


@pytest.fixture
def local_draft() -> tuple[c.PullRequestDraft, c.Repo]:
    bundle = make_samples.BUNDLES["verified"]
    return publish.compose(bundle), bundle.repo


def test_dry_run_writes_three_files(
    local_draft: tuple[c.PullRequestDraft, c.Repo], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_network(*_: object) -> None:
        raise AssertionError("a dry run must not reach GitHub")

    monkeypatch.setattr(publish, "GitHub", no_network)
    draft, repo = local_draft
    out = tmp_path / "deep" / "run"
    target = c.DeliveryTarget(mode="dry_run", repo=repo, out_dir=str(out))
    for _ in range(2):
        result = publish.deliver(draft, target, lambda: None)
    assert (result.mode, result.state, result.url) == ("dry_run", "planned", None)
    assert sorted(path.name for path in out.iterdir()) == ["change.patch", "pr.json", "pr.md"]
    assert (out / "change.patch").read_bytes() == draft.patch.encode()
    assert (out / "pr.md").read_bytes() == f"# {draft.title}\n\n{draft.body}".encode()
    assert c.PullRequestDraft.model_validate(json.loads((out / "pr.json").read_text("utf-8"))) == draft


def test_dry_run_stops_and_fails_cleanly(
    local_draft: tuple[c.PullRequestDraft, c.Repo], tmp_path: Path
) -> None:
    draft, repo = local_draft

    def stop() -> None:
        raise KillSwitchEngaged("stop")

    target = c.DeliveryTarget(mode="dry_run", repo=repo, out_dir=str(tmp_path / "a"))
    with pytest.raises(KillSwitchEngaged):
        publish.deliver(draft, target, stop)
    assert not (tmp_path / "a").exists()
    (tmp_path / "file").write_text("x")
    blocked = target.model_copy(update={"out_dir": str(tmp_path / "file")})
    with pytest.raises(DeliveryError, match="could not be written"):
        publish.deliver(draft, blocked, lambda: None)
    with pytest.raises(DeliveryError, match="another repository"):
        publish.deliver(draft.model_copy(update={"repo_id": "repo_other"}), target, lambda: None)


# --- What is on GitHub is what the operator reads ---


def with_other_patch(draft: c.PullRequestDraft) -> c.PullRequestDraft:
    return draft.model_copy(update={"patch": draft.patch + "\n"})


def test_open_pull_with_an_earlier_patch_is_not_called_open(
    github: FakeGitHub, draft: c.PullRequestDraft, send: Send
) -> None:
    send()
    result = send(with_other_patch(draft))
    assert result.state == "blocked" and result.url and "earlier version" in (result.detail or "")
    assert send().state == "open"


@pytest.mark.parametrize("merged_at", [None, "2026-12-28T00:00:00Z"])
def test_finished_pull_with_an_earlier_patch_says_so(
    github: FakeGitHub, draft: c.PullRequestDraft, send: Send, merged_at: str | None
) -> None:
    send()
    github.pulls[0] |= {"state": "closed", "merged_at": merged_at}
    assert send().detail is None
    result = send(with_other_patch(draft))
    assert result.state == ("merged" if merged_at else "closed_by_human")
    assert "did not hold" in (result.detail or "")


def test_edited_description_is_mentioned(github: FakeGitHub, draft: c.PullRequestDraft, send: Send) -> None:
    send()
    github.pulls[0]["body"] = draft.body.replace("\n", "\r\n")
    assert send().detail is None
    github.pulls[0]["body"] = "Something else"
    result = send()
    assert result.state == "open" and "description" in (result.detail or "")


@pytest.mark.parametrize("step", range(1, 6))
def test_a_stopped_delivery_says_what_it_left_on_github(
    github: FakeGitHub, draft: c.PullRequestDraft, send: Send, step: int
) -> None:
    calls = 0

    def stop() -> None:
        nonlocal calls
        calls += 1
        if calls == step:
            raise KillSwitchEngaged("stop")

    with pytest.raises(KillSwitchEngaged) as caught:
        send(check_stop=stop)
    left = caught.value.__cause__
    assert isinstance(left, PartlySent) == (draft.branch in github.branches())
    if isinstance(left, PartlySent):
        assert left.delivery.state == "branch_pushed" and draft.branch in (left.delivery.detail or "")


def test_too_many_open_pull_requests_to_read_is_blocked(
    github: FakeGitHub, draft: c.PullRequestDraft, send: Send, monkeypatch: pytest.MonkeyPatch
) -> None:
    whole_list = FakeGitHub._list_pulls

    def one_page(self: FakeGitHub, match: object, body: object, request: httpx2.Request) -> httpx2.Response:
        first = 100 * (int(request.url.params.get("page", 1)) - 1)
        found = whole_list(self, match, body, request).json()
        return httpx2.Response(200, json=found[first : first + 100])

    monkeypatch.setattr(FakeGitHub, "_list_pulls", one_page)
    monkeypatch.setattr(delivery, "MAX_PULL_PAGES", 2)
    github.refs["refs/heads/x"] = github.refs[MAIN]
    github.pulls += [github.pull("x", draft=False) for _ in range(199)]
    assert send().state == "open"
    github.pulls.pop()
    del github.refs[f"refs/heads/{draft.branch}"]
    github.pulls.append(github.pull("x", draft=False))
    result = send()
    assert result.state == "blocked" and "did not read" in (result.detail or "")
    assert draft.branch not in github.branches()


def test_only_the_key_of_the_app_makes_our_seal(
    github: FakeGitHub, draft: c.PullRequestDraft, app: App, send: Send, tmp_path: Path
) -> None:
    send()
    ref = f"refs/heads/{draft.branch}"
    ours = github.commits[github.refs[ref]]
    text = app.key_file.read_bytes()
    (tmp_path / "copy").write_bytes(text.replace(b"\n", b"\r\n"))
    (tmp_path / "other").write_bytes(text[::-1])
    seals = [App("12345", "678", path).seal("x") for path in (tmp_path / "copy", tmp_path / "other")]
    assert app.seal("x") == seals[0] != seals[1]
    # The same content on another parent is another change, so the seal does not fit.
    github.refs[ref] = github._commit(ours.tree, [github.commit_files("main", {"new.py": b""})], ours.message)
    assert send().state == "blocked"


def test_a_list_that_never_settles_is_blocked(
    github: FakeGitHub, draft: c.PullRequestDraft, send: Send, monkeypatch: pytest.MonkeyPatch
) -> None:
    pages = 0

    def moving(self: FakeGitHub, match: object, body: object, request: httpx2.Request) -> httpx2.Response:
        nonlocal pages
        if "page" not in request.url.params:
            return httpx2.Response(200, json=[])
        pages += 1
        last = int(request.url.params["page"]) == 2
        other = {"head": {"ref": "x", "repo": {"id": 999}}}
        count = 1 if last else 100
        return httpx2.Response(200, json=[other | {"number": pages * 1000 + n} for n in range(count)])

    monkeypatch.setattr(FakeGitHub, "_list_pulls", moving)
    result = send()
    assert result.state == "blocked" and "changed each time" in (result.detail or "")
    assert pages == 2 * delivery.MAX_LIST_READS and not set(github.log) & set(WRITES)


def test_an_old_branch_without_an_open_pull_request_does_not_block(
    github: FakeGitHub, draft: c.PullRequestDraft, send: Send
) -> None:
    """Only names of our own form count, and only while their pull request is open."""
    old = "sma/" + "e" * 16
    for name in (old, "sma-old", "sma/notes"):
        github.refs[f"refs/heads/{name}"] = github.refs[MAIN]
        github.pulls.append(github.pull(name, draft=False))
    assert send().state == "blocked"
    github.pulls[0]["state"] = "closed"
    assert send().state == "open"


def test_too_many_branches_to_look_at_is_blocked(
    github: FakeGitHub, draft: c.PullRequestDraft, send: Send
) -> None:
    for number in range(delivery.BRANCHES_PER_PAGE):
        github.refs[f"refs/heads/sma/{number:016x}"] = github.refs[MAIN]
    result = send()
    assert result.state == "blocked" and "Delete the old ones" in (result.detail or "")
    assert not set(github.log) & set(WRITES)
