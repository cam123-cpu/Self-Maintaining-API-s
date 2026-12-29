from collections.abc import Callable
from typing import Any


class Refunds:
    def __init__(self, transport: Callable[..., dict[str, Any]]) -> None:
        self._transport = transport

    def cancel(self, refund_id: str) -> dict[str, Any]:
        return self._transport("DELETE", f"/refunds/{refund_id}", None)

    def retrieve(self, refund_id: str, *, payment_id: str) -> dict[str, Any]:
        return self._transport("GET", f"/payments/{payment_id}/refunds/{refund_id}", None)
