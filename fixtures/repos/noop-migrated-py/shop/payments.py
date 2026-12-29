import requests

API = "https://api.acmepay.example/v1"
HEADERS = {"AcmePay-Version": "2026-10-01"}


def charge(token, amount):
    body = {"amount": amount, "payment_method": token}
    return requests.post(f"{API}/payments", headers=HEADERS, json=body, timeout=10).json()["id"]


def fee(payment_id):
    payment = requests.get(f"{API}/payments/{payment_id}", headers=HEADERS, timeout=10).json()
    return payment["charges"]["fee"]


def is_refunded(refund_id):
    refund = requests.get(f"{API}/refunds/{refund_id}", headers=HEADERS, timeout=10).json()
    return refund["status"] == "done"
