"""模型厂商注册表（纯数据，零 IO）。

为什么要这张表：用户想用「自己的 Key」，而自己的 Key 可能来自任何一个厂商。
如果每接一家就改一次适配器，代码会迅速变成一堆 if/else；所以把**端点、鉴权方式、
模型清单**这些差异全部收敛成数据，适配器只读表。

三条硬约束（比兼容性更重要）：

1. **base_url 永远由服务端决定。** 浏览器只能选厂商 id 和模型名。
   一旦允许客户端传 URL，服务端就变成了 SSRF 代理——「自定义端点」因此必须由
   运维用环境变量配置后才出现，不接受前端给的地址。
2. **预设厂商的端点写死在这里。** 新增一家只加一条 `ProviderSpec`，不动适配器。
3. **用户自带 Key 时允许手填模型名。** 新模型每周都在出现，不该逼用户等发版；
   费用由用户自己承担，服务端不替他省。用站长 Key 时仍走严格白名单，
   否则客户端可以指定最贵的模型烧站长的额度。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

#: 模型名的安全字符集：只允许字母数字与 . _ : / -（覆盖 Qwen/Qwen2.5-72B-Instruct 这类带斜杠的名字）
_MODEL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\-/]{0,79}$")

#: Key 的最大长度：防止有人把整段文本塞进请求头
KEY_MAX_LEN = 512


@dataclass(frozen=True)
class ModelOption:
    """下拉里的一个模型。`note` 用来写"这个模型要填接入点 ID"之类的例外。"""

    id: str
    label: str = ""
    note: str = ""


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    label: str
    vendor: str  # 国内 / 海外 / 本地 / 自定义
    base_url: str
    default_model: str
    models: tuple[ModelOption, ...] = field(default_factory=tuple)
    #: bearer（默认）| api-key（Azure/部分国内厂商用 api-key 头）| x-api-key（Anthropic 风格网关）
    auth_style: str = "bearer"
    auth_header: str = ""
    #: 是否支持 response_format={"type":"json_object"}；不支持就只能靠提示词约束 + 本地解析
    json_mode: bool = True
    #: 少数厂商（OpenAI 新模型）只认 max_completion_tokens
    max_tokens_field: str = "max_tokens"
    #: 不需要 Key 的本地端点
    keyless: bool = False
    #: base_url 由运维通过环境变量提供
    requires_admin_url: bool = False
    key_hint: str = "sk-…"
    docs_url: str = ""
    note: str = ""
    extra_headers: tuple[tuple[str, str], ...] = field(default_factory=tuple)

    @property
    def model_ids(self) -> tuple[str, ...]:
        return tuple(m.id for m in self.models)


# ----------------------------------------------------------------------
# 预设厂商
# ----------------------------------------------------------------------
#: 说明：模型清单只作下拉建议，不是白名单（BYOK 允许手填）。
#: 厂商改模型名时改这里一行即可，适配器与前端都不用动。
PROVIDERS: tuple[ProviderSpec, ...] = (
    ProviderSpec(
        id="deepseek",
        label="DeepSeek 深度求索",
        vendor="国内",
        base_url="https://api.deepseek.com",
        default_model="deepseek-chat",
        models=(
            ModelOption("deepseek-chat", "DeepSeek Chat（通用，便宜）"),
            ModelOption("deepseek-reasoner", "DeepSeek Reasoner（推理，较贵）"),
        ),
        key_hint="sk-…（platform.deepseek.com 获取）",
        docs_url="https://platform.deepseek.com/api_keys",
        note="国内直连最稳，长文改写性价比最高。",
    ),
    ProviderSpec(
        id="moonshot",
        label="月之暗面 Kimi",
        vendor="国内",
        base_url="https://api.moonshot.cn/v1",
        default_model="moonshot-v1-8k",
        models=(
            ModelOption("moonshot-v1-8k", "moonshot-v1-8k"),
            ModelOption("moonshot-v1-32k", "moonshot-v1-32k"),
            ModelOption("moonshot-v1-128k", "moonshot-v1-128k（超长上下文）"),
            ModelOption("kimi-k2-0711-preview", "kimi-k2（预览）"),
        ),
        key_hint="sk-…（platform.moonshot.cn 获取）",
        docs_url="https://platform.moonshot.cn/console/api-keys",
        note="上下文长，适合把整份简历+JD 一起丢进去。",
    ),
    ProviderSpec(
        id="zhipu",
        label="智谱 GLM",
        vendor="国内",
        base_url="https://open.bigmodel.cn/api/paas/v4",
        default_model="glm-4-flash",
        models=(
            ModelOption("glm-4-flash", "GLM-4-Flash（免费档）"),
            ModelOption("glm-4-air", "GLM-4-Air"),
            ModelOption("glm-4-plus", "GLM-4-Plus"),
            ModelOption("glm-4.6", "GLM-4.6"),
        ),
        key_hint="形如 xxxx.xxxxxxxx（bigmodel.cn 获取）",
        docs_url="https://open.bigmodel.cn/usercenter/apikeys",
        note="Key 是「id.secret」两段式，直接整段粘贴即可。",
    ),
    ProviderSpec(
        id="qwen",
        label="阿里云百炼 Qwen",
        vendor="国内",
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        default_model="qwen-plus",
        models=(
            ModelOption("qwen-turbo", "qwen-turbo（最快）"),
            ModelOption("qwen-plus", "qwen-plus（均衡）"),
            ModelOption("qwen-max", "qwen-max（最强）"),
            ModelOption("qwen3-max", "qwen3-max"),
        ),
        key_hint="sk-…（bailian.console.aliyun.com 获取）",
        docs_url="https://bailian.console.aliyun.com/",
        note="走百炼的 OpenAI 兼容模式，同一个 Key 也能调其它通义模型。",
    ),
    ProviderSpec(
        id="siliconflow",
        label="硅基流动 SiliconFlow",
        vendor="国内",
        base_url="https://api.siliconflow.cn/v1",
        default_model="Qwen/Qwen2.5-7B-Instruct",
        models=(
            ModelOption("Qwen/Qwen2.5-7B-Instruct", "Qwen2.5-7B（便宜）"),
            ModelOption("Qwen/Qwen2.5-72B-Instruct", "Qwen2.5-72B"),
            ModelOption("deepseek-ai/DeepSeek-V3", "DeepSeek-V3"),
        ),
        key_hint="sk-…（cloud.siliconflow.cn 获取）",
        docs_url="https://cloud.siliconflow.cn/account/ak",
        note="一个 Key 聚合多家开源模型，适合只想要一个账号的人。",
    ),
    ProviderSpec(
        id="volcengine",
        label="火山方舟 豆包",
        vendor="国内",
        base_url="https://ark.cn-beijing.volces.com/api/v3",
        default_model="doubao-pro-32k",
        models=(
            ModelOption("doubao-pro-32k", "doubao-pro-32k"),
            ModelOption("doubao-lite-32k", "doubao-lite-32k（便宜）"),
        ),
        key_hint="方舟控制台的 API Key",
        docs_url="https://console.volcengine.com/ark",
        note="模型名要填「推理接入点 ID」（ep-…）或已开通的模型名，否则会报 model_not_found。",
    ),
    ProviderSpec(
        id="baichuan",
        label="百川智能",
        vendor="国内",
        base_url="https://api.baichuan-ai.com/v1",
        default_model="Baichuan4-Air",
        models=(
            ModelOption("Baichuan4-Air", "Baichuan4-Air"),
            ModelOption("Baichuan4-Turbo", "Baichuan4-Turbo"),
        ),
        key_hint="sk-…（platform.baichuan-ai.com 获取）",
        docs_url="https://platform.baichuan-ai.com/console/apikey",
    ),
    ProviderSpec(
        id="openai",
        label="OpenAI",
        vendor="海外",
        base_url="https://api.openai.com/v1",
        default_model="gpt-4o-mini",
        models=(
            ModelOption("gpt-4o-mini", "GPT-4o mini（便宜）"),
            ModelOption("gpt-4o", "GPT-4o"),
            ModelOption("gpt-4.1-mini", "GPT-4.1 mini"),
            ModelOption("gpt-4.1", "GPT-4.1"),
        ),
        key_hint="sk-…（platform.openai.com 获取）",
        docs_url="https://platform.openai.com/api-keys",
        note="国内直连通常需要自备网络出口；连不上就用下面的兼容网关。",
    ),
    ProviderSpec(
        id="openrouter",
        label="OpenRouter（聚合网关）",
        vendor="海外",
        base_url="https://openrouter.ai/api/v1",
        default_model="openai/gpt-4o-mini",
        models=(
            ModelOption("openai/gpt-4o-mini", "GPT-4o mini"),
            ModelOption("anthropic/claude-3.5-sonnet", "Claude 3.5 Sonnet"),
            ModelOption("google/gemini-2.0-flash-001", "Gemini 2.0 Flash"),
            ModelOption("deepseek/deepseek-chat", "DeepSeek Chat"),
            ModelOption("qwen/qwen-2.5-72b-instruct", "Qwen2.5-72B"),
        ),
        key_hint="sk-or-v1-…（openrouter.ai/keys 获取）",
        docs_url="https://openrouter.ai/keys",
        note="一个 Key 访问几十家模型，模型名带 vendor 前缀（如 anthropic/…）。",
        extra_headers=(("HTTP-Referer", "http://localhost:8000"), ("X-Title", "简面 JianMian")),
    ),
    ProviderSpec(
        id="groq",
        label="Groq",
        vendor="海外",
        base_url="https://api.groq.com/openai/v1",
        default_model="llama-3.3-70b-versatile",
        models=(
            ModelOption("llama-3.3-70b-versatile", "Llama 3.3 70B"),
            ModelOption("qwen/qwen3-32b", "Qwen3 32B"),
        ),
        key_hint="gsk_…（console.groq.com 获取）",
        docs_url="https://console.groq.com/keys",
        note="速度极快，适合预览改写效果；质量略逊于一线模型。",
    ),
    ProviderSpec(
        id="mistral",
        label="Mistral AI",
        vendor="海外",
        base_url="https://api.mistral.ai/v1",
        default_model="mistral-large-latest",
        models=(
            ModelOption("mistral-large-latest", "Mistral Large"),
            ModelOption("mistral-small-latest", "Mistral Small（便宜）"),
        ),
        key_hint="…（console.mistral.ai 获取）",
        docs_url="https://console.mistral.ai/api-keys",
    ),
    ProviderSpec(
        id="ollama",
        label="本地 Ollama（无需 Key）",
        vendor="本地",
        base_url="http://127.0.0.1:11434/v1",
        default_model="qwen2.5:7b",
        models=(
            ModelOption("qwen2.5:7b", "qwen2.5:7b"),
            ModelOption("llama3.1:8b", "llama3.1:8b"),
            ModelOption("deepseek-r1:7b", "deepseek-r1:7b"),
        ),
        keyless=True,
        key_hint="无需 Key（留空即可）",
        docs_url="https://ollama.com/download",
        note="完全离线：模型跑在你自己机器上，简历不出本地。需先 ollama pull 对应模型。",
    ),
    ProviderSpec(
        id="custom",
        label="自定义（OpenAI 兼容）",
        vendor="自定义",
        base_url="",
        default_model="",
        models=(),
        requires_admin_url=True,
        key_hint="按你的网关要求填写",
        note="出于安全，端点地址只能由运维通过 JIANMIAN_CUSTOM_BASE_URL 配置，前端不可指定。",
    ),
)

PROVIDER_INDEX: dict[str, ProviderSpec] = {p.id: p for p in PROVIDERS}

#: 默认开放给 BYOK 的厂商（本地与自定义单列，由开关/环境变量控制）
DEFAULT_BYOK_PROVIDERS: tuple[str, ...] = tuple(
    p.id for p in PROVIDERS if not (p.keyless or p.requires_admin_url)
)


class ProviderError(ValueError):
    """厂商/模型选择不合法。路由层转成 400 contract_error。"""


def get_provider(provider_id: str | None) -> ProviderSpec | None:
    if not provider_id:
        return None
    return PROVIDER_INDEX.get(provider_id.strip().lower())


def require_provider(provider_id: str | None, *, fallback: str = "deepseek") -> ProviderSpec:
    spec = get_provider(provider_id) or get_provider(fallback)
    if spec is None:  # 理论上不会发生，除非注册表被改坏
        raise ProviderError("模型厂商注册表为空")
    return spec


def safe_model_name(value: str | None) -> str | None:
    """返回合法的模型名，否则 None（调用方回落到默认模型，不报错）。"""
    if not value:
        return None
    name = value.strip()
    return name if _MODEL_NAME_RE.match(name) else None


def pick_model(spec: ProviderSpec, requested: str | None, *, strict: bool) -> str:
    """选模型。

    strict=True（站长 Key）：必须落在注册表清单内，否则回落默认模型。
    strict=False（用户自带 Key）：合法名字直接用，允许厂商新模型先于本程序出现。
    """
    name = safe_model_name(requested)
    if name and not strict:
        return name
    if name and name in spec.model_ids:
        return name
    return spec.default_model


def catalog(
    enabled: tuple[str, ...] | list[str],
    *,
    allow_local: bool = False,
    custom_ready: bool = False,
) -> list[dict]:
    """下发给前端的厂商目录（不含任何密钥，纯展示 + 选型）。"""
    enabled_set = {str(x).strip().lower() for x in enabled}
    rows: list[dict] = []
    for spec in PROVIDERS:
        if spec.keyless and not allow_local:
            continue
        if spec.requires_admin_url and not custom_ready:
            continue
        if not (spec.keyless or spec.requires_admin_url) and spec.id not in enabled_set:
            continue
        rows.append(
            {
                "id": spec.id,
                "label": spec.label,
                "vendor": spec.vendor,
                "baseUrl": spec.base_url or "由运维配置",
                "defaultModel": spec.default_model,
                "models": [{"id": m.id, "label": m.label or m.id, "note": m.note} for m in spec.models],
                "keyless": spec.keyless,
                "keyHint": spec.key_hint,
                "docsUrl": spec.docs_url,
                "note": spec.note,
                "customModel": True,
            }
        )
    return rows
