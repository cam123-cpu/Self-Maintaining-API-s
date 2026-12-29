"""Every request this product can send to GitHub. Rule R1: anything not listed here is refused.

There is no merge, no ref update, no ref deletion, no force push and no write outside `refs/heads/sma/`.
Adding a route needs a review of `tests/publish/test_routes.py`, which holds the same list again.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from sma.errors import RouteRefused

_OWNER = r"[A-Za-z0-9-]{1,39}"
_NAME = r"(?!\.{1,2}$)[A-Za-z0-9._-]{1,100}"
_SHA = r"[0-9a-f]{40}"
OUR_BRANCH = r"sma/[0-9a-f]{16}"
OUR_REF = "refs/heads/" + OUR_BRANCH
# Git's own rules allow more, but a name outside this set is not worth the risk in a URL.
_BRANCH = r"(?!.*\.\.)(?!.*//)[A-Za-z0-9_][A-Za-z0-9._/-]{0,200}(?<![./])"


@dataclass(frozen=True)
class Route:
    method: str
    template: str
    parameters: tuple[tuple[str, str], ...] = ()
    body: frozenset[str] = frozenset()  # the only fields the request may hold
    query: frozenset[str] = frozenset()


_REPO = (("owner", _OWNER), ("name", _NAME))
_REPO_PATH = "/repos/{owner}/{name}"

ROUTES: Final[Mapping[str, Route]] = {
    "mint_token": Route(
        "POST",
        "/app/installations/{installation}/access_tokens",
        (("installation", r"[0-9]{1,20}"),),
        frozenset({"repository_ids", "permissions"}),
    ),
    "revoke_token": Route("DELETE", "/installation/token"),
    "get_repo": Route("GET", _REPO_PATH, _REPO),
    "get_tarball": Route("GET", _REPO_PATH + "/tarball/{sha}", (*_REPO, ("sha", _SHA))),
    "get_branch": Route("GET", _REPO_PATH + "/git/ref/heads/{branch}", (*_REPO, ("branch", _BRANCH))),
    # Without the slash at the end, so it also gives names such as `sma-old`; the caller looks at each.
    "list_our_branches": Route(
        "GET", _REPO_PATH + "/git/matching-refs/heads/sma", _REPO, query=frozenset({"per_page"})
    ),
    "get_commit": Route("GET", _REPO_PATH + "/git/commits/{sha}", (*_REPO, ("sha", _SHA))),
    "get_branch_rules": Route(
        "GET",
        _REPO_PATH + "/rules/branches/{branch}",
        (*_REPO, ("branch", OUR_BRANCH)),
        query=frozenset({"per_page"}),
    ),
    "list_pulls": Route("GET", _REPO_PATH + "/pulls", _REPO, query=frozenset({"state", "head", "per_page"})),
    # The same request, for reading further pages.
    "list_open_pulls": Route(
        "GET", _REPO_PATH + "/pulls", _REPO, query=frozenset({"state", "per_page", "page"})
    ),
    "create_blob": Route("POST", _REPO_PATH + "/git/blobs", _REPO, frozenset({"content", "encoding"})),
    "create_tree": Route("POST", _REPO_PATH + "/git/trees", _REPO, frozenset({"base_tree", "tree"})),
    "create_commit": Route(
        "POST", _REPO_PATH + "/git/commits", _REPO, frozenset({"message", "tree", "parents"})
    ),
    "create_ref": Route("POST", _REPO_PATH + "/git/refs", _REPO, frozenset({"ref", "sha"})),
    "create_pull": Route(
        "POST", _REPO_PATH + "/pulls", _REPO, frozenset({"title", "body", "head", "base", "draft"})
    ),
}


def resolve(
    name: str, parameters: Mapping[str, str], body: Mapping[str, Any] | None, query: Mapping[str, str]
) -> tuple[str, str]:
    """Method and path of an allowed request. Raises RouteRefused for anything else."""
    route = ROUTES.get(name)
    if route is None:
        raise RouteRefused(f"{name!r} is not an allowed GitHub route")
    if {key for key, _ in route.parameters} != set(parameters):
        raise RouteRefused(f"wrong parameters for {name}")
    for key, pattern in route.parameters:
        if re.fullmatch(pattern, parameters[key]) is None:
            raise RouteRefused(f"the {key} is not allowed for {name}")
    if set(body or {}) - route.body or set(query) - route.query:
        raise RouteRefused(f"a field is not allowed for {name}")
    _check_target(name, body or {})
    return route.method, route.template.format_map(parameters)


def _check_target(name: str, body: Mapping[str, Any]) -> None:
    """The branch we write is always ours, whatever the caller asked for."""
    if name == "create_ref" and re.fullmatch(OUR_REF, str(body.get("ref"))) is None:
        raise RouteRefused("only refs under refs/heads/sma/ may be created")
    if name == "create_pull" and re.fullmatch(OUR_BRANCH, str(body.get("head"))) is None:
        raise RouteRefused("a pull request may only come from our own branch")
