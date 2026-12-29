from stripe import Reversal as StripeReversal


def check(item):
    return isinstance(item, StripeReversal)
