"""A stand-in for the SDK. IDs work by position in every version, and by keyword only in the old one."""


class TransferReversal:
    pass


Reversal = TransferReversal


class Service:
    def __init__(self, prefix, keyword):
        self.prefix, self.keyword = prefix, keyword

    def retrieve(self, *args, params=None, **kwargs):
        (ident,) = args or (kwargs.pop(self.keyword),)
        assert not kwargs and ident.startswith(self.prefix), (ident, kwargs)
        return {"id": ident, "email": f"{ident}@shop.example", **(params or {})}

    update = retrieve


class StripeClient:
    def __init__(self):
        self.v1 = self
        self.customers = Service("cus_", "customer")
        self.payment_intents = Service("pi_", "intent")
