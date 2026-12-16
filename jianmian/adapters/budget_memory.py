"""Atomic demo budget; production persists the same lease semantics in SQLite."""
from __future__ import annotations

import threading
import time
import uuid

from ..ports.budget import BudgetLease


class InMemoryBudgetStore:
    def __init__(self, *, daily_tokens=60_000, window_seconds=86_400, global_tokens=200_000):
        self._daily, self._global, self._window = daily_tokens, global_tokens, window_seconds
        self._lock = threading.RLock()
        self._usage: dict[str, tuple[int, int]] = {}
        self._leases: dict[str, BudgetLease] = {}

    def _epoch(self):
        return int(time.time() // self._window)

    def _used(self, subject, epoch):
        used, recorded = self._usage.get(subject, (0, epoch))
        return used if recorded == epoch else 0

    def reserve(self, subject, tokens):
        with self._lock:
            epoch, tokens = self._epoch(), max(1, tokens)
            if self._used(subject, epoch) + tokens > self._daily:
                return None
            if self._used("__global__", epoch) + tokens > self._global:
                return None
            for key in (subject, "__global__"):
                self._usage[key] = (self._used(key, epoch) + tokens, epoch)
            lease = BudgetLease(leaseId=uuid.uuid4().hex, subject=subject,
                                reservedTokens=tokens, createdAt=time.time())
            self._leases[lease.leaseId] = lease.model_copy(deep=True)
            self.purge()
            return lease

    def settle(self, lease, spent_tokens):
        with self._lock:
            current = self._leases.get(lease.leaseId)
            if current is None or current.state != "reserved":
                return current or lease
            epoch, spent = int(current.createdAt // self._window), max(0, spent_tokens)
            delta = spent - current.reservedTokens
            if epoch == self._epoch():
                for key in (current.subject, "__global__"):
                    self._usage[key] = (max(0, self._used(key, epoch) + delta), epoch)
            current.spentTokens, current.state = spent, "settled"
            lease.spentTokens, lease.state = spent, "settled"
            return current

    def release(self, lease):
        self.settle(lease, 0)

    def used(self, subject):
        with self._lock:
            return self._used(subject, self._epoch())

    def remaining(self, subject):
        return max(0, self._daily - self.used(subject))

    def purge(self):
        epoch = self._epoch()
        self._usage = {k: v for k, v in self._usage.items() if v[1] == epoch}
        self._leases = {k: v for k, v in self._leases.items()
                        if int(v.createdAt // self._window) == epoch}


class UnlimitedBudgetStore:
    """BYOK costs belong to the user; server concurrency still applies."""
    is_unlimited = True

    def reserve(self, subject, tokens):
        return BudgetLease(leaseId="unlimited", subject=subject, reservedTokens=tokens)

    def settle(self, lease, spent_tokens):
        lease.spentTokens, lease.state = spent_tokens, "settled"
        return lease

    def release(self, lease):
        lease.state = "released"

    def used(self, subject):
        return 0
