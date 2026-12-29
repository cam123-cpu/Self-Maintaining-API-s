from dataclasses import dataclass


@dataclass
class PaymentSource:
    """A card or bank account token."""

    token: str
