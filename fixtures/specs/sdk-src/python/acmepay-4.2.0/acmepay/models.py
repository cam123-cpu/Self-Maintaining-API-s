from dataclasses import dataclass


@dataclass
class Source:
    """A card or bank account token."""

    token: str
