from typing import Any

from stripe._transfer_reversal import TransferReversal


class Transfer:
    id: str

    @classmethod
    def retrieve_reversal(cls, transfer: str, id: str, **params: Any) -> TransferReversal: ...
