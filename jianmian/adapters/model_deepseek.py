"""DeepSeek 适配器（薄壳）。

真正干活的是 `model_openai.OpenAICompatProvider` —— DeepSeek 就是一家
OpenAI 兼容厂商。这里保留旧名字与旧构造签名，是为了：

- 不破坏既有调用方与文档里的说法；
- 让"接第一家厂商"的代码读起来仍然具体，而不是一上来就在通用层里找参数。

新增厂商请直接用 `OpenAICompatProvider(spec=...)`，不要再复制这个文件。
"""

from __future__ import annotations

import httpx

from ..domain.model_providers import get_provider, require_provider
from .model_openai import OpenAICompatProvider

#: 兼容旧引用（真实计费以厂商账单为准，这里只做演示期成本可见）
PRICING_CNY_PER_1K: dict[str, tuple[float, float]] = {
    "deepseek-chat": (0.001, 0.002),
    "deepseek-reasoner": (0.004, 0.016),
}


class DeepSeekProvider(OpenAICompatProvider):
    name = "deepseek"

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = "https://api.deepseek.com",
        default_model: str = "deepseek-chat",
        allowed_models: tuple[str, ...] = ("deepseek-chat", "deepseek-reasoner"),
        timeout: float = 45.0,
        max_retries: int = 2,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        spec = get_provider("deepseek") or require_provider(None)
        super().__init__(
            api_key,
            spec,
            base_url=base_url,
            model=default_model,
            allowed_models=allowed_models,
            timeout=timeout,
            max_retries=max_retries,
            transport=transport,
            strict_models=True,
        )
