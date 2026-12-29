"""Create at most one branch and one pull request, and find them again after any failure.

GitHub is the only record this module trusts. It looks before it writes, the branch appears last and
complete, and an unclear answer is settled by looking again. It never updates or deletes anything.
"""

import base64
import hmac
import re
import time
from collections.abc import Callable
from typing import Any

from sma.contracts import Delivery, PullRequestDraft, Repo, compute_patch_id
from sma.errors import BaseBranchMoved, DeliveryError
from sma.interfaces import StopCheck, artifacts
from sma.publish.credentials import WRITE, App, token_for
from sma.publish.github import GitHub, Rejected, Unanswered
from sma.publish.routes import OUR_BRANCH, OUR_REF
from sma.publish.source import check_identity, commit_of, split_name
from sma.safety.paths import edit_refusal
from sma.safety.redact import find_secrets

SECONDS_BETWEEN_WRITES = 1.0  # GitHub asks for this, to stay clear of its secondary limits
PULLS_PER_PAGE = 100
MAX_PULL_PAGES = 10
MAX_LIST_READS = 4
BRANCHES_PER_PAGE = 100
Pause = Callable[[float], None]


class PartlySent(Exception):
    """The `__cause__` of an error that came after our branch reached GitHub, with what is there now."""

    def __init__(self, delivery: Delivery) -> None:
        super().__init__(delivery.detail)
        self.delivery = delivery


def deliver_to_github(
    github: GitHub,
    app: App,
    draft: PullRequestDraft,
    repo: Repo,
    check_stop: StopCheck,
    pause: Pause = time.sleep,
) -> Delivery:
    """`check_stop` guards every write. If it always refuses, this only looks up a pull request.

    An error after the branch was created has a `PartlySent` as its `__cause__`.
    """
    _preflight(draft, repo)
    with token_for(github, app, repo, WRITE) as token:
        return _Attempt(github, app, token, draft, repo, check_stop, pause).run()


def _preflight(draft: PullRequestDraft, repo: Repo) -> None:
    """The gate has already passed. These are the rules that must hold even if someone skipped it."""
    if draft.repo_id != repo.id or draft.base_branch != repo.base_branch or draft.base_sha is None:
        raise DeliveryError("the pull request is for another repository or base branch")
    for file in draft.files:
        if edit_refusal(file.path) is not None:
            raise DeliveryError("the patch changes a file that may never be changed")
    if find_secrets("\n".join((draft.title, draft.body, draft.patch))):
        raise DeliveryError("the pull request holds text that looks like a credential")


