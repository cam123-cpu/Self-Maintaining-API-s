from acmepay import AcmePay, Source


class Ledger:
    """Keeps our books in step with AcmePay."""

    def __init__(self, client: AcmePay) -> None:
        self._client = client
        self.entries: list[tuple[str, str]] = []

    def undo(self, refund_id: str) -> None:
        self._client.refunds.remove(refund_id)
        self.entries.append(("undo", refund_id))

    def refund(self, payment_id: str, refund_id: str) -> dict:
        return self._client.refunds.retrieve(payment_id, refund_id)

    def named(self, payment_id: str, refund_id: str) -> dict:
        return self._client.refunds.retrieve(payment_id=payment_id, refund_id=refund_id)

    def remove(self, refund_id: str) -> None:
        self.entries = [entry for entry in self.entries if entry[1] != refund_id]


def card(token: str) -> Source:
    return Source(token=token)
