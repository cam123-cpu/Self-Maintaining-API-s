"""The hard spending cap of one run (docs/ARCHITECTURE.md section 5)."""

import secrets
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from sma.errors import BudgetExceeded
from sma.interfaces import StopCheck


@dataclass(frozen=True)
class CallInfo:
    """What we keep about a model call. Never prompt or reply text."""

    role: str
    model: str
    request_hash: str
    stop_reason: str
    input_tokens: int
    output_tokens: int


class Ledger(Protocol):
    """Durable record of money, written before it can be spent."""

    def reserve(self, call_id: str, worst_case_micro_usd: int) -> None: ...

    def settle(self, call_id: str, actual_micro_usd: int) -> None: ...

    def describe(self, call_id: str, info: CallInfo) -> None: ...


@runtime_checkable
class DescribesCalls(Protocol):
    def describe(self, reservation_id: str, info: CallInfo) -> None: ...


class RunBudget:
    """Implements `contracts.Budget`. `check_stop` runs before each reservation, so a cancelled run or the
    kill switch stops the next model call."""

    def __init__(
        self,
        limit_micro_usd: int,
        *,
        spent_micro_usd: int = 0,
        ledger: Ledger | None = None,
        check_stop: StopCheck | None = None,
    ) -> None:
        self._limit = limit_micro_usd
        self._spent = spent_micro_usd
        self._held: dict[str, int] = {}
        self._ledger = ledger
        self._check_stop = check_stop

    @property
    def remaining_micro_usd(self) -> int:
        return max(0, self._limit - self._spent - sum(self._held.values()))

    def reserve(self, worst_case_micro_usd: int) -> str:
        if self._check_stop is not None:
            self._check_stop()
        if worst_case_micro_usd <= 0:
            raise ValueError("a reservation must be positive")
        if worst_case_micro_usd > self.remaining_micro_usd:
            raise BudgetExceeded(
                f"the next call could cost {worst_case_micro_usd} micro-dollars "
                f"and {self.remaining_micro_usd} are left"
            )
        call_id = f"call_{secrets.token_hex(8)}"
        if self._ledger is not None:
            self._ledger.reserve(call_id, worst_case_micro_usd)
        self._held[call_id] = worst_case_micro_usd
        return call_id

    def settle(self, reservation_id: str, actual_micro_usd: int) -> None:
        if actual_micro_usd < 0:
            raise ValueError("a cost cannot be negative")
        del self._held[reservation_id]
        self._spent += actual_micro_usd
        if self._ledger is not None:
            self._ledger.settle(reservation_id, actual_micro_usd)

    def describe(self, reservation_id: str, info: CallInfo) -> None:
        if self._ledger is not None:
            self._ledger.describe(reservation_id, info)
