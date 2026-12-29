from typing import Any, Optional


class PaymentIntentService:
    def retrieve(
        self,
        intent: str,
        /,
        params: Optional[dict[str, Any]] = None,
        options: Optional[dict[str, Any]] = None,
    ) -> Any: ...

    def cancel(
        self,
        intent: str,
        /,
        params: Optional[dict[str, Any]] = None,
        options: Optional[dict[str, Any]] = None,
    ) -> Any: ...
