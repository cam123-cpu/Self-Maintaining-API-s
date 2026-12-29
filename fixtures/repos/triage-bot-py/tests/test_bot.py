import pytest
import requests

from bot.github import calls_left, hand_over, open_issue
from bot.rules import assignment

OLD, NEW = "2022-11-28", "2026-03-10"


class FakeGitHub:
    """Knows both API versions. The new one refuses `assignee` and no longer returns `rate`."""

    def __init__(self):
        self.issues = {}

    def __call__(self, method, url, headers, body):
        version = headers["X-GitHub-Api-Version"]
        assert version in (OLD, NEW)
        core = {"limit": 5000, "remaining": 4321}
        if url == "https://api.github.com/rate_limit":
            answer = {"resources": {"core": core, "search": {"remaining": 9}}}
            return {**answer, "rate": core} if version == OLD else answer
        assert version == OLD or "assignee" not in body
        people = body.get("assignees") or [body["assignee"]]
        assert all(isinstance(person, str) for person in people)
        number = int(url.rsplit("/", 1)[1]) if method == "PATCH" else len(self.issues) + 1
        self.issues[number] = {**self.issues.get(number, {}), **body, "people": people}
        return {"number": number}


@pytest.fixture
def github():
    requests.handler = FakeGitHub()
    return requests.handler


def test_open_issue(github):
    number = open_issue("shop", "Regal für Getränke leer", "jürgen")
    assert github.issues[number]["people"] == ["jürgen"]
    assert github.issues[number]["title"] == "🍿 Regal für Getränke leer"


def test_hand_over(github):
    number = open_issue("shop", "Empty", "maria")
    hand_over("shop", number, "jürgen")
    assert github.issues[number]["people"] == ["jürgen"]


def test_calls_left(github):
    assert calls_left() == 4321


def test_rules():
    assert assignment("getränke")["assignee"] == "jürgen"
