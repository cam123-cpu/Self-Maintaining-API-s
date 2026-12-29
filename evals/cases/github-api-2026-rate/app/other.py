import requests

BANK = "https://bank.example"


def price(row):
    return row["rate"] * row["hours"]


def bank_rate():
    return requests.get(f"{BANK}/rate_limit", timeout=10).json()["rate"]


def repo_rate(owner, repo):
    found = requests.get(f"https://api.github.com/repos/{owner}/{repo}", timeout=10).json()
    return found["rate"]


def search_left():
    limits = requests.get("https://api.github.com/rate_limit", timeout=10).json()
    return limits["resources"]["search"]["remaining"]


HELP = "read data[\"rate\"] from https://api.github.com/rate_limit"
