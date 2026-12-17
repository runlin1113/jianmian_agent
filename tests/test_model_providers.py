"""多厂商模型接入（自带 Key）的回归测试。

覆盖三块：
1. 注册表本身：id 唯一、端点只走 https（本机 Ollama 除外）、默认模型在清单内；
2. 选型与边界：未知厂商、未开放厂商、自定义端点、Key 里的换行、模型名的安全字符集；
3. 适配器行为：鉴权头三种风格、JSON 模式开关、max_tokens 字段、状态码→错误码、
   `ProxyError` 归类为网络错误（曾经漏成 500）、Key 绝不出现在返回体里。
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import re

import httpx
import pytest

from jianmian.adapters.model_openai import (
    ERR_INVALID_KEY,
    ERR_MODEL_NOT_FOUND,
    ERR_NETWORK,
    ERR_RATE_LIMITED,
    OpenAICompatProvider,
    describe_error,
    validate_key,
)
from jianmian.application.container import build_container
from jianmian.config import Settings
from jianmian.domain import errors
from jianmian.domain.model_providers import (
    DEFAULT_BYOK_PROVIDERS,
    PROVIDERS,
    catalog,
    get_provider,
    pick_model,
    require_provider,
    safe_model_name,
)
from jianmian.ports.model import ModelRequest


def _settings(tmp_path, **overrides) -> Settings:
    base = dict(
        env="test",
        model_provider="mock",
        session_secret="test-secret-key-for-hmac-only",
        job_db_path=str(tmp_path / "jobs.sqlite3"),
        rate_limit_per_minute=10_000,
        rate_limit_burst=5_000,
        daily_token_budget=1_000_000,
    )
    base.update(overrides)
    return Settings(**base)


# ----------------------------------------------------------------------
# 注册表
# ----------------------------------------------------------------------
def test_registry_ids_are_unique_and_complete():
    ids = [p.id for p in PROVIDERS]
    assert len(ids) == len(set(ids))
    assert len(ids) >= 12, "至少覆盖十余家，避免'只能选一家'"
    assert {"deepseek", "openai", "moonshot", "zhipu", "qwen", "openrouter"} <= set(ids)


def test_every_provider_has_safe_endpoint_and_default_model():
    for spec in PROVIDERS:
        assert spec.label and spec.vendor
        if spec.id == "custom":
            assert spec.base_url == "" and spec.requires_admin_url
            continue
        if spec.keyless:
            # 本地端点必须是本机回环，不能是任意公网地址
            assert spec.base_url.startswith("http://127.0.0.1")
        else:
            assert spec.base_url.startswith("https://"), spec.id
        assert spec.default_model, spec.id
        if spec.models:
            assert spec.default_model in spec.model_ids, spec.id


def test_default_byok_set_excludes_local_and_custom():
    assert "ollama" not in DEFAULT_BYOK_PROVIDERS
    assert "custom" not in DEFAULT_BYOK_PROVIDERS
    assert "deepseek" in DEFAULT_BYOK_PROVIDERS


def test_catalog_respects_switches_and_never_leaks_secrets():
    spec = require_provider("deepseek")
    assert spec.base_url  # 端点对前端可见，这不是秘密

    only_deepseek = catalog(["deepseek"])
    assert [row["id"] for row in only_deepseek] == ["deepseek"]

    without_local = catalog(DEFAULT_BYOK_PROVIDERS, allow_local=False)
    assert "ollama" not in {row["id"] for row in without_local}

    with_local = catalog(DEFAULT_BYOK_PROVIDERS, allow_local=True, custom_ready=True)
    ids = {row["id"] for row in with_local}
    assert {"ollama", "custom"} <= ids
    for row in with_local:
        assert "apiKey" not in row and "key" not in row
        # keyHint 里的 "sk-…" 是格式提示（省略号），不能据此判为泄漏；
        # 真正的判据是没有任何 20 位以上的 token 形状字符串。
        assert not re.search(r"sk-[A-Za-z0-9]{20,}", json.dumps(row, ensure_ascii=False))
        assert set(row) == {
            "id",
            "label",
            "vendor",
            "baseUrl",
            "defaultModel",
            "models",
            "keyless",
            "keyHint",
            "docsUrl",
            "note",
            "customModel",
        }


# ----------------------------------------------------------------------
# 模型名与 Key 的边界
# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    "value",
    ["gpt-4o-mini", "Qwen/Qwen2.5-72B-Instruct", "doubao-pro-32k", "deepseek-ai/DeepSeek-V3", "qwen2.5:7b"],
)
def test_safe_model_name_accepts_real_world_names(value):
    assert safe_model_name(value) == value


@pytest.mark.parametrize(
    "value",
    ['gpt"; DROP TABLE', "model name with space", "mod\nel", "a" * 81, "'; rm -rf /", "", None],
)
def test_safe_model_name_rejects_garbage(value):
    assert safe_model_name(value) is None


def test_pick_model_strict_vs_byok():
    spec = require_provider("deepseek")
    # 站长 Key：白名单外的名字一律回落默认，避免烧额度
    assert pick_model(spec, "some-new-model", strict=True) == spec.default_model
    # 用户自带 Key：合法新模型直接用，不必等发版
    assert pick_model(spec, "some-new-model", strict=False) == "some-new-model"
    # 非法名字即使 BYOK 也回落
    assert pick_model(spec, "bad name;", strict=False) == spec.default_model


def test_validate_key_blocks_header_injection():
    assert validate_key("  sk-abc  ", keyless=False) == "sk-abc"
    for bad in ["sk-abc\r\nX-Injected: 1", "sk-abc\nX: 1", "sk\x00abc", "x" * 513]:
        with pytest.raises(ValueError):
            validate_key(bad, keyless=False)
    # 本地端点允许空 Key
    assert validate_key("", keyless=True) == ""


# ----------------------------------------------------------------------
# 容器选型
# ----------------------------------------------------------------------
def test_byok_works_even_when_server_is_mock(tmp_path):
    """回归：默认 mock 部署里「用我自己的 Key」曾经是个空开关。"""
    container = build_container(_settings(tmp_path))
    model = container.model_for("sk-test", "openai", "gpt-4o-mini")
    assert isinstance(model, OpenAICompatProvider)
    assert model.name == "openai"
    assert model._base_url == "https://api.openai.com/v1"
    assert model._pick_model(None) == "gpt-4o-mini"


def test_explicit_mock_setting_still_selects_mock(tmp_path):
    container = build_container(_settings(tmp_path))
    assert type(container.model_for(None)).__name__ == "MockModelProvider"


def test_missing_server_key_fails_closed_instead_of_using_mock(tmp_path):
    settings = _settings(tmp_path, model_provider="deepseek", owner_key=None)
    container = build_container(settings)
    with pytest.raises(errors.DomainError) as exc:
        container.model_for(None)
    assert exc.value.code == "model_unavailable"
    assert "Key" in exc.value.message


def test_settings_default_to_real_deepseek_provider():
    assert Settings().model_provider == "deepseek"


def test_unknown_provider_is_rejected(tmp_path):
    container = build_container(_settings(tmp_path))
    with pytest.raises(errors.DomainError) as exc:
        container.model_for("sk-test", "definitely-not-a-vendor", None)
    assert exc.value.code == "unknown_provider"
    assert exc.value.status == 400


def test_provider_outside_allowlist_is_rejected(tmp_path):
    container = build_container(_settings(tmp_path, byok_providers=("deepseek",)))
    with pytest.raises(errors.DomainError) as exc:
        container.model_for("sk-test", "openai", None)
    assert exc.value.code == "provider_disabled"


def test_local_model_can_be_switched_off(tmp_path):
    container = build_container(_settings(tmp_path, allow_local_model=False))
    with pytest.raises(errors.DomainError) as exc:
        asyncio.run(container.probe_model("", "ollama", None))
    assert exc.value.code == "provider_disabled"


def test_local_model_needs_no_key(tmp_path):
    container = build_container(_settings(tmp_path))
    model = container.model_for("", "ollama", "qwen2.5:7b")
    assert isinstance(model, OpenAICompatProvider)
    assert model._base_url == "http://127.0.0.1:11434/v1"
    assert model._headers().get("Authorization") is None


def test_custom_endpoint_requires_admin_config(tmp_path):
    container = build_container(_settings(tmp_path))
    with pytest.raises(errors.DomainError) as exc:
        container.model_for("sk-test", "custom", "my-model")
    assert exc.value.code == "custom_not_configured"


def test_custom_endpoint_rejects_private_address(tmp_path):
    container = build_container(_settings(tmp_path, custom_base_url="http://127.0.0.1:9000/v1"))
    with pytest.raises(errors.DomainError) as exc:
        container.model_for("sk-test", "custom", "my-model")
    assert exc.value.code == "unsafe_endpoint"


def test_custom_endpoint_accepts_public_https(tmp_path):
    container = build_container(_settings(tmp_path, custom_base_url="https://gateway.example.com/v1"))
    model = container.model_for("sk-test", "custom", "my-model")
    assert model._base_url == "https://gateway.example.com/v1"
    assert model._pick_model(None) == "my-model"


def test_custom_host_allowlist_is_enforced(tmp_path):
    container = build_container(
        _settings(
            tmp_path,
            custom_base_url="https://gateway.example.com/v1",
            custom_allowed_hosts=("another.example.com",),
        )
    )
    with pytest.raises(errors.DomainError) as exc:
        container.model_for("sk-test", "custom", "my-model")
    assert exc.value.code == "endpoint_not_allowed"


# ----------------------------------------------------------------------
# 适配器行为
# ----------------------------------------------------------------------
def _provider(spec_id="openai", key="sk-secret", handler=None, **kwargs):
    spec = require_provider(spec_id)
    transport = httpx.MockTransport(handler) if handler else None
    return OpenAICompatProvider(
        key, spec, transport=transport, max_retries=0, timeout=3, **kwargs
    )


def _ok_body(content: str = '{"text": "ok"}') -> dict:
    return {
        "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
        "model": "gpt-4o-mini",
    }


def test_bearer_auth_header():
    adapter = _provider()
    headers = adapter._headers()
    assert headers["Authorization"] == "Bearer sk-secret"


def test_api_key_style_header_does_not_use_bearer():
    """少数网关（如自建 Azure 代理）用 api-key 头，不能强发 Authorization。"""
    spec = dataclasses.replace(get_provider("openai"), auth_style="api-key")
    adapter = OpenAICompatProvider("k-123", spec, max_retries=0)
    headers = adapter._headers()
    assert headers["api-key"] == "k-123"
    assert "Authorization" not in headers


def test_x_api_key_style_header():
    spec = dataclasses.replace(get_provider("openai"), auth_style="x-api-key")
    adapter = OpenAICompatProvider("k-123", spec, max_retries=0)
    headers = adapter._headers()
    assert headers["x-api-key"] == "k-123"
    assert "Authorization" not in headers


def test_json_mode_follows_provider_spec():
    adapter = _provider()
    payload = adapter._payload(ModelRequest(task="build_modules", inputs={}), "gpt-4o-mini", json_mode=True)
    assert payload["response_format"] == {"type": "json_object"}
    assert payload["max_tokens"] == 1200
    # 少数厂商不支持 JSON 模式：不能硬塞 response_format
    spec = get_provider("mistral")
    object.__setattr__(spec, "json_mode", False)
    alt = OpenAICompatProvider("k", spec, max_retries=0)
    payload = alt._payload(ModelRequest(task="build_modules", inputs={}), "mistral-large-latest", json_mode=True)
    assert "response_format" not in payload


def test_generate_parses_structured_output():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json=_ok_body())

    adapter = _provider(handler=handler)
    result = asyncio.run(adapter.generate(ModelRequest(task="build_modules", inputs={})))
    assert result.ok and result.structured == {"text": "ok"}
    assert result.usage.promptTokens == 11
    assert seen["url"].endswith("/chat/completions")
    assert seen["auth"] == "Bearer sk-secret"


def test_fenced_json_is_recovered():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_body('```json\n{"text": "ok"}\n```'))

    adapter = _provider(handler=handler)
    result = asyncio.run(adapter.generate(ModelRequest(task="build_modules", inputs={})))
    assert result.ok and result.structured == {"text": "ok"}


@pytest.mark.parametrize(
    "status,expected",
    [(401, ERR_INVALID_KEY), (403, "forbidden"), (404, ERR_MODEL_NOT_FOUND), (429, ERR_RATE_LIMITED)],
)
def test_status_codes_map_to_readable_errors(status, expected):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"error": {"message": "upstream detail with sk-secret"}})

    adapter = _provider(handler=handler)
    result = asyncio.run(adapter.generate(ModelRequest(task="build_modules", inputs={})))
    assert not result.ok
    assert result.error == expected
    assert "sk-secret" not in (result.error or "") + (result.text or "")
    assert describe_error(expected)


def test_proxy_error_is_network_error_not_crash():
    """回归：httpx.ProxyError 不是 NetworkError，只捕后者会让接口 500。"""

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ProxyError("502 Bad Gateway")

    adapter = _provider(handler=handler)
    result = asyncio.run(adapter.generate(ModelRequest(task="build_modules", inputs={})))
    assert not result.ok and result.error == ERR_NETWORK


def test_probe_reports_success_and_latency():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_body())

    adapter = _provider(handler=handler)
    out = asyncio.run(adapter.probe("gpt-4o-mini"))
    assert out["ok"] is True
    assert out["provider"] == "openai"
    assert out["latencyMs"] >= 0
    assert "sk-secret" not in json.dumps(out)


def test_probe_reports_invalid_key_without_leaking_it():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "invalid_api_key"})

    adapter = _provider(handler=handler)
    out = asyncio.run(adapter.probe("gpt-4o-mini"))
    assert out["ok"] is False and out["errorCode"] == ERR_INVALID_KEY
    assert "sk-secret" not in json.dumps(out, ensure_ascii=False)


# ----------------------------------------------------------------------
# 接口层
# ----------------------------------------------------------------------
def test_providers_endpoint_lists_vendors(client):
    payload = client.get("/api/model/providers").json()
    ids = {row["id"] for row in payload["providers"]}
    assert {"deepseek", "openai", "moonshot", "qwen", "zhipu"} <= ids
    assert payload["allowByok"] is True
    assert payload["keyMaxLength"] == 512
    for row in payload["providers"]:
        assert "key" not in row and "apiKey" not in row


def test_probe_without_key_says_so(client, csrf):
    response = client.post("/api/model/probe", json={"provider": "openai"}, headers=csrf)
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False and body["errorCode"] == "missing_key"


def test_probe_unknown_provider_is_400(client, csrf):
    response = client.post(
        "/api/model/probe",
        json={"provider": "nope"},
        headers={**csrf, "x-jm-byok": "sk-x"},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "unknown_provider"


def test_key_with_newline_is_rejected_before_use(client, csrf):
    response = client.post(
        "/api/model/probe",
        json={"provider": "openai"},
        headers={**csrf, "x-jm-byok": "sk-x\r\nX-Injected: 1"},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_key"


def test_byok_can_be_disabled_by_env(services, tmp_path):
    from fastapi.testclient import TestClient

    from jianmian.api.app import create_app
    from jianmian.application.services import Services

    settings = _settings(tmp_path, allow_byok=False)
    built = Services.build(build_container(settings))
    app = create_app(services=built, settings=settings)
    try:
        with TestClient(app) as client:
            payload = client.get("/api/model/providers").json()
            assert payload["allowByok"] is False
            csrf = {"x-jm-csrf": client.get("/api/config").json()["csrfToken"]}
            response = client.post(
                "/api/model/probe",
                json={"provider": "openai"},
                headers={**csrf, "x-jm-byok": "sk-x"},
            )
            assert response.status_code == 400
            assert response.json()["error"]["code"] == "byok_disabled"
    finally:
        built.shutdown()
