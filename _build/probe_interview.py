"""面试间的真实浏览器探针：假摄像头/麦克风 + 真实点击 + 截图。

Chrome 的 `--use-fake-ui-for-media-stream` 自动授权，`--use-fake-device-for-media-stream`
提供一台虚拟摄像头和麦克风，所以能在没有硬件的机器上验证"确实调到了设备"。

用法：python _build/probe_interview.py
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

PORT = 9334
URL = "http://127.0.0.1:8000/?demo=1&nav=interview"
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
            "--use-fake-ui-for-media-stream",
            "--use-fake-device-for-media-stream",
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


async def js(s: Session, expression: str):
    res = await s.call("Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True)
    result = res.get("result", {})
    if result.get("subtype") == "error":
        raise RuntimeError(f"JS 出错：{result.get('description')}")
    return result.get("value")


async def shot(s: Session, name: str) -> None:
    data = (await s.call("Page.captureScreenshot", format="png", captureBeyondViewport=True))["data"]
    path = os.path.join(OUT, name)
    with open(path, "wb") as fh:
        fh.write(base64.b64decode(data))
    print("  shot →", path)


async def answer(s: Session, text: str) -> None:
    await js(
        s,
        "(() => { const box = document.querySelector('#ivAnswer');"
        f" box.value = {json.dumps(text)}; box.dispatchEvent(new Event('input'));"
        " document.querySelector('#ivSendBtn').click(); return true; })()",
    )
    await s.drain(2.4)


async def main() -> int:
    proc, ws_url = launch(r"C:\Users\Administrator\AppData\Local\Temp\jm_iv_profile")
    failures: list[str] = []
    try:
        async with websockets.connect(ws_url, max_size=2**26) as ws:
            s = Session(ws)
            await s.call("Page.enable")
            await s.call("Runtime.enable")
            await s.call("Log.enable")
            await s.call("Page.navigate", url=URL)
            await s.drain(3.0)

            setup = json.loads(
                await js(
                    s,
                    """JSON.stringify({
                      meta: document.querySelector('#ivResumeMeta').textContent,
                      preview: document.querySelector('#ivResumePreview').textContent.slice(0, 60),
                      placeholder: document.querySelector('#ivAnswer').placeholder,
                      hasCompany: Boolean(document.querySelector('#ivCompany')),
                      hasJd: Boolean(document.querySelector('#ivJd')),
                      hasPaste: Boolean(document.querySelector('#ivResumeText')),
                      startText: document.querySelector('#ivStartBtn').textContent
                    })""",
                )
            )
            print("  准备区 →", json.dumps(setup, ensure_ascii=False))
            if "STAR" in setup["placeholder"] or "情境" in setup["placeholder"]:
                failures.append("回答框仍然提示作答结构")
            await shot(s, "iv_1_setup.png")

            # --- 设备：真点击一次，验证真的拿到了流
            await js(s, "document.querySelector('#ivDeviceBtn').click()")
            await s.drain(2.5)
            device = json.loads(
                await js(
                    s,
                    """JSON.stringify({
                      state: document.querySelector('#ivDeviceState').textContent,
                      btn: document.querySelector('#ivDeviceBtn').textContent,
                      videoReady: document.querySelector('#ivVideo').readyState,
                      videoHidden: document.querySelector('#ivVideo').hidden,
                      hasStream: Boolean(document.querySelector('#ivVideo').srcObject),
                      videoTracks: document.querySelector('#ivVideo').srcObject
                        ? document.querySelector('#ivVideo').srcObject.getVideoTracks().length : 0,
                      audioTracks: document.querySelector('#ivVideo').srcObject
                        ? document.querySelector('#ivVideo').srcObject.getAudioTracks().length : 0,
                      levelWidth: document.querySelector('#ivLevel').style.width,
                      voiceVisible: !document.querySelector('#ivVoiceBtn').hidden
                    })""",
                )
            )
            print("  设备 →", json.dumps(device, ensure_ascii=False))
            if not device["hasStream"] or device["audioTracks"] < 1:
                failures.append("没有拿到麦克风流")
            if device["videoTracks"] < 1:
                failures.append("没有拿到摄像流")
            if device["videoReady"] < 2:
                failures.append("摄像头画面没有开始播放")
            await shot(s, "iv_2_device.png")

            # --- 填目标 + 进面试间
            await js(
                s,
                """(() => {
                  const set = (sel, v) => { const n = document.querySelector(sel); n.value = v;
                    n.dispatchEvent(new Event('input')); };
                  set('#ivCompany', '字节跳动');
                  set('#ivRole', '后端开发（Python）');
                  set('#ivJd', '熟悉 Python、MySQL，有高并发接口经验优先；负责选课与订单服务');
                  set('#ivHighlights', '独立重构过 3 万行遗留代码\\n做过 300 人并发的选课系统');
                  document.querySelector('#ivStartBtn').click();
                  return true;
                })()""",
            )
            await s.drain(3.0)
            room = json.loads(
                await js(
                    s,
                    """JSON.stringify({
                      setupHidden: document.querySelector('#ivSetup').hidden,
                      callHidden: document.querySelector('#ivCall').hidden,
                      meta: document.querySelector('#ivCallMeta').textContent,
                      saying: document.querySelector('#ivSaying').textContent,
                      progress: document.querySelector('#ivProgress').textContent,
                      turns: document.querySelectorAll('#ivThread .iv-turn').length
                    })""",
                )
            )
            print("  面试间 →", json.dumps(room, ensure_ascii=False))
            if room["callHidden"] or not room["setupHidden"]:
                failures.append("没有进入面试间")
            if not room["saying"]:
                failures.append("第一问是空的")
            await shot(s, "iv_3_room.png")

            # --- 三轮真实回答，检查记忆与多轮
            await answer(s, "我用 Flask 写了选课接口，服务 300 名学生，响应 120ms。")
            await answer(s, "因为要防止超选，我用了数据库行锁，最后没出现超额选课，压测 QPS 到 80。")
            await answer(s, "我把重复查询抽成缓存，接口从 800ms 降到 120ms，最后上线跑了一学期。")
            state = json.loads(
                await js(
                    s,
                    """JSON.stringify({
                      turns: document.querySelectorAll('#ivThread .iv-turn').length,
                      answered: document.querySelectorAll('#ivThread .iv-a').length,
                      progress: document.querySelector('#ivProgress').textContent,
                      memory: document.querySelector('#ivMemory').hidden
                        ? '' : document.querySelector('#ivMemory').textContent,
                      saying: document.querySelector('#ivSaying').textContent,
                      counter: document.querySelector('#ivCounter').textContent
                    })""",
                )
            )
            print("  多轮 →", json.dumps(state, ensure_ascii=False))
            if state["answered"] < 3:
                failures.append("回答没有逐轮累积")
            if state.get("turns") != state["answered"] + 1:
                failures.append("问题卡片重复渲染（turn 数应当比回答数多 1）")
            if not state["memory"]:
                failures.append("面试官没有记住任何要点")
            await shot(s, "iv_4_multiturn.png")

            # --- 一路答到结束，验证复盘会出来
            concrete = (
                "我在选课系统里负责接口和锁，先用行锁挡住超选，再把课程列表抽成缓存，"
                "接口响应从 800ms 降到 120ms，压测 QPS 到 80，最后上线跑完一整个学期。"
            )
            for round_index in range(14):
                finished = await js(s, "Boolean(document.querySelector('#ivReport .hit'))")
                if finished:
                    break
                await answer(s, f"{concrete}（第 {round_index + 1} 轮补充）")
            report = json.loads(
                await js(
                    s,
                    """JSON.stringify({
                      hits: document.querySelectorAll('#ivReport .hit').length,
                      titles: Array.from(document.querySelectorAll('#ivReport .sub-head')).map(n => n.textContent),
                      firstBasis: document.querySelector('#ivReport .hit .evidence')?.textContent || '',
                      memory: document.querySelector('#ivMemory').hidden
                        ? '' : document.querySelector('#ivMemory').textContent,
                      progress: document.querySelector('#ivProgress').textContent
                    })""",
                )
            )
            print("  复盘 →", json.dumps(report, ensure_ascii=False))
            if report["hits"] < 4:
                failures.append("复盘没有给出四个维度")
            if "面试结束后才出现" not in " ".join(report["titles"]):
                failures.append("复盘区没有标明是结束后才出现")
            await shot(s, "iv_5_report.png")

            # --- 粘贴简历这条路也要能走通
            await js(s, "document.querySelector('#ivLeaveBtn').click()")
            await s.drain(1.2)
            await js(s, "document.querySelector('#ivTogglePasteBtn').click()")
            await s.drain(0.6)
            await js(
                s,
                """(() => {
                  const box = document.querySelector('#ivResumeText');
                  box.value = '李四 13900139000\\n订单系统：用 Python 写订单接口，日处理 12 万单\\n做过缓存与限流，接口稳定在 90ms';
                  box.dispatchEvent(new Event('input'));
                  document.querySelector('#ivCompany').value = '美团';
                  document.querySelector('#ivRole').value = '后端开发';
                  document.querySelector('#ivStartBtn').click();
                  return true;
                })()""",
            )
            await s.drain(3.0)
            paste = json.loads(
                await js(
                    s,
                    """JSON.stringify({
                      meta: document.querySelector('#ivCallMeta').textContent,
                      saying: document.querySelector('#ivSaying').textContent,
                      turns: document.querySelectorAll('#ivThread .iv-turn').length,
                      callHidden: document.querySelector('#ivCall').hidden
                    })""",
                )
            )
            print("  粘贴素材 →", json.dumps(paste, ensure_ascii=False))
            if paste["callHidden"] or not paste["saying"]:
                failures.append("粘贴简历后没能开始面试")
            if "美团" not in paste["meta"]:
                failures.append("粘贴路径没有带上公司/岗位")
            await shot(s, "iv_6_paste.png")


            errors = [e for e in s.errors() if "favicon" not in e]
            print("  console errors →", errors if errors else "none")
            if errors:
                failures.append(f"前端控制台报错：{errors[:2]}")
    finally:
        proc.kill()

    if failures:
        print("\n失败：")
        for item in failures:
            print(" -", item)
        return 1
    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
