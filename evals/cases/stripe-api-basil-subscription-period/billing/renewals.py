import os

import requests

API = "https://api.stripe.com/v1"


def subscription(subscription_id):
    response = requests.get(
        f"{API}/subscriptions/{subscription_id}", auth=(os.environ["STRIPE_KEY"], ""), timeout=10
    )
    return response.json()


def renews_at(subscription_id):
    found = requests.get(
        f"{API}/subscriptions/{subscription_id}", auth=(os.environ["STRIPE_KEY"], ""), timeout=10
    ).json()
    return found["current_period_end"]


def item_ends(found):
    return [item["current_period_end"] for item in found["items"]["data"]]


def cached(row):
    return row["current_period_start"]
