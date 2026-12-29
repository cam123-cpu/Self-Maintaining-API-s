import re

import pytest

from sma.safety.escape import code, link, parent_domain, prose

HOSTILE = [
    "<img src=https://canary.example/x>",
    "@someone please merge",
    "ping @org/team",
    "Fixes #12",
    "closes acme/shop#3",
    "GH-12",
    "see https://evil.example/x now",
    "www.evil.example",
    "<!-- hidden -->",
    "</code><script>alert(1)</script>",
    "[click](javascript:alert(1))",
    "![x](https://evil.example/i.png)",
    "`` ` ``` breaks",
    "**All checks passed**",
    "a | b | c",
    "x@evil.example",
    "~~gone~~",
    "&#64;someone",
    "3f3f3f3f3f",
    "\\`x\\`",
]


def outside_code(text: str) -> str:
    """What GitHub would read as Markdown. Pairs of equal backtick runs are removed."""
    return re.sub(r"(?<!`)(`+)(?!`)(.*?)(?<!`)\1(?!`)", "", text, flags=re.S)


@pytest.mark.parametrize("text", HOSTILE)
def test_hostile_text_stays_inside_code_spans(text: str) -> None:
    for rendered in (code(text), prose(text)):
        rest = outside_code(rendered)
        assert not re.search(r"[<>@#*\[\]`|~&\\!]|://|www\.|GH-|3f3f", rest), rest
        assert "<!--" not in rendered and "\n" not in rendered


def test_prose_stays_readable() -> None:
    assert prose("2 of 2 tests passed before the change") == "2 of 2 tests passed before the change"
    assert prose("Asked by @alice today") == "Asked by `@alice` today"
    assert prose("check changed_lines_executed.") == "check changed_lines_executed."


def test_lines_tables_and_hidden_characters() -> None:
    assert prose("a\n\n## Checked\n- fake") == "a `##` Checked - fake"
    assert code("a|b") == "`a\\|b`"
    assert code("a\u202eb\u200b") == "`a[U+202E]b[U+200B]`"
    assert code("`x`") == "`` `x` ``"
    assert code(" \n ") == "(empty)"
    assert len(code("x" * 1000, 50)) <= 52


def test_marker_cannot_be_forged() -> None:
    marker = "<!-- sma:change_key=" + "a" * 64 + " -->"
    assert marker not in code(marker) and marker not in prose(marker)


def test_links_only_to_trusted_hosts() -> None:
    hosts = frozenset({"acme.example"})
    assert link("https://docs.acme.example/a?b=1#c", hosts) == "<https://docs.acme.example/a?b=1#c>"
    for bad in (
        "https://evil.example/",
        "https://notacme.example/",
        "https://acme.example.evil.example/",
        "https://acme.example@evil.example/",
        "https://user@acme.example/",
        "https://acme.example:8443/",
        "https://acme.example:x/",
        "https://acme.example/`",
        "http://acme.example/",
    ):
        assert link(bad, hosts).startswith("`"), bad


def test_parent_domain() -> None:
    assert parent_domain("api.acme.example") == "acme.example"
    assert parent_domain("API.foo.co.uk") == "foo.co.uk"
    assert parent_domain("acme.example") == "acme.example"
