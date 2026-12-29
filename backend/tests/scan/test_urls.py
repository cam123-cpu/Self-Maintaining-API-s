import pytest

from sma.scan.urls import UNKNOWN, match_path, may_match, query_keys, resolve_operation, split_base

BASES = ("https://api.acme.example/v1",)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://api.acme.example/v1/users?x=1", ("/users", True)),
        ("HTTPS://API.acme.example/v1/users/", ("/users/", True)),
        ("https://api.acme.example/v1", ("/", True)),
        ("https://api.acme.example/v10/users", None),
        ("https://api.acme.example.evil/v1/users", None),
        ("https://api.acme.example/V1/users", None),
        ("{}/v1/users", ("/users", False)),
        ("/users", ("/users", False)),
        ("{}users", None),
        ("https://{}/v1/users", None),
    ],
)
def test_split_base(url: str, expected: tuple[str, bool] | None) -> None:
    assert split_base(url.replace("{}", UNKNOWN), BASES) == expected


@pytest.mark.parametrize(
    ("path", "template", "expected"),
    [
        ("/users/{}", "/users/{id}", "exact"),
        ("/users/7/", "/users/{id}", "exact"),
        ("/users/u-{}", "/users/{id}", "exact"),
        ("/users/", "/users/{id}", None),
        ("/users/{}", "/users/me", None),
        ("/users/7/x", "/users/{id}", None),
        ("/repos/{}/issues", "/repos/{owner}/{repo}/issues", "expanded"),
        ("/repos/a/issues", "/repos/{owner}/{repo}/issues", None),
        ("/{}", "/repos/{owner}", None),
        ("/files/a.json", "/files/{name}.json", "exact"),
        ("/filesXa", "/files.a", None),
    ],
)
def test_match_path(path: str, template: str, expected: str | None) -> None:
    assert match_path(path.replace("{}", UNKNOWN), template) == expected


def test_resolve_operation() -> None:
    assert resolve_operation("/users/me", ["/users/{id}", "/users/me"]) == ("/users/me", "exact")
    assert resolve_operation("/a/b", ["/{x}/b", "/a/{y}"]) is None
    assert resolve_operation(f"/r/{UNKNOWN}/i", ["/r/{a}/{b}/i", "/r/{a}/{b}/{c}/i"]) is None


def test_query_keys() -> None:
    assert query_keys("/a?b=1&c&d=#e") == (["b", "c", "d"], True)
    assert query_keys(f"/a?b={UNKNOWN}&{UNKNOWN}=2") == (["b"], False)


@pytest.mark.parametrize(
    ("path", "template", "expected"),
    [
        ("/users/{}", "/users/{id}/keys", True),
        ("/{}/keys", "/users/{id}/keys", True),
        ("/{}/teams/{}", "/users/{id}/keys", False),
        ("{}aa{}aa", "/aaa", False),
        ("/users/7", "/users/{id}", False),
    ],
)
def test_may_match(path: str, template: str, expected: bool) -> None:
    assert may_match(path.replace("{}", UNKNOWN), template) is expected


def test_many_unknown_parts_are_matched_quickly() -> None:
    """Each of these took exponential time. The test would not end."""
    assert not may_match("/" + f"{UNKNOWN}a" * 200 + "b", "/" + "a" * 900)
    assert match_path("/" + "a" * 900, "/" + "{x}a" * 200 + "b") is None
    assert match_path(f"/{UNKNOWN}" * 60 + "/end", "/{p}" * 90 + "/last") is None
