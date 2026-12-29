import requests

API = "https://api.acmepay.example/v1"
HEADERS = {"AcmePay-Version": "2026-01-15"}


def charge(token, amount):
    body = {"amount": amount, "source": token}
    response = requests.post(f"{API}/payments", headers=HEADERS, json=body, timeout=10)
    return response.json()["id"]


def fee_for(payment_id):
    payment = requests.get(f"{API}/payments/{payment_id}", headers=HEADERS, timeout=10).json()
    return payment["fee"]


def total_fees():
    page = requests.get(f"{API}/payments", headers=HEADERS, timeout=10).json()
    return sum(payment["fee"] for payment in page["data"])
