import stripe


def is_reversal(item):
    return isinstance(item, stripe.TransferReversal)
