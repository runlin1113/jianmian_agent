"""适配器工厂：按配置装配具体实现。

编排层/应用层只拿端口，不知道背后是 mock 还是 deepseek、SQLite 还是内存。
换实现 = 改这里一行，不改业务。
"""

from __future__ import annotations

from ..config import Settings
from ..ports.budget import BudgetStore
from ..ports.model import ModelProvider
from ..ports.parser import ParserAdapter
from ..ports.search import SearchProvider
from ..ports.store import RunStore
from .budget_memory import InMemoryBudgetStore
from ..config import ALLOWED_MODELS
from .model_deepseek import DeepSeekProvider
from .model_openai import OpenAICompatProvider
from .model_mock import MockModelProvider
from .parser_docx import DocxParser
from .parser_pdf import PdfParser
from .search_local import LocalJobSearchProvider
from .store_memory import InMemoryRunStore
from .web_fetch import JdUrlFetcher, RemoteSearchProvider


class ModelNotConfigured(Exception):
    """配置要求真实模型但没有 Key：明确报错，不静默降级为假数据。"""


def build_model_provider(
    settings: Settings,
    *,
    byok: str | None = None,
    provider: str | None = None,
    model: str | None = None,
) -> ModelProvider:
    """按厂商构造适配器。

    BYOK 只用于**本次请求**，不写日志、不进状态、不持久化。
    真正的选型与端点解析在 `application/container.py`；这个工厂是给
    脚本/测试用的轻量入口，规则与容器保持一致（端点只从注册表来）。
    """
    from ..domain.model_providers import get_provider, pick_model

    spec = get_provider(provider or settings.model_provider)
    if spec is None or spec.id == "mock":
        return MockModelProvider(settings.model_name)
    key = (byok or settings.owner_key or "").strip()
    if not key and not spec.keyless:
        raise ModelNotConfigured("未配置模型 Key")
    base_url = spec.base_url
    if spec.id == "deepseek" and settings.model_base_url:
        base_url = settings.model_base_url
    return OpenAICompatProvider(
        key,
        spec,
        base_url=base_url,
        model=pick_model(spec, model or settings.model_name, strict=True),
        allowed_models=ALLOWED_MODELS if spec.id == "deepseek" else spec.model_ids,
        timeout=settings.model_timeout_seconds,
        max_retries=settings.model_max_retries,
        strict_models=True,
    )


def build_run_store(settings: Settings) -> RunStore:
    return InMemoryRunStore(max_events=settings.max_events_per_run)


def build_budget_store(settings: Settings) -> BudgetStore:
    return InMemoryBudgetStore(daily_tokens=settings.daily_token_budget)


def build_job_provider(settings: Settings) -> SearchProvider:
    if settings.web_search_enabled:
        remote = RemoteSearchProvider()
        if remote.available:
            return remote
    return LocalJobSearchProvider(settings.job_db_path)


def build_parsers() -> dict[str, ParserAdapter]:
    return {"pdf": PdfParser(), "docx": DocxParser()}


def build_jd_fetcher(settings: Settings) -> JdUrlFetcher:
    return JdUrlFetcher(timeout=settings.web_fetch_timeout)
