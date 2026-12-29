import requests

API = "https://api.github.com"
HEADERS = {"X-GitHub-Api-Version": "2022-11-28"}


def remaining():
    return requests.get(f"{API}/rate_limit", headers=HEADERS, timeout=10).json()["rate"]["remaining"]


def reset_time():
    response = requests.get(f"{API}/rate_limit", headers=HEADERS, timeout=10)
    data = response.json()
    return data["rate"]["reset"]


def core():
    limits = requests.get("https://api.github.com/rate_limit", headers=HEADERS, timeout=10).json()
    return limits["rate"]


def soft():
    answer = requests.get(f"{API}/rate_limit", headers=HEADERS, timeout=10).json()
    return answer.get("rate")


def by_name(name):
    values = requests.get(f"{API}/rate_limit", headers=HEADERS, timeout=10).json()
    return values[name]
