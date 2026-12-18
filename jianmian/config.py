"""集中配置。

所有可能因部署形态而变化的量都在这里，且全部可通过环境变量覆盖：
本地隐私档、课程演示档、公开多人档只需改环境变量，不改代码。

注意：模型 Key 只从服务端环境变量读取，**不**进入任何返回体、日志或前端状态。
"""

from __future__ import annotations

import ipaddress
import os
import secrets
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from .domain.model_providers import DEFAULT_BYOK_PROVIDERS

BASE_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = BASE_DIR / "apps" / "web"
KNOWLEDGE_DIR = BASE_DIR / "knowledge" / "jobs"


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "").strip() or default)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "").strip() or default)
    except ValueError:
        return default


def _env_list(name: str, default: tuple[str, ...]) -> tuple[str, ...]:
    raw = os.getenv(name)
    if raw is None:
        return default
    items = tuple(part.strip().lower() for part in raw.replace(";", ",").split(",") if part.strip())
    return items or default


#: 服务端用**站长自己的 Key** 时允许转发的模型白名单（防止客户端指定最贵的模型烧额度）。
#: 用户自带 Key 时不走白名单：费用由用户承担，新模型不该等本程序发版才能用。
ALLOWED_MODELS: tuple[str, ...] = ("deepseek-chat", "deepseek-reasoner")


