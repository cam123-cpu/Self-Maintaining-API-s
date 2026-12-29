from collections.abc import Callable
from typing import Any


class Payments:
    def __init__(self, transport: Callable[..., dict[str, Any]]) -> None:
        self._transport = transport

    def retrieve(self, payment_id: str) -> dict[str, Any]:
        return self._transport("GET", f"/payments/{payment_id}", None)

    def risk_score(self, payment_id: str) -> float:
        return self.retrieve(payment_id)["risk_score"]
