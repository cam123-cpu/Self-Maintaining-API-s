"""AcmePay's API in memory. It is as strict as each version of the real contract."""

OLD, NEW = "2026-01-15", "2026-10-01"
FIELDS = {
    ("payments", OLD): {"amount", "note", "source", "payment_method"},
    ("payments", NEW): {"amount", "note", "payment_method"},
    ("payment-links", OLD): {"amount", "expires_in"},
    ("payment-links", NEW): {"amount", "expires_at"},
}


class FakeAcmePay:
    def __init__(self):
        self.payments = []

    def __call__(self, method, url, headers, body):
        base = "https://api.acmepay.example/v1/"
        assert url.startswith(base), url
        version = headers["AcmePay-Version"]
        resource, _, ident = url.removeprefix(base).partition("/")
        if method == "GET":
            shown = [self._show(payment, version) for payment in self.payments]
            return shown[int(ident)] if ident else {"data": shown, "has_more": False}
        extra = set(body) - FIELDS[resource, version]
        assert not extra, f"unknown fields {extra} in version {version}"
        if resource == "payment-links":
            return {"id": "link_1", "url": f"https://pay.example/{body['amount']}"}
        token = body.get("payment_method") or body.get("source")
        assert token, "no payment method"
        self.payments.append({"id": str(len(self.payments)), "amount": body["amount"], "token": token})
        return self._show(self.payments[-1], version)

    def _show(self, payment, version):
        fee = payment["amount"] // 50
        shown = {"id": payment["id"], "amount": payment["amount"], "charges": {"fee": fee}}
        return {**shown, "fee": fee} if version == OLD else shown
