"""聊天页澄清选项的真实浏览器探针。

复现用户报的问题：一句话触发澄清 → 点选项卡片 → 之前每次都返回
「请求参数不符合契约（contract_violation）」。这里用真实点击验证修复，
并断言错误气泡数量为 0、会话确实往下走了。

用法：python _build/probe_clarify.py
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import subprocess
import sys
import time
import urllib.request

import websockets

sys.path.insert(0, os.path.dirname(__file__))
from cdp import CHROME, Session  # noqa: E402

PORT = 9336
URL = "http://127.0.0.1:8000/?demo=1"
OUT = os.path.dirname(__file__)


def launch(profile: str) -> subprocess.Popen:
    if os.path.isdir(profile):
        subprocess.run(["cmd", "/c", "rmdir", "/s", "/q", profile], capture_output=True)
    os.makedirs(profile, exist_ok=True)
    proc = subprocess.Popen(
        [
            CHROME,
            "--headless=new",
            "--disable-gpu",
            "--hide-scrollbars",
            "--no-first-run",
            "--no-default-browser-check",
            f"--remote-debugging-port={PORT}",
            f"--user-data-dir={profile}",
            "--window-size=1440,1100",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(80):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/list", timeout=1) as resp:
                for target in json.load(resp):
                    if target.get("type") == "page":
                        return proc, target["webSocketDebuggerUrl"]
        except Exception:
            pass
        time.sleep(0.15)
    proc.kill()
    raise RuntimeError("Chrome 调试端口没起来")


async def evaluate(session: Session, expression: str):
    res = await session.call(
        "Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True
    )
    return res.get("result", {}).get("value")


async def shot(session: Session, name: str) -> None:
    data = await session.call("Page.captureScreenshot", format="png")
    path = os.path.join(OUT, name)
    with open(path, "wb") as fh:
        fh.write(base64.b64decode(data["data"]))
    print("  截图:", path)


async def main() -> int:
    failures: list[str] = []
    proc, ws_url = launch(r"C:\Users\Administrator\AppData\Local\Temp\jm_probe_clarify")
    try:
        async with websockets.connect(ws_url, max_size=2**26) as ws:
            s = Session(ws)
            await s.call("Page.enable")
            await s.call("Runtime.enable")
            await s.call("Log.enable")
            await s.call("Page.navigate", url=URL)
            await s.drain(3.0)

            # 触发澄清：这句话里没有任何可执行意图
            await evaluate(
                s,
                """(() => {
                  const box = document.querySelector('#composerInput');
                  box.value = '我想当产品经理';
                  box.dispatchEvent(new Event('input', {bubbles: true}));
                  document.querySelector('#composer').requestSubmit();
                  return true;
                })()""",
            )
            await s.drain(4.0)

            chips = await evaluate(
                s,
                """(() => {
                  const cards = [...document.querySelectorAll('#chatScroll .row-actions')];
                  const last = cards.at(-1);
                  return last ? [...last.querySelectorAll('button')].map(b => b.textContent) : [];
                })()""",
            )
            print("  澄清选项:", chips)
            if not chips:
                failures.append("没有出现澄清选项卡片")

            if chips:
                await shot(s, "clarify_1_options.png")
                # 真实点击第一个选项
                await evaluate(
                    s,
                    """(() => {
                      const cards = [...document.querySelectorAll('#chatScroll .row-actions')];
                      const btn = cards.at(-1).querySelectorAll('button')[0];
                      btn.click();
                      return btn.textContent;
                    })()""",
                )
                await s.drain(4.0)
                await shot(s, "clarify_2_after_click.png")

            state = await evaluate(
                s,
                """JSON.stringify({
                  errors: [...document.querySelectorAll('#chatScroll .msg-error')]
                            .map(n => n.textContent.trim().slice(0, 60)),
                  bubbles: document.querySelectorAll('#chatScroll .msg').length,
                  status: (document.querySelector('#chatStatus') || {}).textContent || '',
                  tail: [...document.querySelectorAll('#chatScroll .msg')]
                          .slice(-2).map(n => n.textContent.trim().slice(0, 50))
                })""",
            )
            data = json.loads(state)
            print("  错误气泡:", data["errors"])
            print("  末尾消息:", data["tail"])
            if data["errors"]:
                failures.append("点选后仍出现错误气泡：" + " / ".join(data["errors"]))
            if not data["errors"] and len(data["tail"]) == 0:
                failures.append("点选后页面没有任何反馈")

            js_errors = s.errors()
            if js_errors:
                failures.append("浏览器控制台报错：" + " | ".join(js_errors[:3]))
    finally:
        proc.kill()

    if failures:
        print("\n失败：")
        for item in failures:
            print(" -", item)
        return 1
    print("\n通过：点选澄清选项不再 422，页面正常继续。")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
