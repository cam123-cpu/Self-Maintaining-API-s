from typing import Any, Optional


class CustomerService:
    def retrieve(
        self,
        customer: str,
        /,
        params: Optional[dict[str, Any]] = None,
        options: Optional[dict[str, Any]] = None,
    ) -> Any: ...

    def update(
        self,
        customer: str,
        /,
        params: Optional[dict[str, Any]] = None,
        options: Optional[dict[str, Any]] = None,
    ) -> Any: ...

    def delete(
        self,
        customer: str,
        /,
        params: Optional[dict[str, Any]] = None,
        options: Optional[dict[str, Any]] = None,
    ) -> Any: ...
