import requests

API = "https://api.otherpay.example/v1"
HEADERS = {"OtherPay-Version": "2026-01-15"}


def charge(token, amount):
    body = {"amount": amount, "source": token}
    return requests.post(f"{API}/payments", headers=HEADERS, json=body, timeout=10).json()["id"]


def fee(payment_id):
    return requests.get(f"{API}/payments/{payment_id}", headers=HEADERS, timeout=10).json()["fee"]