@dataclass(frozen=True)
class Settings:
    """不可变配置快照。测试通过 `Settings(...)` 直接构造替身。"""

    app_name: str = "简面智能体 · Demo"
    env: str = field(default_factory=lambda: os.getenv("JIANMIAN_ENV", "demo"))
    debug: bool = field(default_factory=lambda: _env_bool("JIANMIAN_DEBUG", False))
    max_runs: int = field(default_factory=lambda: _env_int("JIANMIAN_MAX_RUNS", 500))
    max_runs_per_session: int = field(default_factory=lambda: _env_int("JIANMIAN_SESSION_RUNS", 5))
    max_model_concurrency: int = field(default_factory=lambda: _env_int("JIANMIAN_MODEL_CONCURRENCY", 4))
    global_daily_tokens: int = field(default_factory=lambda: _env_int("JIANMIAN_GLOBAL_DAILY_TOKENS", 200_000))
    budget_db_path: str = field(default_factory=lambda: os.getenv("JIANMIAN_BUDGET_DB", ""))
    trusted_proxies: tuple[str, ...] = field(default_factory=lambda: _env_list("JIANMIAN_TRUSTED_PROXIES", ()))
    metrics_token: str = field(default_factory=lambda: os.getenv("JIANMIAN_METRICS_TOKEN", ""))
    workers: int = field(default_factory=lambda: _env_int("WEB_CONCURRENCY", 1))

    def validate_runtime(self) -> None:
        """Fail closed on production misconfiguration before accepting traffic."""
        if min(self.max_runs, self.max_runs_per_session, self.max_model_concurrency,
               self.daily_token_budget, self.global_daily_tokens, self.run_ttl_seconds) < 1:
            raise ValueError("容量、预算和 TTL 必须为正整数")
        if self.workers != 1:
            raise ValueError("当前运行态只支持一个 worker；多实例需要共享运行存储、租约和 CAS")
        try:
            for proxy in self.trusted_proxies:
                ipaddress.ip_network(proxy, strict=False)
        except ValueError as exc:
            raise ValueError("JIANMIAN_TRUSTED_PROXIES 必须是有效的 IP 或 CIDR 列表") from exc
        if self.model_timeout_seconds <= 0 or self.run_budget_seconds <= 0 or self.model_max_retries < 0:
            raise ValueError("模型超时与任务预算必须为正数，重试次数不能为负数")
        if self.env == "prod":
            if not os.getenv("JIANMIAN_SESSION_SECRET") or len(self.session_secret) < 32:
                raise ValueError("生产环境必须配置至少 32 字符的 JIANMIAN_SESSION_SECRET")
            if self.debug or not self.budget_db_path or not self.metrics_token:
                raise ValueError("生产环境必须关闭 debug 并配置持久预算库和监控密钥")
            if self.allow_local_model:
                raise ValueError("公开服务必须设置 JIANMIAN_ALLOW_LOCAL_MODEL=0")
            if len(self.metrics_token) < 32:
                raise ValueError("生产监控密钥至少需要 32 字符")
            if self.model_provider == "mock":
                raise ValueError("生产环境不能使用 mock 模型；请配置供应商并验证真实模型质量")

    # ---- 模型 ----
    # 真实供应商为默认值；离线 mock 必须由部署者显式启用，避免用户误以为答案来自真实模型。
    # deepseek / openai / moonshot / zhipu / qwen / siliconflow / … 见 domain/model_providers.py
    model_provider: str = field(default_factory=lambda: os.getenv("JIANMIAN_MODEL_PROVIDER", "deepseek"))
    model_name: str = field(default_factory=lambda: os.getenv("JIANMIAN_MODEL_NAME", "deepseek-chat"))
    model_base_url: str = field(
        default_factory=lambda: os.getenv("JIANMIAN_MODEL_BASE_URL", "https://api.deepseek.com")
    )
    owner_key: str | None = field(default_factory=lambda: os.getenv("JIANMIAN_OWNER_KEY") or None)
    allow_byok: bool = field(default_factory=lambda: _env_bool("JIANMIAN_ALLOW_BYOK", True))
    model_timeout_seconds: float = field(default_factory=lambda: _env_float("JIANMIAN_MODEL_TIMEOUT", 45.0))
    model_max_retries: int = field(default_factory=lambda: _env_int("JIANMIAN_MODEL_RETRIES", 2))

    # ---- BYOK 可选厂商（只决定"下拉里出现哪些"，不涉及密钥）----
    byok_providers: tuple[str, ...] = field(
        default_factory=lambda: _env_list("JIANMIAN_BYOK_PROVIDERS", DEFAULT_BYOK_PROVIDERS)
    )
    #: 本地 Ollama 之类无需 Key 的端点：默认允许（只连 127.0.0.1，不是用户给的 URL）
    allow_local_model: bool = field(default_factory=lambda: _env_bool("JIANMIAN_ALLOW_LOCAL_MODEL", True))
    #: 自定义兼容端点：**只能由运维配置**，前端传 URL 一律丢弃（否则服务端就成了 SSRF 代理）
    custom_base_url: str | None = field(default_factory=lambda: os.getenv("JIANMIAN_CUSTOM_BASE_URL") or None)
    custom_model: str = field(default_factory=lambda: os.getenv("JIANMIAN_CUSTOM_MODEL", ""))
    #: 无开关：只要配了 custom_base_url，就校验它必须是 https + 公网地址
    custom_allowed_hosts: tuple[str, ...] = field(
        default_factory=lambda: _env_list("JIANMIAN_CUSTOM_HOSTS", ())
    )

    # ---- 编排上限（第 8.3 节，待压测的初始保护值）----
    max_tool_calls_per_run: int = field(default_factory=lambda: _env_int("JIANMIAN_MAX_TOOL_CALLS", 8))
    max_format_repairs: int = field(default_factory=lambda: _env_int("JIANMIAN_MAX_FORMAT_REPAIRS", 2))
    max_compress_attempts: int = field(default_factory=lambda: _env_int("JIANMIAN_MAX_COMPRESS", 2))
    run_budget_seconds: float = field(default_factory=lambda: _env_float("JIANMIAN_RUN_BUDGET", 120.0))
    min_font_pt: float = field(default_factory=lambda: _env_float("JIANMIAN_MIN_FONT_PT", 10.5))

    # ---- 运行状态与事件 TTL（第 13.2 节）----
    run_ttl_seconds: int = field(default_factory=lambda: _env_int("JIANMIAN_RUN_TTL", 1800))
    event_ttl_seconds: int = field(default_factory=lambda: _env_int("JIANMIAN_EVENT_TTL", 900))
    max_events_per_run: int = field(default_factory=lambda: _env_int("JIANMIAN_MAX_EVENTS", 400))

    # ---- 上传边界 ----
    max_upload_bytes: int = field(default_factory=lambda: _env_int("JIANMIAN_MAX_UPLOAD_BYTES", 10 * 1024 * 1024))
    max_pdf_pages: int = field(default_factory=lambda: _env_int("JIANMIAN_MAX_PDF_PAGES", 40))

    # ---- 会话与限流 ----
    session_secret: str = field(
        default_factory=lambda: os.getenv("JIANMIAN_SESSION_SECRET") or secrets.token_urlsafe(32)
    )
    session_cookie: str = "jm_sid"
    csrf_header: str = "x-jm-csrf"
    rate_limit_per_minute: int = field(default_factory=lambda: _env_int("JIANMIAN_RATE_PER_MIN", 40))
    rate_limit_burst: int = field(default_factory=lambda: _env_int("JIANMIAN_RATE_BURST", 12))
    daily_token_budget: int = field(default_factory=lambda: _env_int("JIANMIAN_DAILY_TOKENS", 60_000))
    #: 预算/配额设施缺失时，站长 Key 路径必须关闭（第 13.1 节）
    require_budget_infra: bool = field(default_factory=lambda: _env_bool("JIANMIAN_REQUIRE_BUDGET", True))

    # ---- 联网检索 ----
    web_search_enabled: bool = field(default_factory=lambda: _env_bool("JIANMIAN_WEB_SEARCH", False))
    web_fetch_timeout: float = field(default_factory=lambda: _env_float("JIANMIAN_WEB_TIMEOUT", 8.0))

    # ---- 公共岗位库 ----
    job_db_path: str = field(
        default_factory=lambda: os.getenv("JIANMIAN_JOB_DB", str(BASE_DIR / "knowledge" / "jobs.sqlite3"))
    )

    #: 对外公开来源（如 https://demo.example.com）。部署在会重写 Host 的反向代理后面时，
    #: 浏览器发来的 Origin 与后端看到的 Host 不一致，CSRF 来源校验会误拒；显式配置后放行这一来源。
    public_origin: str = field(
        default_factory=lambda: os.getenv("JIANMIAN_PUBLIC_ORIGIN", "").strip().rstrip("/")
    )

    # ---- 前端 ----
    web_dir: Path = WEB_DIR

    def public_view(self) -> dict:
        """可安全下发给前端的配置子集（绝不含密钥）。"""
        return {
            "appName": self.app_name,
            "env": self.env,
            "modelProvider": self.model_provider,
            "modelName": self.model_name,
            "ownerModelReady": bool(self.owner_key) or self.model_provider.lower() == "mock",
            "allowByok": self.allow_byok,
            "byokProviders": list(self.byok_providers),
            "allowLocalModel": self.allow_local_model,
            "customEndpointReady": bool(self.custom_base_url),
            "webSearchEnabled": self.web_search_enabled,
            "minFontPt": self.min_font_pt,
            "maxUploadBytes": self.max_upload_bytes,
            "maxPdfPages": self.max_pdf_pages,
            "maxToolCallsPerRun": self.max_tool_calls_per_run,
            "maxCompressAttempts": self.max_compress_attempts,
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    """测试用：让环境变量改动生效。"""
    get_settings.cache_clear()
