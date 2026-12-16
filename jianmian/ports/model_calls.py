"""One metering path for every business use case; no content logging."""
from __future__ import annotations

import threading
from contextvars import ContextVar

from ..domain import errors
from ..ports.model import estimate_tokens

budget_subject: ContextVar[str] = ContextVar("budget_subject", default="")


class ModelCallGate:
    def __init__(self, limit: int):
        self.limit = limit
        self.active = 0
        self._lock = threading.Lock()

    def __enter__(self):
        with self._lock:
            if self.active >= self.limit:
                raise errors.DomainError("model_busy", "模型服务繁忙，请稍后重试", status=503, retryable=True)
            self.active += 1
        return self

    def __exit__(self, *args):
        with self._lock:
            self.active -= 1


async def generate_metered(model, budget, subject, request):
    """Preauthorize every possible attempt; ambiguous failures retain the reserve.

    A malformed/truncated paid response is still paid. Cancelled HTTP calls can
    also finish at the supplier, so cancellation never refunds a dispatched call.
    """
    from contextlib import nullcontext

    gate = getattr(model, "call_gate", None)
    with gate if gate is not None else nullcontext():
        estimated = (estimate_tokens(str(request.inputs)) + request.maxTokens + 500) * (
            getattr(model, "_max_retries", 0) + 1
        )
        lease = budget.reserve(budget_subject.get() or subject, estimated)
        if lease is None:
            raise errors.budget_exhausted("服务体验额度已用完；可稍后重试或使用自己的 Key")
        try:
            result = await model.generate(request)
        except BaseException:
            budget.settle(lease, estimated)
            raise
        spent = result.usage.totalTokens
        budget.settle(lease, estimated if result.usagePending or not spent else spent)
        return result
