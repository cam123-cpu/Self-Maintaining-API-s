import requests

API = "https://api.github.com"
HEADERS = {"X-GitHub-Api-Version": "2022-11-28"}


def merged_commit(owner, repo, number):
    pr = requests.get(f"{API}/repos/{owner}/{repo}/pulls/{number}", headers=HEADERS, timeout=10).json()
    return pr["merge_commit_sha"]


def title(owner, repo, number):
    pr = requests.get(f"{API}/repos/{owner}/{repo}/pulls/{number}", headers=HEADERS, timeout=10).json()
    return pr["title"]
