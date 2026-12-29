from typing import Any

from stripe._reversal import Reversal


class Transfer:
    id: str

    @classmethod
    def retrieve_reversal(cls, transfer: str, id: str, **params: Any) -> Reversal: ...
