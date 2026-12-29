import requests

from shop.payments import API, HEADERS


def share(amount, seconds=3600):
    """A payment link that stops working after some seconds."""
    body = {"amount": amount, "expires_in": seconds}
    return requests.post(f"{API}/payment-links", headers=HEADERS, json=body, timeout=10).json()["url"]
