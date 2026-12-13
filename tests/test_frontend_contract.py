"""前端请求体与后端契约的对照测试。

起因：`chat.js` 点选澄清选项时多带了一个 `intent` 字段，而后端 `Decision` 是
`extra="forbid"`，于是每次点选项都被 422 拒掉，界面只显示「请求参数不符合契约
（contract_violation）」，用户点了五次都一样。

这类「前端多发一个键」的缺陷纯后端测试抓不到（后端自己调用当然是对的），所以
这里两头一起盯：

1. 静态扫描 `apps/web/js/chat.js` 里 `/decisions` 的请求体，键必须落在
   `Decision` 声明过的字段里；
2. 真跑一次「提问 → 点选」，断言 200 且选中的意图被服务端采纳。
"""

from __future__ import annotations

import re
from pathlib import Path

from conftest import collect_events, wait_run

from jianmian.application.runs import Decision

CHAT_JS = Path(__file__).resolve().parents[1] / "apps" / "web" / "js" / "chat.js"

#: 请求体里的键名：`k: v` 或简写 `k`
_KEY_RE = re.compile(r"([A-Za-z_$][\w$]*)\s*(?::|$)")


def _top_level_body(source: str, brace_at: int) -> str:
    """截出对象字面量的第一层文本（不含外层花括号），字符串与嵌套对象原样保留。"""
    depth = 0
    i = brace_at
    quote = ""
    while i < len(source):
        ch = source[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = ""
            i += 1
            continue
        if ch in "\"'`":
            quote = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return source[brace_at + 1 : i]
        i += 1
    return ""


def _split_top_level(body: str) -> list[str]:
    """按第一层逗号切开，跳过字符串与嵌套结构内部的逗号。"""
    parts: list[str] = []
    depth = 0
    quote = ""
    buf: list[str] = []
    i = 0
    while i < len(body):
        ch = body[i]
        if quote:
            buf.append(ch)
            if ch == "\\" and i + 1 < len(body):
                buf.append(body[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = ""
            i += 1
            continue
        if ch in "\"'`":
            quote = ch
            buf.append(ch)
        elif ch in "([{":
            depth += 1
            buf.append(ch)
        elif ch in ")]}":
            depth -= 1
            buf.append(ch)
        elif ch == "," and depth == 0:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
        i += 1
    if buf:
        parts.append("".join(buf))
    return parts


def _top_level_keys(source: str, brace_at: int) -> set[str]:
    """取出对象字面量的第一层键名，兼容 `k: v` 与 `k,` 两种写法。"""
    keys: set[str] = set()
    for part in _split_top_level(_top_level_body(source, brace_at)):
        match = _KEY_RE.match(part.strip())
        if match:
            keys.add(match.group(1))
    return keys


def _decision_bodies() -> list[tuple[int, set[str]]]:
    """找出 chat.js 里所有 /decisions 请求体，返回 (行号, 顶层键集合)。"""
    text = CHAT_JS.read_text(encoding="utf-8")
    found: list[tuple[int, set[str]]] = []
    for match in re.finditer(r"/decisions`\s*,\s*", text):
        brace = text.find("{", match.end())
        if brace == -1:
            continue
        line = text[: match.start()].count("\n") + 1
        found.append((line, _top_level_keys(text, brace)))
    return found


def test_chat_js_sends_only_fields_the_contract_allows():
    bodies = _decision_bodies()
    assert len(bodies) >= 2, "至少应有「澄清回答」与「版面反馈」两处 decisions 调用"
    allowed = set(Decision.model_fields)
    problems = [
        f"chat.js:{line} 多发了 {sorted(keys - allowed)}"
        for line, keys in bodies
        if keys - allowed
    ]
    assert not problems, "；".join(problems) + f"（Decision 只接受 {sorted(allowed)}）"


def test_clicking_a_clarification_option_is_accepted(client, csrf, sample_doc):
    started = client.post(
        "/api/runs",
        json={"instruction": "我想当产品经理", "document": sample_doc, "targetJob": ""},
        headers=csrf,
    )
    assert started.status_code == 202, started.text
    run_id = started.json()["runId"]
    snapshot = wait_run(client, run_id)
    assert snapshot["status"].startswith("awaiting"), snapshot["status"]

    events = collect_events(client, run_id)
    prompt = next(e["data"] for e in events if e["type"] == "clarification.required")
    option = prompt["options"][0]
    # 前端就是这么发的：value 取 label（选项里没有 value 字段），不带 intent
    value = option.get("value") or option.get("moduleId") or option["label"]

    decided = client.post(
        f"/api/runs/{run_id}/decisions",
        json={"kind": "clarification", "promptId": prompt["promptId"], "optionValue": value},
        headers=csrf,
    )
    assert decided.status_code == 200, decided.text
    wait_run(client, run_id)

    after = collect_events(client, run_id, after=events[-1]["seq"])
    classified = [e["data"] for e in after if e.get("data", {}).get("step") == "classify"]
    assert classified, "点选后应重新进入意图识别"
    # 服务端应从选项里取到意图，而不是再问一遍同样的问题
    assert classified[-1]["intent"] == option["intent"]
    # 后续可以再问（比如「素材在哪」），但不能把同一个问题原样再抛一次
    again = [e["data"].get("promptId") for e in after if e["type"] == "clarification.required"]
    assert prompt["promptId"] not in again, "同一个问题被原样重问了一遍"


def test_answer_text_is_still_accepted(client, csrf, sample_doc):
    """打字回答与点选是两条路径，别修好一条踩坏另一条。"""
    run_id = client.post(
        "/api/runs",
        json={"instruction": "我想当产品经理", "document": sample_doc, "targetJob": ""},
        headers=csrf,
    ).json()["runId"]
    wait_run(client, run_id)
    prompt = next(
        e["data"] for e in collect_events(client, run_id) if e["type"] == "clarification.required"
    )
    decided = client.post(
        f"/api/runs/{run_id}/decisions",
        json={"kind": "clarification", "promptId": prompt["promptId"], "answer": "帮我把素材整理成简历"},
        headers=csrf,
    )
    assert decided.status_code == 200, decided.text


# ---------------------------------------------------------------- 缓存与旧页面
def test_legacy_client_that_still_sends_intent_is_not_rejected(client, csrf, sample_doc):
    """浏览器缓存了旧 chat.js 时，页面还会多发一个 intent。

    这种客户端我们没法强制升级，服务端必须容忍：忽略这个字段，
    意图仍然从 pending.options 里取。
    """
    run_id = client.post(
        "/api/runs",
        json={"instruction": "我想当产品经理", "document": sample_doc, "targetJob": ""},
        headers=csrf,
    ).json()["runId"]
    wait_run(client, run_id)
    events = collect_events(client, run_id)
    prompt = next(e["data"] for e in events if e["type"] == "clarification.required")
    option = prompt["options"][0]

    decided = client.post(
        f"/api/runs/{run_id}/decisions",
        # 旧前端原样发出的形状：带 intent
        json={
            "kind": "clarification",
            "promptId": prompt["promptId"],
            "optionValue": option["label"],
            "intent": option["intent"],
        },
        headers=csrf,
    )
    assert decided.status_code == 200, decided.text
    wait_run(client, run_id)
    after = collect_events(client, run_id, after=events[-1]["seq"])
    classified = [e["data"] for e in after if e.get("data", {}).get("step") == "classify"]
    assert classified[-1]["intent"] == option["intent"]


def test_static_assets_must_revalidate(client):
    """静态资源不缓存：否则改完前端、刷新也还在跑旧 JS。"""
    response = client.get("/js/chat.js")
    assert response.status_code == 200
    assert "no-cache" in response.headers.get("cache-control", "")
    # ETag 仍在，命中时走 304，不会重复传正文
    assert response.headers.get("etag")


def test_settings_never_pins_a_provider_without_a_key():
    """没填 Key 时不能把「用我自己的 Key」钉住，否则每句话都吃 400 missing_key。"""
    text = (CHAT_JS.parent / "settings.js").read_text(encoding="utf-8")
    assert "keyReady" in text, "应显式判断「这个厂商此刻是否真的有 Key」"
    pinned = [line.strip() for line in text.splitlines() if "pinned:" in line]
    assert pinned, "settings.js 里应当把 pinned 传给 setModelChoice"
    # 第一处是 sync() 里的真实赋值，必须挂在 active（含 keyReady）上
    assert pinned[0] == "pinned: active,", f"pinned 必须来自 active，实际是 {pinned[0]!r}"


def test_typing_a_key_immediately_pins_the_provider():
    """填完 Key 必须立刻生效：不能因为没重算 pin 而静默走服务端模型。"""
    text = (CHAT_JS.parent / "settings.js").read_text(encoding="utf-8")
    start = text.find('nodes.key.addEventListener("input"')
    assert start != -1, "找不到 Key 输入框的事件绑定"
    block = text[start : start + 600]
    assert "sync()" in block, "填 Key 后要调用 sync() 重算 pinned 与标签"


# ---------------------------------------------------------------- 导入失败提示
def test_import_failure_reason_is_shown_in_the_modal():
    """解析失败不能只闪一下 toast，也不该把页数上限写死在界面上。"""
    web = CHAT_JS.parent
    index = (web.parent / "index.html").read_text(encoding="utf-8")
    assert 'id="importError"' in index, "导入弹窗里要有一块常驻的错误说明"
    assert "20 页" not in index, "页数上限已改成配置项，文案不能再写死"

    app_js = (web / "app.js").read_text(encoding="utf-8")
    assert "importError" in app_js, "app.js 要把错误节点交给 Imports"

    imports_js = (web / "imports.js").read_text(encoding="utf-8")
    assert "this.config.maxPdfPages" in imports_js, "页数上限应来自服务端配置"
    assert "showError" in imports_js, "失败原因要留在弹窗里"
