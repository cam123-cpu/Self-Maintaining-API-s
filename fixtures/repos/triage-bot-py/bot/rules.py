"""Who looks after which shelf."""

SHELVES = {"chips": "maria", "getränke": "jürgen"}


def assignment(shelf):
    return {"shelf": shelf, "assignee": SHELVES.get(shelf, "maria"), "rate": 1}
