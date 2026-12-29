import requests


def remaining():
    data = requests.get(
        "https://api.github.com/rate_limit", headers={"X-GitHub-Api-Version": "2026-03-10"}, timeout=10
    ).json()
    return data["resources"]["core"]["remaining"]
