"""Release regressions: integrity, costs, request identity, and evidence."""

import time

import pytest
from starlette.requests import Request

from jianmian.adapters.budget_memory import InMemoryBudgetStore
from jianmian.adapters.store_memory import InMemoryRunStore
from jianmian.api.guards import client_ip
from jianmian.application.runs import RunService
from jianmian.domain import errors
from jianmian.domain.jd import match_requirements
from jianmian.domain.resume import ResumeDocument
from jianmian.ports.store import RunRecord


def record(run_id="r", **kwargs):
    return RunRecord(id=run_id, sessionId="s", expiresAt=time.time() + 1800, **kwargs)


def test_full_store_preserves_running_work():
    store = InMemoryRunStore(max_runs=2)
    store.create(record("a"))
    store.create(record("b"))
    with pytest.raises(errors.DomainError, match="容量"):
        store.create(record("c"))
    assert store.get("a") and store.get("b")
    assert store.get("c") is None


def test_resume_keeps_cumulative_limits_and_context():
    state = RunService._rebuild_state(None, record(snapshot={
        "toolCalls": 8, "formatRepairs": 2, "compressAttempts": 1,
        "steps": ["build"], "warnings": [{"code": "fact"}], "elapsedMs": 4500,
    }))
    assert (state.tool_calls, state.format_repairs, state.compress_attempts) == (8, 2, 1)
    assert state.steps == ["build"]
    assert state.warnings == [{"code": "fact"}]
    assert state.elapsed() >= 4.5


def test_budget_actual_usage_and_idempotent_finalization():
    budget = InMemoryBudgetStore(daily_tokens=100)
    lease = budget.reserve("s", 10)
    budget.settle(lease, 30)
    assert budget.used("s") == 30
    budget.settle(lease, 30)
    budget.release(lease)
    assert budget.used("s") == 30
    released = budget.reserve("s", 10)
    budget.release(released)
    budget.release(released)
    assert budget.used("s") == 30


def test_untrusted_forwarded_header_does_not_change_identity():
    request = Request({"type": "http", "headers": [(b"x-forwarded-for", b"1.2.3.4")],
                       "client": ("8.8.8.8", 123)})
    assert client_ip(request) == "8.8.8.8"


def test_configured_proxy_chain_uses_first_untrusted_address():
    from jianmian.config import Settings
    req = Request({"type": "http", "headers": [(b"x-forwarded-for", b"198.51.100.7, 10.0.0.5")],
                   "client": ("10.0.0.2", 123)})
    req.scope["app"] = type("App", (), {"state": type("State", (), {"services": type("Services", (), {
        "container": type("Container", (), {"settings": Settings(trusted_proxies=("10.0.0.0/8",))})()
    })()})()})()
    assert client_ip(req) == "198.51.100.7"


def test_terminal_work_copy_is_actually_removed_at_ttl():
    store = InMemoryRunStore()
    item = record(status="ready")
    store.create(item)
    assert store.purge_expired(item.expiresAt + 1) == 1
    assert store.get(item.id) is None


def test_sqlite_budget_survives_restart_and_caps_concurrent_users(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    from jianmian.adapters.budget_sqlite import SqliteBudgetStore
    path = tmp_path / "budget.sqlite3"
    budget = SqliteBudgetStore(path, daily_tokens=100, global_tokens=50)
    with ThreadPoolExecutor(max_workers=6) as pool:
        leases = list(pool.map(lambda i: budget.reserve(str(i), 10), range(10)))
    assert sum(lease is not None for lease in leases) == 5
    restarted = SqliteBudgetStore(path, daily_tokens=100, global_tokens=50)
    assert restarted.used("__global__") == 50
    lease = next(item for item in leases if item)
    restarted.settle(lease, 20)
    budget.settle(lease, 20)
    budget.release(lease)
    assert restarted.used("__global__") == 60


def test_ambiguous_paid_model_failures_are_not_refunded():
    import asyncio

    from jianmian.ports.model import ModelRequest, ModelResult, ModelUsage
    from jianmian.ports.model_calls import generate_metered
    class PaidFailure:
        async def generate(self, request):
            return ModelResult(ok=False, usage=ModelUsage(totalTokens=37))
    budget = InMemoryBudgetStore(daily_tokens=2000)
    result = asyncio.run(generate_metered(PaidFailure(), budget, "s", ModelRequest(task="test", maxTokens=10)))
    assert result.ok is False
    assert budget.used("s") == 37


@pytest.mark.parametrize("text", ["没有使用过 Python。", "I have not used Python.", "计划学习 Python。"])
def test_jd_does_not_treat_negation_or_future_plan_as_experience(text):
    doc = ResumeDocument.model_validate({"id": "r", "modules": [
        {"id": "p", "type": "project", "order": 1, "data": {"desc": text}},
    ]})
    result = match_requirements([{"line": "熟悉 Python", "terms": ["Python"]}], doc)[0]
    assert result.status == "missing"
    assert result.evidence == []


def test_interview_action_score_does_not_reward_explicit_negation():
    from jianmian.domain.interview import _has_action
    assert not _has_action("我没有负责接口实现")
    assert not _has_action("我 never built 服务")
    assert _has_action("我负责接口实现")


def test_rate_limit_capacity_never_clears_active_identity_buckets():
    from jianmian.security.limits import TokenBucketLimiter
    limiter = TokenBucketLimiter(per_minute=1, burst=1)
    limiter._max_buckets = 1
    assert limiter.allow("first", now=100)[0]
    assert not limiter.allow("second", now=101)[0]
    assert not limiter.allow("first", now=101)[0]


def test_production_settings_reject_mock_models_and_invalid_proxy_ranges(monkeypatch):
    from jianmian.config import Settings
    monkeypatch.setenv("JIANMIAN_SESSION_SECRET", "s" * 40)
    with pytest.raises(ValueError, match="mock"):
        Settings(env="prod", budget_db_path="/tmp/b.sqlite", metrics_token="m" * 40,
                 allow_local_model=False, model_provider="mock").validate_runtime()
    with pytest.raises(ValueError, match="CIDR"):
        Settings(env="test", trusted_proxies=("proxy-name",)).validate_runtime()
