"""GitHub calls of the triage bot. Größe und Umlaute sind Absicht. 🍿"""

import requests

API = "https://api.github.com"
HEADERS = {"X-GitHub-Api-Version": "2022-11-28"}


def open_issue(repo, title, login):
    """Öffnet ein Ticket: „Regal leer“."""
    owner = "acme-snacks"
    response = requests.post(
        f"{API}/repos/{owner}/{repo}/issues",
        headers=HEADERS,
        json={"title": f"🍿 {title}", "assignee": login},  # one person per shelf
        timeout=10,
    )
    return response.json()["number"]


def hand_over(repo, number, login):
    body = {"assignee": login, "state": "open"}
    requests.patch(f"{API}/repos/acme-snacks/{repo}/issues/{number}", headers=HEADERS, json=body, timeout=10)


def calls_left():
    data = requests.get(f"{API}/rate_limit", headers=HEADERS, timeout=10).json()
    return data["rate"]["remaining"]
