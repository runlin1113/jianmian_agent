"""导入失败时，弹窗里到底写了什么。

用户反馈：导入 PDF 只看到一句「这份文件没能解析出可用文本」，不知道
该裁剪、解密还是粘贴。修好后要么说明页数超限，要么让他直接粘贴文本。

用法：python _build/probe_import_error.py
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

import websockets

sys.path.insert(0, os.path.dirname(__file__))
from cdp import CHROME, Session  # noqa: E402

PORT = 9338
URL = "http://127.0.0.1:8000/?demo=1"
OUT = os.path.dirname(__file__)
PROFILE = r"C:\Users\Administrator\AppData\Local\Temp\jm_probe_import"


def blank_pdf(pages: int) -> str:
    from pypdf import PdfWriter

    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=595, height=842)
    buffer = io.BytesIO()
    writer.write(buffer)
    path = os.path.join(tempfile.gettempdir(), f"jm_blank_{pages}.pdf")
    with open(path, "wb") as fh:
        fh.write(buffer.getvalue())
    return path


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
            "--window-size=1280,900",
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


async def pick_file(session: Session, path: str) -> None:
    root = await session.call("DOM.getDocument", depth=1)
    node = await session.call(
        "DOM.querySelector", nodeId=root["root"]["nodeId"], selector="#fileInput"
    )
    await session.call(
        "DOM.setFileInputFiles", files=[path], nodeId=node["nodeId"]
    )


async def read_error(session: Session) -> str:
    value = await evaluate(
        session,
        """(() => {
          const node = document.querySelector('#importError');
          if (!node) return '(缺少 #importError 节点)';
          return JSON.stringify({hidden: node.hidden, text: node.textContent.trim()});
        })()""",
    )
    return json.loads(value)


async def main() -> int:
    failures: list[str] = []
    scan = blank_pdf(1)
    big = blank_pdf(41)
    proc, ws_url = launch(PROFILE)
    try:
        async with websockets.connect(ws_url, max_size=2**26) as ws:
            s = Session(ws)
            await s.call("Page.enable")
            await s.call("Runtime.enable")
            await s.call("DOM.enable")
            await s.call("Log.enable")
            await s.call("Page.navigate", url=URL)
            await s.drain(3.0)

            await evaluate(s, "document.querySelector('#attachBtn').click() || true")
            await s.drain(1.0)

            limit = await evaluate(s, "document.querySelector('#importLimit').textContent")
            print("  页数说明:", limit)
            if "40" not in (limit or ""):
                failures.append("页数说明没有跟服务端配置（40 页）一致")

            for label, path, expect in [
                ("扫描件 1 页", scan, "粘贴"),
                ("超页数 41 页", big, "41"),
            ]:
                await pick_file(s, path)
                await s.drain(3.0)
                state = await read_error(s)
                print(f"  {label} →", state)
                if state["hidden"]:
                    failures.append(f"{label}：弹窗里没有常驻错误说明")
                text = state["text"]
                if expect not in text:
                    failures.append(f"{label}：文案没说到「{expect}」，实际是 {text!r}")
                if "没能解析出可用文本" in text and expect != "粘贴":
                    failures.append(f"{label}：又回到了笼统文案")

            await shot(s, "import_1_error_in_modal.png")

            js_errors = [e for e in s.errors() if not e.startswith("[network]")]
            if js_errors:
                failures.append("浏览器控制台报错：" + " | ".join(js_errors[:3]))
    finally:
        proc.kill()

    if failures:
        print("\n失败：")
        for item in failures:
            print(" -", item)
        return 1
    print("\n通过：导入失败会说明具体原因，并给出粘贴的替代路径。")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
