"""用 CDP 驱动无头 Chrome 走一遍真实用户路径，逐步截图。

与 cdp.py 的区别：这里要的是"演示记录"，不是"看到某一帧画面"。
所以每一步都等状态真正落定（轮询 DOM 而不是固定 sleep），再拍。

用法：python _build/demo_capture.py [base_url]
输出：_build/demo_shots/*.png + demo_resume.pdf + run_log.json
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

import websockets

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
PORT = 9446
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "demo_shots")

LOG: list[dict] = []


def launch():
    profile = tempfile.mkdtemp(prefix="jm_demo_profile_")
    proc = None
    try:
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
                "--window-size=1600,1000",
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
                            return proc, target["webSocketDebuggerUrl"], profile
            except Exception:
                pass
            time.sleep(0.15)
        raise RuntimeError("Chrome 调试端口没起来")
    except BaseException:
        if proc is not None and proc.poll() is None:
            proc.kill()
        shutil.rmtree(profile, ignore_errors=True)
        raise


class Session:
    def __init__(self, ws):
        self.ws = ws
        self.seq = 0
        self.events: list[dict] = []

    async def call(self, method: str, **params):
        self.seq += 1
        mid = self.seq
        await self.ws.send(json.dumps({"id": mid, "method": method, "params": params}))
        while True:
            msg = json.loads(await self.ws.recv())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})
            self.events.append(msg)

    async def drain(self, seconds: float):
        end = time.time() + seconds
        while time.time() < end:
            try:
                msg = json.loads(await asyncio.wait_for(self.ws.recv(), timeout=0.15))
                self.events.append(msg)
            except asyncio.TimeoutError:
                continue

    async def js(self, expr: str, await_promise: bool = False):
        r = await self.call(
            "Runtime.evaluate",
            expression=expr,
            returnByValue=True,
            awaitPromise=await_promise,
        )
        res = r.get("result", {})
        if res.get("subtype") == "error":
            raise RuntimeError(res.get("description", "js error"))
        return res.get("value")

    def errors(self) -> list[str]:
        out = []
        for ev in self.events:
            if ev.get("method") == "Runtime.exceptionThrown":
                d = ev["params"]["exceptionDetails"]
                out.append(d.get("exception", {}).get("description") or d.get("text", ""))
            if ev.get("method") == "Log.entryAdded":
                e = ev["params"]["entry"]
                if e.get("level") == "error":
                    out.append(f"[{e.get('source')}] {e.get('text')}")
        return out


# ---------------------------------------------------------------- 动作封装


async def shot(s: Session, name: str, note: str):
    await s.drain(0.5)
    res = await s.call("Page.captureScreenshot", format="png")
    path = os.path.join(OUT, f"{name}.png")
    with open(path, "wb") as fh:
        fh.write(base64.b64decode(res["data"]))
    LOG.append({"step": name, "note": note, "file": path})
    print(f"  [shot] {name}  {note}")


async def click(s: Session, selector: str) -> bool:
    ok = await s.js(
        f"(() => {{ const n = document.querySelector({selector!r});"
        f" if (!n) return false; n.click(); return true; }})()"
    )
    print(f"  [click] {selector} -> {ok}")
    return bool(ok)


async def click_text(s: Session, needle: str) -> bool:
    ok = await s.js(
        "(() => { const b = [...document.querySelectorAll('button')]"
        f".find(n => n.textContent.includes({needle!r}));"
        " if (!b) return false; b.click(); return true; })()"
    )
    print(f"  [click-text] {needle} -> {ok}")
    return bool(ok)


async def fill(s: Session, selector: str, text: str) -> bool:
    ok = await s.js(
        f"""(() => {{
      const n = document.querySelector({selector!r});
      if (!n) return false;
      const proto = n.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype
        : n.tagName === 'SELECT' ? HTMLSelectElement.prototype
        : HTMLInputElement.prototype;
      const setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
      n.focus();
      setter.call(n, {text!r});
      n.dispatchEvent(new Event('input', {{ bubbles: true }}));
      n.dispatchEvent(new Event('change', {{ bubbles: true }}));
      return true;
    }})()"""
    )
    print(f"  [fill] {selector} -> {ok}")
    return bool(ok)


async def wait_for(s: Session, expr: str, timeout: float = 25.0) -> str:
    """轮询直到 expr 为真，返回 ok / timeout。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        val = await s.js(expr)
        if val:
            return "ok"
        await s.drain(0.4)
    return "timeout"


# -------------------------------------------------------------------- 主流程


