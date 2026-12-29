"""A stand-in for the SDK. It takes the old and the new form of each call and refuses any mix of them."""

from dataclasses import dataclass


@dataclass
class Source:
    token: str


class PaymentSource(Source):
    pass


class Refunds:
    def __init__(self):
        self.gone = []

    def remove(self, refund_id):
        assert refund_id.startswith("re_")
        self.gone.append(refund_id)

    cancel = remove

    def retrieve(self, *args, payment_id=None, refund_id=None):
        if len(args) == 2:
            payment_id, refund_id = args
        elif len(args) == 1:
            (refund_id,) = args
        assert payment_id.startswith("pay_") and refund_id.startswith("re_")
        return {"payment": payment_id, "refund": refund_id}


class AcmePay:
    def __init__(self):
        self.refunds = Refunds()
