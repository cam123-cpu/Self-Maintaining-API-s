import stripe


def is_reversal(item):
    return isinstance(item, stripe.Reversal)


def amount(item: "int", reversal: stripe.Reversal) -> int:
    return item - reversal.amount


def first(items) -> list[stripe.Reversal]:
    return items[:1]
