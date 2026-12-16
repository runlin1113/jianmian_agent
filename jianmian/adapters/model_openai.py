"""通用 OpenAI 兼容适配器（一套代码接十几家厂商）。

差异全部由 `domain.model_providers.ProviderSpec` 描述：
端点、鉴权头名、是否支持 JSON 模式、`max_tokens` 还是 `max_completion_tokens`。

安全与工程约束（沿用原 DeepSeek 适配器，未放宽）：
- Key 只在构造参数与请求头里存在，绝不回传、绝不写日志、绝不进错误信息；
- Key 先做换行符与长度校验，避免请求头注入；
- 单次超时 + 仅网络/429/5xx 做带抖动的有限重试，401/403/404 不重试；
- `finish_reason=length` 明确标记截断，不套用半截数据；
- 超时可能已被上游计费 → `usagePending=True`。
"""

from __future__ import annotations

import asyncio
import json
import random
import time
from typing import Any

import httpx

from ..domain.model_providers import KEY_MAX_LEN, ProviderSpec, pick_model
from ..ports.model import (
    ModelCapabilities,
    ModelProvider,
    ModelRequest,
    ModelResult,
    ModelUsage,
    finish_reason_type,
)
from ..prompts.registry import render_prompt

#: 错误码（前端按码给中文提示，不展示上游原文）
ERR_INVALID_KEY = "invalid_key"
ERR_FORBIDDEN = "forbidden"
ERR_QUOTA = "quota_exhausted"
ERR_MODEL_NOT_FOUND = "model_not_found"
ERR_RATE_LIMITED = "rate_limited"
ERR_UPSTREAM = "upstream_error"
ERR_TIMEOUT = "timeout"
ERR_NETWORK = "network_error"
ERR_BAD_JSON = "invalid_json_or_truncated"

#: 粗略价格（元 / 千 token），仅用于演示期成本可见，真实账单以厂商为准
_PRICING_CNY_PER_1K: tuple[tuple[str, tuple[float, float]], ...] = (
    ("deepseek-reasoner", (0.004, 0.016)),
    ("deepseek", (0.001, 0.002)),
    ("gpt-4o-mini", (0.001, 0.004)),
    ("gpt-4o", (0.018, 0.072)),
    ("gpt-4.1-mini", (0.003, 0.012)),
    ("gpt-4.1", (0.014, 0.056)),
    ("claude", (0.021, 0.105)),
    ("glm-4-flash", (0.0, 0.0)),
    ("glm", (0.004, 0.016)),
    ("qwen-max", (0.02, 0.06)),
    ("qwen", (0.0008, 0.002)),
    ("moonshot", (0.012, 0.012)),
    ("llama", (0.0006, 0.0008)),
    ("mistral", (0.008, 0.024)),
    ("doubao", (0.0008, 0.002)),
    ("baichuan", (0.008, 0.008)),
)

_STATUS_TO_CODE = {
    400: "bad_request",
    401: ERR_INVALID_KEY,
    402: ERR_QUOTA,
    403: ERR_FORBIDDEN,
    404: ERR_MODEL_NOT_FOUND,
    413: "payload_too_large",
    422: "bad_request",
    429: ERR_RATE_LIMITED,
}

#: 面向用户的中文说明（不转述上游原文，避免把 Key 或内部信息带出来）
_CODE_MESSAGES = {
    "missing_key": "还没填 Key：先粘贴厂商控制台里的 Key 再测试",
    ERR_INVALID_KEY: "Key 无效或已过期，请到厂商控制台重新复制",
    ERR_FORBIDDEN: "这个 Key 没有该模型的权限（可能未开通或被限），请检查厂商后台",
    ERR_QUOTA: "额度不足：请到厂商后台充值或开通该模型",
    ERR_MODEL_NOT_FOUND: "厂商没有这个模型名，请换一个模型或检查接入点 ID",
    ERR_RATE_LIMITED: "请求太频繁，等十几秒再试",
    ERR_UPSTREAM: "厂商服务暂时异常，稍后重试",
    ERR_TIMEOUT: "连接超时：可能是网络出口到该厂商不通",
    ERR_NETWORK: "连不上这个厂商的地址（可能是网络出口或代理拦截），换一家或检查代理设置",
    "bad_request": "厂商认为请求参数不合法（多为模型名或 max_tokens 不匹配）",
    ERR_BAD_JSON: "模型返回的不是合法 JSON（可能被截断），已丢弃本次结果",
}


def describe_error(code: str | None) -> str:
    if not code:
        return ""
    if code.startswith("upstream_status_"):
        return _CODE_MESSAGES[ERR_UPSTREAM]
    return _CODE_MESSAGES.get(code, "调用模型失败")


