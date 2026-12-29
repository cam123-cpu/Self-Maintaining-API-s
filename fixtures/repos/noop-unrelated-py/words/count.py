"""Count words. Nothing here talks to a payment provider."""

from collections import Counter


def count(text):
    return Counter(text.lower().split())


def source(text):
    return {"source": text, "fee": 0}
