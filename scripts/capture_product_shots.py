"""Capture real product screenshots for the product site (headless Chrome via CDP).

Requires a running mock-mode server, e.g.:
    PORT=8766 JIANMIAN_MODEL_PROVIDER=mock python run.py
    JIANMIAN_BASE_URL=http://127.0.0.1:8766 python scripts/capture_product_shots.py

Shots are taken from the real UI with the built-in demo resume; no real personal data is used.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

import websockets

CHROME = Path(os.getenv("CHROME_BIN", r"C:\Program Files\Google\Chrome\Application\chrome.exe"))
BASE_URL = os.getenv("JIANMIAN_BASE_URL", "http://127.0.0.1:8766").rstrip("/")
# 线上体验版链接（带 sharecode）：先访问一次让它种下访问 Cookie，再开始逐页截图/验证
SHARE_URL = os.getenv("JIANMIAN_SHARE_URL", "").strip()
OUT_DIR = Path(os.getenv("SHOTS_DIR", str(Path(__file__).resolve().parent.parent / "site" / "assets" / "shots")))

DEMO_IMPORT_TEXT = (
    "林同学\n"
    "求职意向：Python 后端开发实习生\n"
    "电话：13900001111  邮箱：lin@example.com\n"
    "教育背景\n"
    "2023.09-2027.06  江城大学  计算机科学与技术  本科\n"
    "主修课程：数据结构、数据库系统、计算机网络\n"
    "项目经历\n"
    "校园二手交易平台 2025.03-2025.06\n"
    "技术栈：FastAPI、MySQL、Redis\n"
    "负责商品发布与搜索接口，编写接口自动化测试，把平均响应时间从 180ms 降到 65ms。\n"
    "实习经历\n"
    "星云科技 后端开发实习生 2025.07-2025.09\n"
    "参与订单服务重构，补充单元测试，覆盖核心下单链路。\n"
    "专业技能\n"
    "Python、FastAPI、MySQL、Redis、Git、Linux"
)

DEMO_JD = (
    "岗位职责：\n"
    "1. 负责后端服务的设计、开发与维护，编写高质量接口文档；\n"
    "2. 参与数据库设计与查询优化，保障接口性能与稳定性；\n"
    "3. 编写单元测试与接口测试，参与代码评审。\n"
    "任职要求：\n"
    "1. 熟悉 Python，了解 FastAPI / Flask 等 Web 框架；\n"
    "2. 熟悉 MySQL，了解索引优化与事务；\n"
    "3. 了解 Redis 缓存，熟悉 Git 与 Linux 常用命令；\n"
    "4. 良好的沟通能力，能推动跨团队协作。"
)


async def main() -> None:
    if not CHROME.is_file():
        raise SystemExit(f"Chrome not found: {CHROME}")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    profile = tempfile.TemporaryDirectory(prefix="jianmian-shots-", ignore_cleanup_errors=True)
    port = 19374
    proc = subprocess.Popen(
        [str(CHROME), "--headless=new", "--disable-gpu", "--disable-breakpad",
         "--disable-crash-reporter", "--no-first-run", "--no-default-browser-check",
         "--remote-allow-origins=*", f"--remote-debugging-port={port}",
         f"--user-data-dir={profile.name}", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(100):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=1) as response:
                    page = next(item for item in json.load(response) if item.get("type") == "page")
                    break
            except Exception:
                time.sleep(0.1)
        else:
            raise RuntimeError("Chrome DevTools did not start")

        async with websockets.connect(page["webSocketDebuggerUrl"], max_size=16_000_000) as ws:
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

            async def evaluate(expression: str):
                result = await call("Runtime.evaluate", {
                    "expression": expression, "returnByValue": True, "awaitPromise": True,
                })
                return result.get("result", {}).get("value")

            async def viewport(width: int, height: int, scale: float = 1.5, mobile: bool = False) -> None:
                await call("Emulation.setDeviceMetricsOverride", {
                    "width": width, "height": height, "deviceScaleFactor": scale, "mobile": mobile,
                })

            async def goto(url: str, wait: float = 1.2) -> None:
                await call("Page.navigate", {"url": BASE_URL + url})
                await asyncio.sleep(wait)

            async def wait_for(expression: str, timeout: float = 15.0) -> None:
                deadline = time.time() + timeout
                while time.time() < deadline:
                    if await evaluate(expression):
                        return
                    await asyncio.sleep(0.2)
                raise TimeoutError(f"wait_for timed out: {expression}")

            async def shot(name: str) -> None:
                # Wait for transient toasts to dismiss so marketing shots stay clean.
                deadline = time.time() + 4.5
                while time.time() < deadline:
                    if not await evaluate("document.querySelectorAll('#toastHost .toast').length"):
                        break
                    await asyncio.sleep(0.25)
                await asyncio.sleep(0.35)
                data = await call("Page.captureScreenshot", {"format": "png", "fromSurface": True})
                target = OUT_DIR / name
                target.write_bytes(base64.b64decode(data["data"]))
                print(f"shot {name} -> {target.stat().st_size // 1024} KB")

            await call("Page.enable")
            await call("Runtime.enable")
            if SHARE_URL:
                await call("Page.navigate", {"url": SHARE_URL})
                await asyncio.sleep(1.6)

            # 1. Onboarding (fresh browser profile, no stored flag)
            await viewport(1440, 900)
            await goto("/", 2.0)
            await wait_for("document.querySelector('#onboarding') && !document.querySelector('#onboarding').hidden")
            await shot("onboarding.png")
            await evaluate("document.querySelector('#onboardingSkip').click()")

            # 2. Chat with a real proposal card (demo resume + sample instruction)
            await goto("/?demo=1&auto=1", 1.0)
            await wait_for("document.querySelector('.msg-card .op') !== null", 20)
            await asyncio.sleep(0.8)
            await shot("chat-proposal.png")

            # 3. Workspace: A4 preview + module list + inspector
            await goto("/?demo=1&nav=workspace", 1.8)
            await evaluate("document.querySelector('#zoomOut').click(); document.querySelector('#zoomOut').click(); document.querySelector('#moduleList .pal-row')?.click()")
            await asyncio.sleep(0.6)
            await shot("workspace.png")

            # 4. Import review modal (paste path -> candidates)
            await goto("/?demo=1", 1.4)
            await evaluate("document.querySelector('#attachBtn').click()")
            await asyncio.sleep(0.3)
            await evaluate(
                "(() => { const ta=document.querySelector('#manualImportText');"
                "ta.value=" + json.dumps(DEMO_IMPORT_TEXT, ensure_ascii=False) + ";"
                "ta.dispatchEvent(new Event('input',{bubbles:true}));"
                "document.querySelector('#manualImportBtn').click(); })()"
            )
            await wait_for("document.querySelectorAll('#importCandidates .candidate').length >= 3", 10)
            await asyncio.sleep(0.5)
            await shot("import-review.png")
            await evaluate("document.querySelector('#importCloseBtn').click()")

            # 5. Interview room (immersive fullscreen)
            await goto("/?demo=1&nav=interview", 1.5)
            await evaluate(
                "document.querySelector('#ivCompany').value='星云科技';"
                "document.querySelector('#ivRole').value='Python 后端开发实习生';"
                "document.querySelector('#ivJd').value=" + json.dumps(DEMO_JD, ensure_ascii=False) + ";"
                "document.querySelector('#ivHighlights').value='独立完成选课系统后端\\n把接口响应从 180ms 优化到 65ms';"
                "document.querySelector('#ivUseLocalBtn').click()"
            )
            await asyncio.sleep(0.3)
            await evaluate("document.querySelector('#ivStartBtn').click()")
            await wait_for("document.querySelector('#ivCall') && !document.querySelector('#ivCall').hidden", 10)
            await wait_for("(document.querySelector('#ivSaying')?.textContent || '').length > 8 && !document.querySelector('#ivSaying').textContent.includes('正在准备')", 10)
            await asyncio.sleep(0.8)
            await shot("interview-room.png")
            # Leave the call and drop the resume cache so later pages do not re-enter the room.
            await evaluate("document.querySelector('#ivLeaveBtn')?.click(); localStorage.removeItem('jianmian_interview_v1')")
            await asyncio.sleep(0.5)

            # 6. Research: JD comparison result
            await goto("/?demo=1&nav=research", 1.5)
            await evaluate(
                "(() => { const ta=document.querySelector('#jdText');"
                "ta.value=" + json.dumps(DEMO_JD, ensure_ascii=False) + ";"
                "ta.dispatchEvent(new Event('input',{bubbles:true}));"
                "document.querySelector('#jdMatchBtn').click(); })()"
            )
            await wait_for("document.querySelector('#jdResult .hit') !== null", 15)
            await asyncio.sleep(0.6)
            await shot("research-jd.png")

            # 7. Archive: confirmed facts + new candidates
            await goto("/?demo=1&nav=archive", 1.5)
            await evaluate(
                "(() => { const ta=document.querySelector('#memoryText');"
                "ta.value='我熟悉 Python 和 FastAPI，做过校园二手交易平台，想投 Python 后端开发实习';"
                "ta.dispatchEvent(new Event('input',{bubbles:true}));"
                "document.querySelector('#extractBtn').click(); })()"
            )
            await wait_for("document.querySelector('#memoryCandidates .candidate') !== null", 10)
            await evaluate("document.querySelector('#memoryCandidates .btn-primary')?.click()")
            await asyncio.sleep(0.6)
            await evaluate(
                "(() => { const ta=document.querySelector('#memoryText');"
                "ta.value='我在校程序设计竞赛拿过二等奖，平时喜欢长跑和写技术笔记';"
                "ta.dispatchEvent(new Event('input',{bubbles:true}));"
                "document.querySelector('#extractBtn').click(); })()"
            )
            await wait_for("document.querySelector('#memoryCandidates .candidate') !== null", 10)
            await asyncio.sleep(0.5)
            await shot("archive.png")

            # 8. Mobile landing (fresh chat history so the hero state is shown)
            await viewport(390, 844, 2.0, True)
            await goto("/?demo=1", 1.0)
            await evaluate("localStorage.removeItem('jianmian_chats_v1')")
            await goto("/?demo=1", 1.4)
            await shot("mobile-chat.png")
            await goto("/?demo=1&nav=workspace", 1.6)
            await shot("mobile-workspace.png")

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
