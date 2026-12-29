from collections.abc import Callable
from typing import Any


class Refunds:
    def __init__(self, transport: Callable[..., dict[str, Any]]) -> None:
        self._transport = transport

    def remove(self, refund_id: str) -> dict[str, Any]:
        return self._transport("DELETE", f"/refunds/{refund_id}", None)

    def retrieve(self, payment_id: str, refund_id: str) -> dict[str, Any]:
        return self._transport("GET", f"/payments/{payment_id}/refunds/{refund_id}", None)
