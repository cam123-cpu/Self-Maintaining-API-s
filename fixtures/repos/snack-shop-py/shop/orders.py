"""Order lines. The word `source` here is where a snack comes from."""


def line(name, cents, source="kitchen"):
    return {"name": name, "cents": cents, "source": source}


def total(lines):
    return sum(item["cents"] for item in lines)