class _Attempt:
    def __init__(
        self,
        github: GitHub,
        app: App,
        token: str,
        draft: PullRequestDraft,
        repo: Repo,
        check_stop: StopCheck,
        pause: Pause,
    ) -> None:
        self._github, self._token, self._draft, self._repo = github, token, draft, repo
        self._app, self._check_stop, self._pause = app, check_stop, pause
        self._owner, name = split_name(repo)
        self._where = {"owner": self._owner, "name": name}
        self._writes = 0
        self._patch_id = compute_patch_id(draft.patch)
        self._on_github: str | None = None  # what to tell a person about our branch, once it is there

    def run(self) -> Delivery:
        try:
            return self._run()
        except Exception as error:
            if self._on_github is None:
                raise
            pushed = Delivery(
                change_key=self._draft.change_key,
                mode="github",
                state="branch_pushed",
                detail=self._on_github,
            )
            raise error from PartlySent(pushed)

    def _run(self) -> Delivery:
        check_identity(self._read("get_repo"), self._repo)
        existing = self._existing_pull()
        if existing is not None:
            return existing
        other = self._other_open_pull()
        if other is not None:
            return self._blocked(other)
        if self._branch_head(self._draft.base_branch) != self._draft.base_sha:
            raise BaseBranchMoved("the base branch has new commits; run again from a new snapshot")
        head = self._branch_head(self._draft.branch)
        if head is None:
            blocked = self._push()
        elif self._is_ours(head, self._make_tree()):
            blocked = None
        else:
            blocked = self._blocked(self._foreign_branch())
        if blocked is not None:
            return blocked
        self._on_github = f"The change is on branch {self._draft.branch}, without a pull request"
        return self._open_pull()

    # --- Looking ---

    def _read(self, route: str, query: dict[str, str] | None = None, **extra: str) -> Any:
        return self._github.call(route, self._token, self._where | extra, query=query)

    def _branch_head(self, branch: str) -> str | None:
        try:
            return commit_of(self._read("get_branch", branch=branch))
        except Rejected as error:
            if error.status == 404:
                return None
            raise

    def _pulls(self, route: str, query: dict[str, str]) -> tuple[list[dict[str, Any]], list[int]]:
        """Those from this repository, and the numbers of all. A full page may have a next one."""
        reply = self._read(route, {"per_page": str(PULLS_PER_PAGE)} | query)
        if not isinstance(reply, list):
            raise DeliveryError("GitHub's list of pull requests is not understood")
        # A fork can use the same branch name, so the repository is compared too.
        own = [
            pull for pull in reply if ((pull["head"].get("repo") or {}).get("id")) == self._repo.numeric_id
        ]
        return own, [pull["number"] for pull in reply]

    def _existing_pull(self) -> Delivery | None:
        head = f"{self._owner}:{self._draft.branch}"
        found, _ = self._pulls("list_pulls", {"state": "all", "head": head})
        pulls = [pull for pull in found if pull["head"]["ref"] == self._draft.branch]
        for pull in pulls:
            if pull["state"] == "open":
                return self._open_already(pull)
        for pull in pulls:
            if pull.get("merged_at"):
                return self._delivery("merged", pull, self._other_patch(pull))
        return self._delivery("closed_by_human", pulls[0], self._other_patch(pulls[0])) if pulls else None

    def _open_already(self, pull: dict[str, Any]) -> Delivery:
        """`open` only if GitHub holds this very patch: the operator reads our copy, not GitHub's."""
        patch = self._patch_we_pushed(pull["head"]["sha"])
        if patch is None:
            return self._blocked(
                "We cannot confirm that the newest commit on our branch is ours. Someone has changed the "
                "branch, or the app has a new key since then. Read that pull request on GitHub, not the "
                "patch here",
                pull,
            )
        if patch != self._patch_id:
            return self._blocked(
                "An earlier version of this pull request is open, and its patch is not the one shown here. "
                "This tool never changes an open pull request, so a person has to decide about that one",
                pull,
            )
        same = all(
            _plain(pull.get(name)) == _plain(text)
            for name, text in (("title", self._draft.title), ("body", self._draft.body))
        )
        note = "The patch is the same, but the title or description on GitHub is not the one shown here"
        return self._delivery("open", pull, None if same else note)

    def _other_patch(self, pull: dict[str, Any]) -> str | None:
        """What to say about a finished pull request that did not hold exactly this patch."""
        patch = None
        try:
            patch = self._patch_we_pushed(pull["head"]["sha"])
        except Rejected as error:
            if error.status not in (404, 422):  # GitHub no longer has the commit
                raise
        if patch is None:
            return "We cannot confirm that that pull request held exactly the patch shown here"
        same = patch == self._patch_id
        return None if same else "That pull request did not hold exactly the patch shown here"

    def _other_open_pull(self) -> str | None:
        """At most one open pull request per repository. Closing one is up to people."""
        return self._open_from_our_branches() or self._open_in_the_list()

    def _open_from_our_branches(self) -> str | None:
        """An open pull request keeps its branch, and only people who may push can make one under our name."""
        reply = self._read("list_our_branches", {"per_page": str(BRANCHES_PER_PAGE)})
        if not isinstance(reply, list):
            raise DeliveryError("GitHub's list of branches is not understood")
        if len(reply) >= BRANCHES_PER_PAGE:
            return (
                f"The repository has {BRANCHES_PER_PAGE} or more branches whose names start with sma. We did "
                "not read them all, so one may have an open pull request. Delete the old ones and try again"
            )
        for item in reply:
            if re.fullmatch(OUR_REF, item["ref"]) is None:
                continue
            branch = item["ref"].removeprefix("refs/heads/")
            found, _ = self._pulls("list_pulls", {"state": "open", "head": f"{self._owner}:{branch}"})
            for pull in found:
                if pull["head"]["ref"] == branch and pull["state"] == "open":
                    return f"Another pull request from this tool is still open: {_pull_url(pull)}"
        return None

    def _open_in_the_list(self) -> str | None:
        """The same question asked in another way. Anyone can open some, so ours may be on any page.

        One that is closed between two pages moves ours to a page we have already read. So a list of several
        pages counts only when two readings in a row agree. A stranger can arrange that they agree, so this
        does not stand alone.
        """
        before: set[int] | None = None
        for _ in range(MAX_LIST_READS):
            seen: set[int] = set()
            for page in range(1, MAX_PULL_PAGES + 1):
                pulls, numbers = self._pulls("list_open_pulls", {"state": "open", "page": str(page)})
                for pull in pulls:
                    if re.fullmatch(OUR_BRANCH, pull["head"]["ref"]):
                        return f"Another pull request from this tool is still open: {_pull_url(pull)}"
                seen |= set(numbers)
                if len(numbers) < PULLS_PER_PAGE:
                    break
            else:
                return (
                    f"The repository has {MAX_PULL_PAGES * PULLS_PER_PAGE} or more open pull requests. We "
                    "did not read them all, so one of ours may be among them"
                )
            if page == 1 or seen == before:
                return None
            before = seen
        return (
            "The list of open pull requests changed each time we read it, so one of ours may be among them. "
            "Try again later"
        )

    def _trailer(self, tree: str, parent: str, patch: str) -> str:
        """The end of our commit message. The seal shows that we wrote it for this content and no other."""
        lines = f"SMA-Change-Key: {self._draft.change_key}\nSMA-Tree: {tree}\nSMA-Patch: {patch}\n"
        return f"{lines}SMA-Seal: {self._app.seal(f'{self._repo.numeric_id} {parent}\n{lines}')}"

    def _message(self, tree: str) -> str:
        return f"{self._draft.title}\n\n{self._trailer(tree, str(self._draft.base_sha), self._patch_id)}"

    def _patch_we_pushed(self, sha: str) -> str | None:
        """The hash of the patch in our own commit, or None if this commit is not certainly ours alone."""
        commit = self._read("get_commit", sha=sha)
        message = str(commit["message"]).rstrip()
        match = re.search(r"\nSMA-Patch: ([0-9a-f]{64})\nSMA-Seal: [0-9a-f]{64}\Z", message)
        if match is None or len(commit["parents"]) != 1:
            return None
        ours = self._trailer(commit["tree"]["sha"], commit["parents"][0]["sha"], match[1])
        end = message[-len(ours) :]
        return match[1] if hmac.compare_digest(end.encode(), ours.encode()) else None

    def _is_ours(self, sha: str, tree: str) -> bool:
        commit = self._read("get_commit", sha=sha)
        parents = [parent["sha"] for parent in commit["parents"]]
        same = commit["tree"]["sha"] == tree and parents == [self._draft.base_sha]
        return same and str(commit["message"]).rstrip() == self._message(tree)

    # --- Writing ---

    def _write(self, route: str, body: dict[str, Any]) -> Any:
        if self._writes:
            self._pause(SECONDS_BETWEEN_WRITES)
        self._writes += 1
        self._check_stop()
        return self._github.call(route, self._token, self._where, body)

    def _make_tree(self) -> str:
        """Blobs and trees are named by their content, so repeating this changes nothing."""
        entries: list[dict[str, str]] = []
        for file in self._draft.files:
            content = base64.b64encode(artifacts().get(file.after_sha256)).decode()
            blob = self._write("create_blob", {"content": content, "encoding": "base64"})
            entries.append({"path": file.path, "mode": file.mode, "type": "blob", "sha": blob["sha"]})
        base = self._read("get_commit", sha=str(self._draft.base_sha))["tree"]["sha"]
        return str(self._write("create_tree", {"base_tree": base, "tree": entries})["sha"])

    def _push(self) -> Delivery | None:
        """Create our branch with its one commit. Returns a delivery only when we may not."""
        rules = {rule["type"] for rule in self._read("get_branch_rules", branch=self._draft.branch)}
        if "creation" in rules:
            return self._blocked("A repository rule does not allow us to create a branch")
        tree = self._make_tree()
        # No author or date fields: GitHub then signs the commit for the app.
        commit = self._write(
            "create_commit", {"message": self._message(tree), "tree": tree, "parents": [self._draft.base_sha]}
        )
        if "required_signatures" in rules and not commit.get("verification", {}).get("verified"):
            return self._blocked("The repository needs signed commits, and GitHub did not sign ours")
        try:
            self._write("create_ref", {"ref": f"refs/heads/{self._draft.branch}", "sha": commit["sha"]})
        except (Unanswered, Rejected) as error:
            if isinstance(error, Unanswered):  # until we know better, in case looking fails too
                self._on_github = (
                    f"GitHub did not answer, so the change may be on branch {self._draft.branch}"
                )
            head = self._branch_head(self._draft.branch)
            if head is None:
                self._on_github = None
                raise error
            if not self._is_ours(head, tree):
                return self._blocked(self._foreign_branch())
        return None

    def _open_pull(self) -> Delivery:
        draft = self._draft
        body = {
            "title": draft.title,
            "body": draft.body,
            "head": draft.branch,
            "base": draft.base_branch,
            "draft": draft.is_draft,
        }
        try:
            return self._delivery("open", self._write("create_pull", body))
        except (Unanswered, Rejected) as error:
            if isinstance(error, Unanswered):
                self._on_github = f"{self._on_github}, or with one: GitHub did not answer"
            existing = self._existing_pull()
            if existing is not None:
                return existing
            if isinstance(error, Rejected) and draft.is_draft and "draft" in error.reason.lower():
                # Never sent as a normal pull request instead: that would claim more than we checked.
                return self._blocked(
                    f"This plan has no draft pull requests. The change is on branch {draft.branch}"
                )
            raise

    # --- Results ---

    def _foreign_branch(self) -> str:
        return (
            f"The branch {self._draft.branch} exists with other content, from a person or an "
            "earlier attempt. Delete it to let us try again"
        )

    def _blocked(self, detail: str, pull: dict[str, Any] | None = None) -> Delivery:
        url = _pull_url(pull) if pull is not None else None
        return Delivery(
            change_key=self._draft.change_key, mode="github", state="blocked", url=url, detail=detail
        )

    def _delivery(self, state: str, pull: dict[str, Any], detail: str | None = None) -> Delivery:
        return Delivery.model_validate(
            {
                "change_key": self._draft.change_key,
                "mode": "github",
                "state": state,
                "url": _pull_url(pull),
                "detail": detail,
            }
        )


def _plain(text: object) -> str:
    """GitHub may change line ends and drop space at the end."""
    return str(text or "").replace("\r\n", "\n").strip()


def _pull_url(pull: dict[str, Any]) -> str:
    url = str(pull.get("html_url"))
    if re.fullmatch(r"https://github\.com/[A-Za-z0-9-]+/[A-Za-z0-9._-]+/pull/[0-9]+", url) is None:
        raise DeliveryError("GitHub's reply about a pull request is not understood")
    return url
