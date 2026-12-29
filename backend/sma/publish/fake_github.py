"""A stateful GitHub in memory, for tests and demonstrations. It speaks HTTP through httpx2's mock transport,
so the real client, routes and error handling are in use.

`faults` makes one request fail: "before" loses the request, "after" does the work and loses the answer.
"""

import base64
import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import unquote

import httpx2

WRITES = ("create_blob", "create_tree", "create_commit", "create_ref", "create_pull")
Fault = Literal["before", "after"]
_REPO = r"/repos/([^/]+/[^/]+)"
_TOKEN = "fake-installation-token"


@dataclass
class Commit:
    tree: str
    parents: list[str]
    message: str


@dataclass
class FakeGitHub:
    full_name: str = "acme-snacks/reports"
    repo_id: int = 700100200
    tarball: bytes = b""
    supports_drafts: bool = True
    signs_commits: bool = True
    rules: list[str] = field(default_factory=list)
    faults: dict[str, Fault] = field(default_factory=dict)
    replies: dict[str, httpx2.Response] = field(default_factory=dict)  # canned errors, by route name

    blobs: dict[str, bytes] = field(default_factory=dict)
    trees: dict[str, dict[str, tuple[str, str]]] = field(default_factory=dict)
    commits: dict[str, Commit] = field(default_factory=dict)
    refs: dict[str, str] = field(default_factory=dict)
    pulls: list[dict[str, Any]] = field(default_factory=list)
    log: list[str] = field(default_factory=list)  # route names, in order
    requests: list[httpx2.Request] = field(default_factory=list)
    tokens: list[dict[str, Any]] = field(default_factory=list)
    active_tokens: int = 0

    def transport(self) -> httpx2.MockTransport:
        return httpx2.MockTransport(self.handle)

    # --- What a person can do ---

    def commit_files(self, branch: str, files: dict[str, bytes], message: str = "work") -> str:
        """Add a commit on a branch, as a push would."""
        head = self.refs.get(f"refs/heads/{branch}")
        tree = dict(self.trees[self.commits[head].tree]) if head else {}
        for path, data in files.items():
            tree[path] = ("100644", self._blob(data))
        sha = self._commit(self._tree(tree), [head] if head else [], message)
        self.refs[f"refs/heads/{branch}"] = sha
        return sha

    def branches(self) -> list[str]:
        return [ref.removeprefix("refs/heads/") for ref in self.refs]

    # --- HTTP ---

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if request.url.host == "codeload.github.com":
            self.log.append("download")
            return httpx2.Response(200, content=self.tarball)
        name, match = self._route(request)
        self.log.append(name)
        fault = self.faults.pop(name, None)
        if fault == "before":
            raise httpx2.ReadTimeout("fault before", request=request)
        if name in self.replies:
            return self.replies.pop(name)
        body = json.loads(request.content) if request.content else {}
        response: httpx2.Response = getattr(self, f"_{name}")(match, body, request)
        if fault == "after":
            raise httpx2.ReadTimeout("fault after", request=request)
        return response

    def _route(self, request: httpx2.Request) -> tuple[str, re.Match[str]]:
        path = unquote(request.url.path)
        for method, pattern, name in _ROUTES:
            match = re.fullmatch(pattern, path)
            if request.method == method and match is not None:
                return name, match
        raise AssertionError(f"the client sent an unexpected request: {request.method} {path}")

    def _mint_token(
        self, match: re.Match[str], body: dict[str, Any], request: httpx2.Request
    ) -> httpx2.Response:
        self.tokens.append(body)
        self.active_tokens += 1
        permissions = body["permissions"] | {"metadata": "read"}
        return httpx2.Response(201, json={"token": _TOKEN, "permissions": permissions})

    def _revoke_token(
        self, match: re.Match[str], body: dict[str, Any], request: httpx2.Request
    ) -> httpx2.Response:
        self.active_tokens -= 1
        return httpx2.Response(204)

    def _get_repo(
        self, match: re.Match[str], body: dict[str, Any], request: httpx2.Request
    ) -> httpx2.Response:
        return httpx2.Response(
            200, json={"id": self.repo_id, "archived": False, "disabled": False, "fork": False}
        )

    def _get_tarball(
        self, match: re.Match[str], body: dict[str, Any], request: httpx2.Request
    ) -> httpx2.Response:
        location = f"https://codeload.github.com/{self.full_name}/legacy.tar.gz/{match.group(2)}?token=signed"
        return httpx2.Response(302, headers={"location": location})

    def _get_branch(
        self, match: re.Match[str], body: dict[str, Any], request: httpx2.Request
    ) -> httpx2.Response:
        ref = f"refs/heads/{match.group(2)}"
        if ref not in self.refs:
            return _error(404, "Not Found")
        return httpx2.Response(200, json={"ref": ref, "object": {"type": "commit", "sha": self.refs[ref]}})

    def _list_our_branches(
        self, match: re.Match[str], body: dict[str, Any], request: httpx2.Request
    ) -> httpx2.Response:
        found = [ref for ref in sorted(self.refs) if ref.startswith(f"refs/heads/{match.group(2)}")]
        size = min(int(request.url.params.get("per_page", 30)), 100)
        return httpx2.Response(200, json=[{"ref": ref} for ref in found[:size]])

    def _get_commit(
        self, match: re.Match[str], body: dict[str, Any], request: httpx2.Request
    ) -> httpx2.Response:
        sha = match.group(2)
        return (
            httpx2.Response(200, json=self._commit_json(sha))
            if sha in self.commits
            else _error(404, "Not Found")
        )

    def _get_branch_rules(
        self, match: re.Match[str], body: dict[str, Any], request: httpx2.Request
    ) -> httpx2.Response:
        return httpx2.Response(200, json=[{"type": rule} for rule in self.rules])

    def _list_pulls(
        self, match: re.Match[str], body: dict[str, Any], request: httpx2.Request
    ) -> httpx2.Response:
        state, head = request.url.params.get("state", "open"), request.url.params.get("head")
        found = [
            pull
            for pull in reversed(self.pulls)
            if state in ("all", pull["state"]) and head in (None, pull["head"]["label"])
        ]
        for pull in found:
            pull["head"]["sha"] = self.refs.get(f"refs/heads/{pull['head']['ref']}", pull["head"]["sha"])
        return httpx2.Response(200, json=found)

    def _create_blob(
        self, match: re.Match[str], body: dict[str, Any], request: httpx2.Request
    ) -> httpx2.Response:
        return httpx2.Response(
            201, json={"sha": self._blob(base64.b64decode(body["content"], validate=True))}
        )

    def _create_tree(
        self, match: re.Match[str], body: dict[str, Any], request: httpx2.Request
    ) -> httpx2.Response:
        tree = dict(self.trees[body["base_tree"]])
        for entry in body["tree"]:
            if entry["path"].startswith(".github/workflows/"):
                return _error(403, "Resource not accessible by integration")
            if entry["sha"] not in self.blobs:
                return _error(422, "tree.sha is not a valid blob")
            tree[entry["path"]] = (entry["mode"], entry["sha"])
        return httpx2.Response(201, json={"sha": self._tree(tree)})

    def _create_commit(
        self, match: re.Match[str], body: dict[str, Any], request: httpx2.Request
    ) -> httpx2.Response:
        if body["tree"] not in self.trees or any(sha not in self.commits for sha in body["parents"]):
            return _error(422, "Tree SHA or parent does not exist")
        return httpx2.Response(
            201, json=self._commit_json(self._commit(body["tree"], body["parents"], body["message"]))
        )

    def _create_ref(
        self, match: re.Match[str], body: dict[str, Any], request: httpx2.Request
    ) -> httpx2.Response:
        if body["ref"] in self.refs:
            return _error(422, "Reference already exists")
        if body["sha"] not in self.commits:
            return _error(422, "Object does not exist")
        self.refs[body["ref"]] = body["sha"]
        return httpx2.Response(
            201, json={"ref": body["ref"], "object": {"type": "commit", "sha": body["sha"]}}
        )

    def _create_pull(
        self, match: re.Match[str], body: dict[str, Any], request: httpx2.Request
    ) -> httpx2.Response:
        ref = f"refs/heads/{body['head']}"
        if ref not in self.refs or f"refs/heads/{body['base']}" not in self.refs:
            return _error(422, "Validation Failed", "head or base is invalid")
        if body["draft"] and not self.supports_drafts:
            return _error(422, "Draft pull requests are not supported in this repository.")
        same = [pull for pull in self.pulls if pull["head"]["ref"] == body["head"]]
        if any(pull["state"] == "open" and pull["head"]["repo"]["id"] == self.repo_id for pull in same):
            return _error(422, "Validation Failed", f"A pull request already exists for {body['head']}.")
        self.pulls.append(self.pull(body["head"], **body))
        return httpx2.Response(201, json=self.pulls[-1])

    def pull(self, branch: str, **fields: Any) -> dict[str, Any]:
        """The JSON of a pull request. Tests append it to `pulls` to play an earlier run."""
        number = len(self.pulls) + 1
        head = {
            "ref": branch,
            "label": f"{self.full_name.split('/')[0]}:{branch}",
            "sha": self.refs[f"refs/heads/{branch}"],
            "repo": {"id": self.repo_id},
        }
        url = f"https://github.com/{self.full_name}/pull/{number}"
        return fields | {
            "number": number,
            "html_url": url,
            "state": "open",
            "merged_at": None,
            "head": head,
        }

    # --- Git objects, named by content like the real ones ---

    def _blob(self, data: bytes) -> str:
        sha = _sha("blob", data)
        self.blobs[sha] = data
        return sha

    def _tree(self, entries: dict[str, tuple[str, str]]) -> str:
        sha = _sha("tree", json.dumps(sorted(entries.items())).encode())
        self.trees[sha] = entries
        return sha

    def _commit(self, tree: str, parents: list[str], message: str) -> str:
        # The count stands in for the time of a real commit: the same content twice is two commits.
        sha = _sha("commit", json.dumps([tree, parents, message, len(self.commits)]).encode())
        self.commits[sha] = Commit(tree, parents, message)
        return sha

    def _commit_json(self, sha: str) -> dict[str, Any]:
        commit = self.commits[sha]
        return {
            "sha": sha,
            "tree": {"sha": commit.tree},
            "parents": [{"sha": parent} for parent in commit.parents],
            "message": commit.message,
            "verification": {"verified": self.signs_commits},
        }