async def run(base: str):
    os.makedirs(OUT, exist_ok=True)
    proc, ws_url, profile = launch()
    try:
        async with websockets.connect(ws_url, max_size=2**26) as ws:
            s = Session(ws)
            await s.call("Page.enable")
            await s.call("Runtime.enable")
            await s.call("Log.enable")
            await s.call("Emulation.setDeviceMetricsOverride",
                         width=1600, height=1000, deviceScaleFactor=2, mobile=False)

            # ---- 步骤 1：空白入口
            await s.call("Page.navigate", url=base + "/")
            await s.drain(2.5)
            await shot(s, "01_home", "首屏：对话入口，空状态")
            hero = await s.js("document.querySelector('#hero')?.textContent")
            print("  hero:", hero)

            # ---- 步骤 2：载入示例简历 → 自动进工作台
            await click(s, "#sampleBtn")
            await wait_for(s, "document.body.dataset.nav === 'workspace'", 10)
            await wait_for(s, "document.querySelectorAll('#previewStack .page').length > 0", 15)
            await s.drain(1.2)
            pages = await s.js("document.querySelectorAll('#previewStack .page').length")
            await shot(s, "02_workspace", f"A4 工作台，渲染 {pages} 页")

            # ---- 步骤 3：换主题
            themes = await s.js(
                "[...document.querySelectorAll('#themeSelect option')].map(o => o.value)"
            )
            print("  themes:", themes)
            if themes and len(themes) > 1:
                await fill(s, "#themeSelect", themes[1])
                if not await s.js(f"(() => {{ const n=document.querySelector('#themeSelect');"
                                  f" n.value={themes[1]!r};"
                                  " n.dispatchEvent(new Event('change',{bubbles:true})); return true; })()"):
                    pass
                await s.drain(1.5)
                await shot(s, "03_theme", f"切换主题 -> {themes[1]}")

            # ---- 步骤 4：回对话页，说一句话
            await click(s, "#backToChatBtn")
            await wait_for(s, "document.body.dataset.nav === 'chat'", 8)
            await s.drain(0.8)
            await shot(s, "04_chat", "回到对话页")

            instruction = "把选课系统的项目详情写得更专业一些，突出我负责的部分和结果，不要改数字。"
            await fill(s, "#composerInput", instruction)
            got = await s.js("document.querySelector('#composerInput').value")
            print("  [input value]", got)
            await s.drain(0.4)
            await s.js("document.querySelector('#composer').requestSubmit()")
            print("  [send]", instruction)
            await s.drain(1.4)

            # 对话式构建会先问清要改哪一处，答完才给提案。这里把两条路都走一遍。
            for attempt in range(4):
                has_card = await s.js("!!document.querySelector('.msg-card')")
                if has_card:
                    break
                picked = await s.js(
                    """(() => {
                      const btns = [...document.querySelectorAll('.row-actions button')];
                      const b = btns.find(n => /润色|修改|这一处/.test(n.textContent));
                      if (!b) return 'no-option';
                      b.click();
                      return b.textContent.trim();
                    })()"""
                )
                print(f"  [clarify {attempt + 1}] ->", picked)
                if picked == "no-option":
                    await s.drain(2.0)
                    continue
                await shot(s, f"05_clarify_{attempt + 1}", f"澄清：我选了「{picked}」")
                await s.drain(2.5)

            landed = "ok" if await s.js("!!document.querySelector('.msg-card')") else "timeout"
            await s.drain(1.2)
            ops = await s.js(
                "document.querySelectorAll('.msg-card-body li, .msg-card-body .op').length"
            )
            head = await s.js("document.querySelector('.msg-card-head')?.textContent || ''")
            await shot(s, "06_proposal", f"提案卡「{head}」，条目 {ops}（{landed}）")

            # ---- 步骤 5：采纳
            accepted = await click_text(s, "采纳")
            if not accepted:
                accepted = await click_text(s, "知道了")
            await s.drain(2.5)
            rev_text = await s.js(
                "(() => { const m = document.body.innerText.match(/版本 v\\d+/); return m ? m[0] : '?'; })()"
            )
            await shot(s, "07_accepted", f"采纳后写入，界面显示{rev_text}")

            # ---- 步骤 6：面试
            await s.js("document.querySelector('[data-nav=\"interview\"]')?.click()")
            await wait_for(s, "document.body.dataset.nav === 'interview'", 8)
            await s.drain(0.8)
            await click(s, "#ivStartBtn")
            await s.drain(2.5)
            await shot(s, "08_interview", "模拟面试：首轮提问")

            # ---- 步骤 7：调研
            await s.js("document.querySelector('[data-nav=\"research\"]')?.click()")
            await wait_for(s, "document.body.dataset.nav === 'research'", 8)
            await s.drain(0.8)
            await click(s, "#matchBtn")
            await s.drain(2.5)
            await shot(s, "09_research", "岗位调研：匹配结论")

            # ---- 步骤 8：导出真实 A4 PDF
            await s.js("document.querySelector('[data-nav=\"workspace\"]')?.click()")
            await wait_for(s, "document.body.dataset.nav === 'workspace'", 8)
            await s.drain(1.5)
            res = await s.call(
                "Page.printToPDF",
                printBackground=True,
                paperWidth=8.27,
                paperHeight=11.69,
                marginTop=0,
                marginBottom=0,
                marginLeft=0,
                marginRight=0,
            )
            pdf_path = os.path.join(OUT, "demo_resume.pdf")
            with open(pdf_path, "wb") as fh:
                fh.write(base64.b64decode(res["data"]))
            LOG.append({"step": "pdf", "note": "A4 打印导出", "file": pdf_path})
            print(f"  [pdf] {pdf_path}  size={os.path.getsize(pdf_path)}")

            errs = s.errors()
            print("  console errors ->", errs if errs else "none")
            LOG.append({"step": "console", "errors": errs})
    finally:
        proc.kill()
        proc.wait()
        shutil.rmtree(profile, ignore_errors=True)
        with open(os.path.join(OUT, "run_log.json"), "w", encoding="utf-8") as fh:
            json.dump(LOG, fh, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    base = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8124"
    asyncio.run(run(base))
