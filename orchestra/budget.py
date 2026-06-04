"""Token budgeting.

The orchestrator gets a total budget, reserves a slice for the final compose
step, and divides the rest across children. Spend is tracked centrally and a
**reservation** mechanism makes the pre-flight gate atomic, so concurrent
workers in the same fan-out layer can't all pass a stale ``remaining`` and
collectively overspend the pool.

The cap is enforced as a *gate*: a worker reserves its estimated output budget
before calling the backend and is skipped if the pool can't cover it. Reserved
output is reconciled against actual usage once the call returns. (Prompt tokens
are charged as spent but not pre-reserved, so a single call's own input can
still nudge the pool slightly negative — the gate prevents *starting* work on an
exhausted pool, which is what bounds total spend.)
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .types import TokenUsage


@dataclass
class BudgetManager:
    total: int
    reserve_for_compose: int = 0
    _spent: TokenUsage = field(default_factory=TokenUsage)
    _reserved: int = 0

    def allocate(self, n_children: int) -> int:
        """Even per-child budget out of the *live* headroom after the compose
        reserve. Based on ``remaining`` (not ``total``) so tokens already spent
        by planning aren't double-counted as available."""
        available = max(0, self.remaining - self.reserve_for_compose)
        return max(1, available // max(1, n_children))

    def charge(self, usage: TokenUsage) -> None:
        self._spent = self._spent + usage

    def try_reserve(self, tokens: int) -> bool:
        """Atomically reserve ``tokens`` of the free pool, or return False.

        Atomic under the single-threaded event loop: there is no ``await``
        between the check and the decrement, so concurrent workers can't both
        reserve the same headroom."""
        if self.available < tokens:
            return False
        self._reserved += tokens
        return True

    def release(self, tokens: int) -> None:
        """Release a prior reservation (after the actual usage is charged)."""
        self._reserved = max(0, self._reserved - tokens)

    def can_afford(self, tokens: int) -> bool:
        """Whether at least ``tokens`` of *free* (unspent, unreserved) budget remain."""
        return self.available >= tokens

    @property
    def spent(self) -> TokenUsage:
        return self._spent

    @property
    def remaining(self) -> int:
        """Tokens left against the cap (spent only)."""
        return self.total - self._spent.total

    @property
    def available(self) -> int:
        """Free pool: what's left after both spend and outstanding reservations."""
        return self.total - self._spent.total - self._reserved


__all__ = ["BudgetManager"]