def _price(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    for prefix, (inp, out) in _PRICING_CNY_PER_1K:
        if prefix in model.lower():
            return round(prompt_tokens / 1000 * inp + completion_tokens / 1000 * out, 6)
    return round(prompt_tokens / 1000 * 0.002 + completion_tokens / 1000 * 0.008, 6)


def validate_key(api_key: str, *, keyless: bool) -> str:
    """Key 只做两件事：拒绝换行（请求头注入）与超长（头膨胀）。"""
    key = (api_key or "").strip()
    if keyless:
        return key
    if not key:
        raise ValueError("缺少模型 Key")
    if any(ch in key for ch in "\r\n\x00"):
        raise ValueError("Key 含非法字符")
    if len(key) > KEY_MAX_LEN:
        raise ValueError("Key 过长")
    return key


class OpenAICompatProvider(ModelProvider):
    """按 `ProviderSpec` 驱动的 OpenAI 兼容实现。"""

    def __init__(
        self,
        api_key: str,
        spec: ProviderSpec,
        *,
        base_url: str | None = None,
        model: str | None = None,
        allowed_models: tuple[str, ...] | None = None,
        timeout: float = 45.0,
        max_retries: int = 2,
        transport: httpx.AsyncBaseTransport | None = None,
        strict_models: bool = False,
    ) -> None:
        self.spec = spec
        self.name = spec.id
        self._api_key = validate_key(api_key, keyless=spec.keyless)
        self._base_url = (base_url or spec.base_url).rstrip("/")
        self._default_model = spec.default_model
        self._requested_model = model
        self._strict = strict_models
        self._allowed = allowed_models or spec.model_ids
        self._timeout = timeout
        self._max_retries = max_retries
        self._transport = transport
        self.capabilities = ModelCapabilities(
            nativeToolCalling=False,
            jsonMode=spec.json_mode,
            jsonSchema=False,
            vision=False,
            streaming=False,
            maxContextTokens=65_536,
        )

    # ---- 选型 ------------------------------------------------------------
    def _pick_model(self, requested: str | None) -> str:
        name = requested or self._requested_model
        if self._strict and name not in self._allowed:
            return self._default_model
        return pick_model(self.spec, name, strict=self._strict) or self._default_model

    # ---- 请求构造 --------------------------------------------------------
    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.spec.auth_style == "api-key":
            headers["api-key"] = self._api_key
        elif self.spec.auth_style == "x-api-key":
            headers["x-api-key"] = self._api_key
        elif self._api_key:  # keyless 本地端点不带 Authorization，避免网关拒收空 Bearer
            headers["Authorization"] = f"Bearer {self._api_key}"
        for name, value in self.spec.extra_headers:
            headers[name] = value
        return headers

    def _payload(self, request: ModelRequest, model: str, *, json_mode: bool) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": model,
            "messages": [],
            "temperature": request.temperature,
            self.spec.max_tokens_field: min(request.maxTokens, 3000),
            "stream": False,
        }
        system, user, version = render_prompt(request.task, request.inputs)
        payload["messages"] = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]
        if json_mode and self.spec.json_mode:
            payload["response_format"] = {"type": "json_object"}
        return payload

    def _endpoint(self) -> str:
        return f"{self._base_url}/chat/completions"

    # ---- 主流程 ----------------------------------------------------------
    async def generate(self, request: ModelRequest) -> ModelResult:
        model = self._pick_model(request.model)
        _, _, version = render_prompt(request.task, request.inputs)
        payload = self._payload(request, model, json_mode=True)

        last_error: str | None = None
        for attempt in range(self._max_retries + 1):
            try:
                async with httpx.AsyncClient(
                    timeout=self._timeout, transport=self._transport
                ) as client:
                    resp = await client.post(self._endpoint(), json=payload, headers=self._headers())
                if resp.status_code in {429, 500, 502, 503, 504}:
                    last_error = f"upstream_status_{resp.status_code}"
                    if attempt < self._max_retries:
                        await asyncio.sleep(0.4 * (2**attempt) + random.uniform(0, 0.3))
                        continue
                    return self._fail(model, version, _STATUS_TO_CODE.get(resp.status_code, ERR_UPSTREAM))
                if resp.status_code >= 400:
                    # 参数/权限问题不重试，也不把上游原文抛给用户
                    return self._fail(
                        model,
                        version,
                        _STATUS_TO_CODE.get(resp.status_code, f"upstream_status_{resp.status_code}"),
                    )
                result = self._parse(resp, model, version)
                result.usagePending = attempt > 0
                return result
            except httpx.TimeoutException as exc:
                last_error = type(exc).__name__
                if attempt < self._max_retries:
                    await asyncio.sleep(0.4 * (2**attempt) + random.uniform(0, 0.3))
                    continue
                result = self._fail(model, version, ERR_TIMEOUT)
                result.usagePending = True  # 超时可能已被上游计费
                return result
            except httpx.TransportError as exc:
                # NetworkError / ProxyError / UnsupportedProtocol 都在这里：
                # 系统代理返回 502 时抛的是 ProxyError，只捕 NetworkError 会漏成 500
                last_error = type(exc).__name__
                if attempt < self._max_retries:
                    await asyncio.sleep(0.4 * (2**attempt) + random.uniform(0, 0.3))
                    continue
                return self._fail(model, version, ERR_NETWORK)
        return self._fail(model, version, last_error or ERR_UPSTREAM)

    def _parse(self, resp: httpx.Response, model: str, version: str) -> ModelResult:
        try:
            body = resp.json()
        except ValueError:
            return self._fail(model, version, ERR_BAD_JSON)
        choice = (body.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        content = message.get("content") or ""
        finish = finish_reason_type(choice.get("finish_reason"))
        usage_raw = body.get("usage") or {}
        prompt_tokens = int(usage_raw.get("prompt_tokens") or 0)
        completion_tokens = int(usage_raw.get("completion_tokens") or 0)

        structured: dict[str, Any] | None = None
        if finish != "length" and content.strip():
            structured = _extract_json(content)
        return ModelResult(
            ok=structured is not None,
            structured=structured,
            text=content,
            usage=ModelUsage(
                promptTokens=prompt_tokens,
                completionTokens=completion_tokens,
                totalTokens=int(usage_raw.get("total_tokens") or prompt_tokens + completion_tokens),
                costCny=_price(model, prompt_tokens, completion_tokens),
            ),
            finishReason=finish,
            model=model,
            provider=self.name,
            promptVersion=version,
            error=None if structured is not None else ERR_BAD_JSON,
        )

    def _fail(self, model: str, version: str, code: str) -> ModelResult:
        return ModelResult(
            ok=False,
            finishReason="error",
            error=code,
            model=model,
            provider=self.name,
            promptVersion=version,
        )

    # ---- 测试连接（供 /api/model/probe 用） -------------------------------
    async def probe(self, model: str | None = None) -> dict[str, Any]:
        """发一次最小请求，只判「能不能用」，不产生任何结构化输出。"""
        target = self._pick_model(model)
        payload = {
            "model": target,
            "messages": [{"role": "user", "content": "ping"}],
            self.spec.max_tokens_field: 8,
            "stream": False,
        }
        started = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=min(self._timeout, 20.0), transport=self._transport) as client:
                resp = await client.post(self._endpoint(), json=payload, headers=self._headers())
        except httpx.TimeoutException:
            return self._probe_result(target, started, ERR_TIMEOUT)
        except httpx.TransportError:
            # 包含 NetworkError 与 ProxyError：代理 502 必须变成可读提示，不能 500
            return self._probe_result(target, started, ERR_NETWORK)
        latency = int((time.perf_counter() - started) * 1000)
        if resp.status_code >= 400:
            code = _STATUS_TO_CODE.get(resp.status_code, f"upstream_status_{resp.status_code}")
            return self._probe_result(target, started, code, latency=latency)
        try:
            body = resp.json()
        except ValueError:
            return self._probe_result(target, started, ERR_UPSTREAM, latency=latency)
        # 少数网关 HTTP 200 但体内报错
        if body.get("error"):
            return self._probe_result(target, started, ERR_UPSTREAM, latency=latency)
        return {
            "ok": True,
            "provider": self.name,
            "model": str(body.get("model") or target),
            "latencyMs": latency,
            "errorCode": None,
            "message": "连通正常，可以开始改写",
        }

    def _probe_result(
        self, model: str, started: float, code: str, *, latency: int | None = None
    ) -> dict[str, Any]:
        return {
            "ok": False,
            "provider": self.name,
            "model": model,
            "latencyMs": latency if latency is not None else int((time.perf_counter() - started) * 1000),
            "errorCode": code,
            "message": describe_error(code),
        }


def _extract_json(content: str) -> dict[str, Any] | None:
    """先按标准 JSON 解析；少数厂商会包 ```json 围栏，兜一层。"""
    text = content.strip()
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        pass
    if "```" in text:
        body = text.split("```")
        for chunk in body:
            candidate = chunk.strip()
            if candidate.startswith("json"):
                candidate = candidate[4:].strip()
            if candidate.startswith("{") and candidate.endswith("}"):
                try:
                    parsed = json.loads(candidate)
                    if isinstance(parsed, dict):
                        return parsed
                except json.JSONDecodeError:
                    continue
    return None
