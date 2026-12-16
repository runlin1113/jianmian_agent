"""Real Chromium smoke checks for the served app (requires Chrome and websockets)."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

import websockets

CHROME = Path(os.getenv("CHROME_BIN", r"C:\Program Files\Google\Chrome\Application\chrome.exe"))


async def main() -> None:
    if not CHROME.is_file():
        raise SystemExit(f"Chrome not found: {CHROME}")
    profile = tempfile.TemporaryDirectory(prefix="jianmian-chrome-", ignore_cleanup_errors=True)
    port = 19372
    proc = subprocess.Popen([str(CHROME), "--headless=new", "--disable-gpu", "--disable-breakpad",
        "--disable-crash-reporter", "--no-first-run",
        "--no-default-browser-check", "--remote-allow-origins=*", f"--remote-debugging-port={port}",
        f"--user-data-dir={profile.name}", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=1) as response:
                    page = next(item for item in json.load(response) if item.get("type") == "page")
                    break
            except Exception:
                time.sleep(.1)
        else:
            raise RuntimeError("Chrome DevTools did not start")

        async with websockets.connect(page["webSocketDebuggerUrl"], max_size=8_000_000) as ws:
            seq = 0
            async def call(method: str, params: dict | None = None) -> dict:
                nonlocal seq
                seq += 1
                await ws.send(json.dumps({"id": seq, "method": method, "params": params or {}}))
                while True:
                    message = json.loads(await ws.recv())
                    if message.get("id") == seq:
                        if "error" in message:
                            raise RuntimeError(message["error"])
                        return message.get("result", {})

            async def evaluate(expression: str) -> object:
                result = await call("Runtime.evaluate", {"expression": expression, "returnByValue": True,
                    "awaitPromise": True})
                return result.get("result", {}).get("value")

            await call("Page.enable")
            await call("Runtime.enable")
            body = "我负责设计并实现面向用户的核心业务接口，编写自动化测试并持续改进服务稳定性。\n"
            long_text = body * 240
            seed = {"id":"browser-smoke","schemaVersion":"1.1","revision":1,"targetJob":"后端工程师",
                "modules":[{"id":"basic","type":"basic","order":1,"data":{"name":"测试用户","job":"后端工程师"}},
                    {"id":"summary","type":"summary","order":2,"data":{"eval":long_text}}],
                "appearance":{"template":"modern","theme":"navy","density":"balanced","zoom":0.75},"recovery":[]}
            await call("Page.navigate", {"url":"http://127.0.0.1:8000/"})
            await asyncio.sleep(2)
            assert await evaluate("document.querySelector('[data-page=workspace]') !== null"), "workspace failed to boot"
            await evaluate("localStorage.setItem('jianmian_studio_v2', " + json.dumps(json.dumps(seed, ensure_ascii=False)) + ")")
            await call("Page.reload")
            await asyncio.sleep(2)
            await evaluate("document.querySelector('[data-nav=workspace]').click()")
            await asyncio.sleep(1)
            pages = await evaluate("document.querySelectorAll('#previewStack .page').length")
            content = await evaluate("Array.from(document.querySelectorAll('#previewStack .blk-text')).map(e=>e.textContent).join('')")
            if not pages or pages <= 1:
                print("browser diagnostic", await evaluate("({pages:document.querySelectorAll('#previewStack .page').length, content:document.querySelector('#previewStack').innerText, warning:document.querySelector('.toast-host')?.innerText, nav:!!document.querySelector('[data-nav=workspace]')})"))
            assert pages and pages > 1, f"long text was not paginated: {pages} pages"
            assert content == long_text, "A4 pagination lost, repeated, or reordered source text"
            print(f"PASS long A4 text preserved across {pages} pages")

            await call("Emulation.setDeviceMetricsOverride", {"width":390,"height":844,"deviceScaleFactor":1,"mobile":True})
            mobile = await evaluate("({inspector:getComputedStyle(document.querySelector('.wb-inspector')).display, width:document.documentElement.scrollWidth, viewport:innerWidth})")
            assert mobile["inspector"] != "none", "mobile editor fields are hidden"
            assert mobile["width"] <= mobile["viewport"] + 2, f"mobile page overflows horizontally: {mobile}"
            assert await evaluate("document.querySelector('.page') !== null"), "mobile resume preview missing"
            print("PASS 390px editor, preview, and responsive width")

            help_status = await evaluate("fetch('/help').then(r=>r.status)")
            assert help_status == 200, "help route is missing"
            print("PASS help route")
            await call("Browser.close")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        profile.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
