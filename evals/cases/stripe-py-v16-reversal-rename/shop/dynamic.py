import stripe


def load():
    return getattr(stripe, "Reversal")
