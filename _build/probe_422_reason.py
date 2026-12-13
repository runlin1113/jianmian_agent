"""验证两件事：点选澄清选项正常，以及 422 时界面能说出是哪个字段错了。

背景：用户只看到「请求参数不符合契约」，看不出多的是 `intent` 还是别的键。
修复后错误气泡要把后端 `details.issues` 摊开。

用法：python _build/probe_422_reason.py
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

PORT = 9337
URL = "http://127.0.0.1:8000/?demo=1"
OUT = os.path.dirname(__file__)
PROFILE = r"C:\Users\Administrator\AppData\Local\Temp\jm_probe_422"


def launch(profile: str) -> tuple[subprocess.Popen, str]:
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
    with open(os.path.join(OUT, name), "wb") as fh:
        fh.write(base64.b64decode(data["data"]))
    print("  截图:", os.path.join(OUT, name))


async def send_instruction(session: Session, text: str) -> None:
    await evaluate(
        session,
        """((text) => {
          const box = document.querySelector('#composerInput');
          box.value = text;
          box.dispatchEvent(new Event('input', {bubbles: true}));
          document.querySelector('#composer').requestSubmit();
          return true;
        })("""
        + json.dumps(text)
        + ")",
    )


async def chips(session: Session) -> list[str]:
    value = await evaluate(
        session,
        """(() => {
          const cards = [...document.querySelectorAll('#chatScroll .row-actions')];
          const last = cards.at(-1);
          return last ? [...last.querySelectorAll('button')].map(b => b.textContent) : [];
        })()""",
    )
    return value or []


async def click_last_chip(session: Session, index: int = 0):
    return await evaluate(
        session,
        """((i) => {
          const cards = [...document.querySelectorAll('#chatScroll .row-actions')];
          const btn = cards.at(-1).querySelectorAll('button')[i];
          btn.click();
          return btn.textContent;
        })("""
        + str(index)
        + ")",
    )


async def errors(session: Session) -> list[str]:
    value = await evaluate(
        session,
        """[...document.querySelectorAll('#chatScroll .msg-error')]
             .map(n => n.textContent.trim().replace(/\\s+/g, ' '))""",
    )
    return value or []


async def main() -> int:
    failures: list[str] = []
    proc, ws_url = launch(PROFILE)
    try:
        async with websockets.connect(ws_url, max_size=2**26) as ws:
            s = Session(ws)
            await s.call("Page.enable")
            await s.call("Runtime.enable")
            await s.call("Log.enable")
            await s.call("Page.navigate", url=URL)
            await s.drain(3.0)

            client_js = await evaluate(
                s, "document.querySelector('script[type=module]')?.getAttribute('src') || ''"
            )
            print("  入口模块:", client_js)

            await send_instruction(s, "我想当产品经理")
            await s.drain(4.0)
            options = await chips(s)
            print("  澄清选项:", options)
            if not options:
                failures.append("没有出现澄清选项卡片")

            if options:
                label = await click_last_chip(s, 0)
                await s.drain(4.0)
                after_click = await errors(s)
                print(f"  点「{label}」后的错误气泡:", after_click)
                if after_click:
                    failures.append("点选选项仍然报错：" + " / ".join(after_click))

            # ---- 造一个 422：拦截 decisions 请求，回后端真实 payload 的形状
            await evaluate(
                s,
                """(() => {
                  const orig = window.fetch;
                  window.__origFetch = orig;
                  window.fetch = (url, opts) => {
                    if (String(url).includes('/decisions')) {
                      const payload = {error: {
                        code: 'contract_violation',
                        message: '请求参数不符合契约',
                        retryable: false,
                        requestId: 'req-probe-0001',
                        details: {issues: [{path: 'intent', reason: 'Extra inputs are not permitted'}]}
                      }};
                      return Promise.resolve(new Response(JSON.stringify(payload), {
                        status: 422,
                        headers: {'content-type': 'application/json'}
                      }));
                    }
                    return orig(url, opts);
                  };
                  return true;
                })()""",
            )

            await send_instruction(s, "我想当产品经理")
            await s.drain(4.0)
            options2 = await chips(s)
            print("  第二轮选项:", options2)
            if options2:
                await click_last_chip(s, 0)
                await s.drain(3.0)

            await shot(s, "err_1_field_reason.png")
            shown = await errors(s)
            print("  422 气泡内容:", shown)
            joined = " ".join(shown)
            if "请求参数不符合契约" not in joined:
                failures.append("没有出现 422 错误气泡，测不到字段提示")
            if "intent" not in joined:
                failures.append("错误气泡没指出问题字段 intent")
            if "Extra inputs" not in joined:
                failures.append("错误气泡没给出原因")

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
    print("\n通过：点选选项不再报错；422 气泡能指出字段与原因。")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
