from collections.abc import Callable
from typing import Any

from acmepay.payments import Payments
from acmepay.refunds import Refunds

Transport = Callable[[str, str, dict[str, Any] | None], dict[str, Any]]


class AcmePay:
    """Client. `transport` sends one request; tests pass their own."""

    payments: Payments
    refunds: Refunds

    def __init__(self, api_key: str, transport: Transport) -> None:
        self.payments = Payments(transport)
        self.refunds = Refunds(transport)
