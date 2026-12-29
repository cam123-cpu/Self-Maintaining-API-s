from typing import Any


class Customer:
    id: str

    @classmethod
    def retrieve(cls, id: str, **params: Any) -> "Customer": ...