_ROUTES = (
    ("POST", r"/app/installations/([0-9]+)/access_tokens", "mint_token"),
    ("DELETE", r"/installation/token", "revoke_token"),
    ("GET", _REPO, "get_repo"),
    ("GET", _REPO + r"/tarball/([0-9a-f]{40})", "get_tarball"),
    ("GET", _REPO + r"/git/ref/heads/(.+)", "get_branch"),
    ("GET", _REPO + r"/git/matching-refs/heads/(sma)", "list_our_branches"),
    ("GET", _REPO + r"/git/commits/([0-9a-f]{40})", "get_commit"),
    ("GET", _REPO + r"/rules/branches/(.+)", "get_branch_rules"),
    ("GET", _REPO + r"/pulls", "list_pulls"),
    ("POST", _REPO + r"/git/blobs", "create_blob"),
    ("POST", _REPO + r"/git/trees", "create_tree"),
    ("POST", _REPO + r"/git/commits", "create_commit"),
    ("POST", _REPO + r"/git/refs", "create_ref"),
    ("POST", _REPO + r"/pulls", "create_pull"),
)


def _sha(kind: str, data: bytes) -> str:
    return hashlib.sha1(f"{kind} {len(data)}\0".encode() + data, usedforsecurity=False).hexdigest()


def _error(status: int, message: str, *errors: str) -> httpx2.Response:
    return httpx2.Response(
        status, json={"message": message, "errors": [{"message": text} for text in errors]}
    )
