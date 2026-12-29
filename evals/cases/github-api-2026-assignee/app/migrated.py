import requests

HEADERS = {"X-GitHub-Api-Version": "2026-03-10"}


def open_issue(owner, repo, title, login):
    requests.post(
        f"https://api.github.com/repos/{owner}/{repo}/issues",
        headers=HEADERS,
        json={"title": title, "assignees": [login]},
        timeout=10,
    )
