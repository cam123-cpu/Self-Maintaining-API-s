import logging

import requests

TRACKER = "https://tracker.example/api"


def to_row(task):
    return {"title": task.title, "assignee": task.owner}


def open_ticket(owner, repo, login):
    requests.post(f"{TRACKER}/repos/{owner}/{repo}/issues", json={"assignee": login}, timeout=10)


def label(owner, repo, login):
    requests.post(
        f"https://api.github.com/repos/{owner}/{repo}/labels", json={"name": "for", "assignee": login}, timeout=10
    )


def explain():
    logging.info("the field \"assignee\" is set on POST https://api.github.com/repos/acme/shop/issues")


def assignee(rows):
    return [row["assignee"] for row in rows]
