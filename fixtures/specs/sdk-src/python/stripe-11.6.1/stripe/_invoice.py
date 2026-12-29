from typing import Any


class Invoice:
    amount_due: int
    id: str

    @classmethod
    def create_preview(cls, **params: Any) -> "Invoice": ...

    @classmethod
    def upcoming(cls, **params: Any) -> "Invoice": ...
