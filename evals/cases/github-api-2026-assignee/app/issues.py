import requests

API = "https://api.github.com"
HEADERS = {"X-GitHub-Api-Version": "2022-11-28"}


def open_issue(owner, repo, title, login):
    response = requests.post(
        f"{API}/repos/{owner}/{repo}/issues",
        headers=HEADERS,
        json={"title": title, "assignee": login},
        timeout=10,
    )
    return response.json()["number"]


def reassign(owner, repo, number, person):
    body = {"assignee": person}
    requests.patch(f"{API}/repos/{owner}/{repo}/issues/{number}", headers=HEADERS, json=body, timeout=10)


def report_empty_shelf():
    requests.post(
        "https://api.github.com/repos/acme/shop/issues",
        headers=HEADERS,
        json={"assignee": "octocat", "title": "Empty shelf"},
        timeout=10,
    )


def unassign(owner, repo, number):
    requests.patch(
        f"{API}/repos/{owner}/{repo}/issues/{number}", headers=HEADERS, json={"assignee": None}, timeout=10
    )


def open_with_extras(owner, repo, login, extra):
    requests.post(
        f"{API}/repos/{owner}/{repo}/issues", headers=HEADERS, json={**extra, "assignee": login}, timeout=10
    )


def owner_of(owner, repo, number):
    issue = requests.get(f"{API}/repos/{owner}/{repo}/issues/{number}", headers=HEADERS, timeout=10).json()
    return issue["assignee"]["login"]
