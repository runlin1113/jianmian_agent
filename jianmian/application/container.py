"""依赖装配（composition root）。

整个应用只有这里知道"哪个实现对应哪个端口"。换成 Redis、换成真实模型、
换成外部岗位库，都只改这个文件，其余层不动。

三种部署形态由配置区分，代码同一份：
- 本地隐私档：mock 模型 + 有界内存 + 不联网；
- 课程演示档：站长 Key + 有界内存 + 种子岗位库；
- 公开多人档：需要 TTL 共享存储与独立预算（端口不变，换实现）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ..adapters.budget_memory import InMemoryBudgetStore, UnlimitedBudgetStore
from ..adapters.budget_sqlite import SqliteBudgetStore
from ..adapters.model_mock import MockModelProvider
from ..adapters.model_openai import OpenAICompatProvider
from ..adapters.parser_docx import DocxParser
from ..adapters.parser_pdf import PdfParser
from ..adapters.search_local import LocalJobSearchProvider
from ..adapters.store_memory import InMemoryRunStore
from ..config import ALLOWED_MODELS, Settings
from ..domain import errors
from ..domain.model_providers import (
    ProviderSpec,
    get_provider,
    pick_model,
    safe_model_name,
)
from ..ports.budget import BudgetStore
from ..ports.model import ModelProvider
from ..ports.model_calls import ModelCallGate
from ..ports.parser import ParserAdapter
from ..security.limits import TokenBucketLimiter
from ..security.net import UnsafeUrl, assert_public_http_url
from ..security.session import SessionSigner
from ..workflows.tools import build_registry


@dataclass
class AppContainer:
    settings: Settings
    store: InMemoryRunStore
    budget: BudgetStore
    unlimited_budget: UnlimitedBudgetStore
    signer: SessionSigner
    limiter: TokenBucketLimiter
    job_provider: LocalJobSearchProvider
    parsers: dict[str, ParserAdapter] = field(default_factory=dict)
    registry: object | None = None
    model_gate: ModelCallGate = field(default_factory=lambda: ModelCallGate(4))

    # ---- 按请求解析模型 ------------------------------------------------
    def resolve_byok(
        self, provider: str | None, model: str | None
    ) -> tuple[ProviderSpec, str, str]:
        """把「厂商 id + 模型名」解析成 (规格, 模型, 端点)。

        端点只可能来自三处：注册表、运维配置的 custom_base_url、本机 Ollama。
        **绝不会**采用浏览器传来的 URL —— 否则服务端会变成 SSRF 代理。
        """
        settings = self.settings
        requested = (provider or "").strip().lower()
        if requested:
            spec = get_provider(requested)
            if spec is None:
                raise errors.DomainError(
                    "unknown_provider",
                    f"不支持的模型厂商：{requested}",
                    status=400,
                )
        else:
            # 没指定厂商时：优先落到服务端默认的真实厂商，其次第一家可用的
            fallback = (settings.model_provider or "").strip().lower()
            spec = get_provider(fallback) if get_provider(fallback) else None
            if spec is None or spec.requires_admin_url:
                spec = get_provider(settings.byok_providers[0]) if settings.byok_providers else None
            if spec is None:
                raise errors.DomainError("no_provider", "没有可用的模型厂商", status=400)

        if spec.keyless:
            if not settings.allow_local_model:
                raise errors.DomainError(
                    "provider_disabled", "本地模型端点已被关闭", status=400
                )
            base_url = spec.base_url
        elif spec.requires_admin_url:
            base_url = self._custom_base_url()
        else:
            if spec.id not in settings.byok_providers:
                raise errors.DomainError(
                    "provider_disabled",
                    f"该厂商未在服务端开放：{spec.id}",
                    status=400,
                )
            base_url = spec.base_url

        chosen = pick_model(spec, model, strict=False)
        if not chosen and spec.requires_admin_url:
            chosen = safe_model_name(settings.custom_model) or ""
        if not chosen:
            raise errors.DomainError("model_required", "请填写模型名", status=400)
        return spec, chosen, base_url

    def _custom_base_url(self) -> str:
        raw = (self.settings.custom_base_url or "").strip().rstrip("/")
        if not raw:
            raise errors.DomainError(
                "custom_not_configured",
                "服务端未配置自定义端点（JIANMIAN_CUSTOM_BASE_URL），无法使用该厂商",
                status=400,
            )
        hosts = self.settings.custom_allowed_hosts
        try:
            # 不做 DNS 解析：地址来自运维的环境变量，不是用户输入，
            # 因此不存在"用户诱导解析到内网"的路径；解析留到真正发请求时由网络栈做。
            assert_public_http_url(raw, resolve=False)
        except UnsafeUrl as exc:
            raise errors.DomainError("unsafe_endpoint", f"自定义端点不可用：{exc}", status=400) from exc
        if hosts:
            hostname = raw.split("://", 1)[-1].split("/", 1)[0].split(":")[0].lower()
            if hostname not in hosts:
                raise errors.DomainError(
                    "endpoint_not_allowed", f"自定义端点 {hostname} 不在允许列表内", status=400
                )
        return raw

    def model_for(
        self, byok_key=None, provider=None, model=None,
    ) -> ModelProvider:
        adapter = self._model_for(byok_key, provider, model)
        adapter.call_gate = self.model_gate
        return adapter

    def _model_for(
        self,
        byok_key: str | None = None,
        provider: str | None = None,
        model: str | None = None,
    ) -> ModelProvider:
        """返回本次请求应使用的模型适配器。

        优先级：显式 BYOK > 服务端显式配置的 mock > 站长 Key。
        注意 BYOK **不受** `model_provider=mock` 影响 —— 用户自己的 Key 不该被
        服务端的离线开关挡掉，否则"用我自己的 Key"在默认部署里是个空开关。
        """
        settings = self.settings
        pinned = bool(provider and get_provider(provider))
        has_key = bool((byok_key or "").strip())
        if settings.allow_byok and (has_key or pinned):
            spec_guess = get_provider(provider) if pinned else None
            if pinned and not has_key and spec_guess is not None and not spec_guess.keyless:
                raise errors.DomainError(
                    "missing_key",
                    "还没填 Key：请粘贴厂商的 Key，或在设置里关掉「用我自己的 Key」",
                    status=400,
                )
            spec, model_id, base_url = self.resolve_byok(provider, model)
            return OpenAICompatProvider(
                (byok_key or "").strip(),
                spec,
                base_url=base_url,
                model=model_id,
                timeout=settings.model_timeout_seconds,
                max_retries=settings.model_max_retries,
                strict_models=False,
            )

        if (settings.model_provider or "").lower() == "mock":
            return MockModelProvider()

        spec = get_provider(settings.model_provider)
        if spec is None:
            raise errors.DomainError(
                "unknown_provider",
                f"服务端的模型厂商配置无法识别：{settings.model_provider}",
                status=503,
                retryable=False,
            )
        key = (settings.owner_key or "").strip()
        if not key and not spec.keyless:
            raise errors.DomainError(
                "model_unavailable",
                "服务端尚未配置模型密钥。请在个人设置填写自带 Key，或由部署管理员配置 JIANMIAN_OWNER_KEY。",
                status=503,
                retryable=False,
            )
        base_url = spec.base_url
        if spec.requires_admin_url:
            base_url = self._custom_base_url()
        elif settings.model_base_url and spec.id == "deepseek":
            # 兼容既有部署：deepseek 允许用 JIANMIAN_MODEL_BASE_URL 指向自建网关
            base_url = settings.model_base_url
        allowed = ALLOWED_MODELS if spec.id == "deepseek" else spec.model_ids
        return OpenAICompatProvider(
            key,
            spec,
            base_url=base_url,
            model=settings.model_name,
            allowed_models=tuple(allowed),
            timeout=settings.model_timeout_seconds,
            max_retries=settings.model_max_retries,
            strict_models=True,
        )

    async def probe_model(
        self, byok_key: str | None, provider: str | None, model: str | None
    ) -> dict:
        """测试连接：只发一次最小请求，不写任何状态、不留 Key。"""
        settings = self.settings
        if not settings.allow_byok:
            raise errors.DomainError("byok_disabled", "服务端未开放自带 Key", status=400)
        spec, model_id, base_url = self.resolve_byok(provider, model)
        key = (byok_key or "").strip()
        if not key and not spec.keyless:
            return {
                "ok": False,
                "provider": spec.id,
                "model": model_id,
                "latencyMs": 0,
                "errorCode": "missing_key",
                "message": "还没填 Key：先粘贴厂商控制台里的 Key 再测试",
            }
        adapter = OpenAICompatProvider(
            key,
            spec,
            base_url=base_url,
            model=model_id,
            timeout=min(settings.model_timeout_seconds, 20.0),
            max_retries=0,
            strict_models=False,
        )
        with self.model_gate:
            budget = self.budget_for(byok=True)
            lease = budget.reserve("probe", 256)
            try:
                return await adapter.probe(model_id)
            finally:
                budget.settle(lease, 256)

    def budget_for(self, *, byok: bool):
        """BYOK 走不计费通道：配额是站长的，不应该限制用户自己的 Key。"""
        return self.unlimited_budget if byok else self.budget


def build_container(settings: Settings | None = None) -> AppContainer:
    settings = settings or Settings()
    settings.validate_runtime()
    store = InMemoryRunStore(max_runs=settings.max_runs, max_events=settings.max_events_per_run)
    budget_args = dict(daily_tokens=settings.daily_token_budget, global_tokens=settings.global_daily_tokens)
    budget = (SqliteBudgetStore(settings.budget_db_path, **budget_args) if settings.budget_db_path
              else InMemoryBudgetStore(**budget_args))
    signer = SessionSigner(settings.session_secret)
    limiter = TokenBucketLimiter(
        per_minute=settings.rate_limit_per_minute, burst=settings.rate_limit_burst
    )
    job_path = Path(settings.job_db_path)
    if not job_path.parent.exists():
        job_path.parent.mkdir(parents=True, exist_ok=True)
    job_provider = LocalJobSearchProvider(job_path)
    parsers: dict[str, ParserAdapter] = {}
    for parser in (PdfParser(), DocxParser()):
        for ext in parser.supports:
            parsers[ext] = parser
    container = AppContainer(
        settings=settings,
        store=store,
        budget=budget,
        unlimited_budget=UnlimitedBudgetStore(),
        signer=signer,
        limiter=limiter,
        job_provider=job_provider,
        parsers=parsers,
        registry=build_registry(settings),
        model_gate=ModelCallGate(settings.max_model_concurrency),
    )
    return container
