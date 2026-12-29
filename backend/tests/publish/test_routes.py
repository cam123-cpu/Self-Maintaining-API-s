"""Rule R1. This list is written out a second time on purpose: a new route must be added in both places."""

import re

import pytest

from sma.errors import RouteRefused
from sma.publish.routes import ROUTES, resolve

REPO = {"owner": "acme-snacks", "name": "reports"}
SHA = "ab" * 20
OURS = "sma/" + "0" * 16

EXPECTED = {
    ("POST", "/app/installations/{installation}/access_tokens"),
    ("DELETE", "/installation/token"),
    ("GET", "/repos/{owner}/{name}"),
    ("GET", "/repos/{owner}/{name}/tarball/{sha}"),
    ("GET", "/repos/{owner}/{name}/git/ref/heads/{branch}"),
    ("GET", "/repos/{owner}/{name}/git/matching-refs/heads/sma"),
    ("GET", "/repos/{owner}/{name}/git/commits/{sha}"),
    ("GET", "/repos/{owner}/{name}/rules/branches/{branch}"),
    ("GET", "/repos/{owner}/{name}/pulls"),
    ("POST", "/repos/{owner}/{name}/git/blobs"),
    ("POST", "/repos/{owner}/{name}/git/trees"),
    ("POST", "/repos/{owner}/{name}/git/commits"),
    ("POST", "/repos/{owner}/{name}/git/refs"),
    ("POST", "/repos/{owner}/{name}/pulls"),
}


def test_the_route_list_is_closed() -> None:
    assert {(route.method, route.template) for route in ROUTES.values()} == EXPECTED


def test_no_route_can_merge_update_or_delete_code() -> None:
    for route in ROUTES.values():
        assert "merge" not in route.template
        assert route.method not in ("PUT", "PATCH")
        assert route.method != "DELETE" or route.template == "/installation/token"
        assert not {"force", "maintainer_can_modify", "author", "committer", "auto_merge"} & route.body


@pytest.mark.parametrize(
    "name", ["merge", "merge_pull", "merge_async", "update_ref", "delete_ref", "graphql", ""]
)
def test_unknown_routes_are_refused(name: str) -> None:
    with pytest.raises(RouteRefused):
        resolve(name, REPO, None, {})


@pytest.mark.parametrize(
    "ref",
    [
        "refs/heads/main",
        "refs/heads/sma/../main",
        "refs/heads/sma/x",
        "refs/heads/sma/" + "0" * 17,
        "refs/heads/sma/" + "A" * 16,
        f"refs/heads/{OURS}\n",
        f"refs/heads/{OURS}/x",
        f"refs/tags/{OURS}",
        f"x/refs/heads/{OURS}",
        OURS,
        None,
    ],
)
def test_only_our_refs_can_be_created(ref: str | None) -> None:
    with pytest.raises(RouteRefused):
        resolve("create_ref", REPO, {"ref": ref, "sha": SHA}, {})


def test_our_ref_and_pull_are_allowed() -> None:
    assert resolve("create_ref", REPO, {"ref": f"refs/heads/{OURS}", "sha": SHA}, {}) == (
        "POST",
        "/repos/acme-snacks/reports/git/refs",
    )
    resolve("create_pull", REPO, {"head": OURS, "base": "main"}, {})
    for head in ("main", "other:" + OURS, "sma/x"):
        with pytest.raises(RouteRefused):
            resolve("create_pull", REPO, {"head": head, "base": "main"}, {})


@pytest.mark.parametrize(
    ("route", "parameters"),
    [
        ("get_repo", {"owner": "a", "name": ".."}),
        ("get_repo", {"owner": "a/b", "name": "c"}),
        ("get_repo", {"owner": "a", "name": "b?x=1"}),
        ("get_repo", {"owner": "a", "name": "b/pulls/1/merge"}),
        ("get_repo", {"owner": "a"}),
        ("get_repo", REPO | {"extra": "x"}),
        ("get_commit", REPO | {"sha": "main"}),
        ("get_branch", REPO | {"branch": "../../pulls/1"}),
        ("get_branch", REPO | {"branch": "a/../../x"}),
        ("get_branch", REPO | {"branch": "a?b"}),
        ("get_branch", REPO | {"branch": "-x"}),
        ("get_branch", REPO | {"branch": "a%2e"}),
        ("get_branch_rules", REPO | {"branch": "main"}),
        ("mint_token", {"installation": "1/../2"}),
    ],
)
def test_parameters_cannot_change_the_route(route: str, parameters: dict[str, str]) -> None:
    with pytest.raises(RouteRefused):
        resolve(route, parameters, None, {})


def test_extra_fields_are_refused() -> None:
    with pytest.raises(RouteRefused):
        resolve("create_ref", REPO, {"ref": f"refs/heads/{OURS}", "sha": SHA, "force": True}, {})
    with pytest.raises(RouteRefused):
        resolve("create_commit", REPO, {"message": "x", "author": {}}, {})
    with pytest.raises(RouteRefused):
        resolve("list_pulls", REPO, None, {"page": "2"})


def test_normal_branch_names_work() -> None:
    for branch in ("main", "release/2.x", "a_b-c.d"):
        _, path = resolve("get_branch", REPO | {"branch": branch}, None, {})
        assert re.search(rf"/git/ref/heads/{re.escape(branch)}$", path)
