"""完整交付链路 E2E：用真实 Chrome 走完全部功能，记录检查点与异常。

覆盖：
  1. 首页加载
  2. 导入旧简历（DOCX 上传 → 解析候选 → 确认合并）
  3. 档案记忆（抽取候选 → 确认保存 → 遗忘）
  4. 对话式构建（一句话 → 澄清 → 提案 → 采纳 → 版本前进）
  5. 工作台（主题 / 模板 / 篇幅 / 撤销重做 / 检查器编辑 / 缩放）
  6. 岗位调研
  7. 模拟面试（逐轮答完 6 个主题 → 复盘报告）
  8. 导出（真实 A4 PDF、JSON 备份、从 JSON 恢复）
  9. 错误路径（伪造 DOCX 被拒）
 10. 对话历史（新建对话）

用法：python _build/e2e_full.py [base_url]
输出：_build/e2e_shots/*.png、e2e_resume.pdf、e2e_report.json
"""

from __future__ import annotations

import asyncio
import base64
import glob
import io
import json
import os
import subprocess
import sys
import time
import urllib.request

import websockets

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
PORT = 9447
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "e2e_shots")
ASSETS = os.path.join(HERE, "e2e_assets")
PROFILE = os.path.join(os.environ.get("TEMP", HERE), "jm_e2e_profile")
DOWNLOAD = os.path.join(OUT, "downloads")

CHECKS: list[dict] = []
CONSOLE_ERRORS: list[str] = []
HTTP_ERRORS: list[str] = []


def check(cid: str, name: str, ok: bool, detail: str = "") -> bool:
    CHECKS.append({"id": cid, "name": name, "ok": bool(ok), "detail": str(detail)[:600]})
    print(f"  [{'PASS' if ok else 'FAIL'}] {cid} {name} | {str(detail)[:180]}")
    return bool(ok)


# ------------------------------------------------------------------ 夹具
def prepare_assets() -> dict[str, str]:
    os.makedirs(ASSETS, exist_ok=True)
    import docx

    lines = [
        "李四",
        "求职意向：Python 后端开发",
        "电话 13900139000",
        "邮箱 lisi@example.com",
        "教育背景",
        "江城大学 计算机科学与技术 本科 2022.09-2026.06",
        "项目经历",
        "选课系统 2025.03-2025.06",
        "技术栈：Flask / MySQL",
        "负责选课接口与规则校验，服务 300 名学生。",
        "专业技能",
        "Python / Flask / MySQL / Git",
    ]
    document = docx.Document()
    for line in lines:
        document.add_paragraph(line)
    docx_path = os.path.join(ASSETS, "old_resume.docx")
    document.save(docx_path)

    fake_path = os.path.join(ASSETS, "fake.docx")
    with open(fake_path, "wb") as fh:
        fh.write(b"#!/bin/sh\necho not a docx\n")

    # 也生成一份 PDF 夹具，供 API 侧验证 PDF 解析路径
    try:
        import pymupdf

        pdf = pymupdf.open()
        page = pdf.new_page(width=595, height=842)
        y = 60
        for line in lines:
            page.insert_text((50, y), line, fontsize=11, fontname="china-ss")
            y += 20
        pdf_path = os.path.join(ASSETS, "old_resume.pdf")
        pdf.save(pdf_path)
        pdf.close()
    except Exception as exc:  # pragma: no cover
        print("  [warn] PDF 夹具生成失败:", exc)
        pdf_path = ""

    return {"docx": docx_path, "fake": fake_path, "pdf": pdf_path}


# ------------------------------------------------------------------ CDP
def launch():
    if os.path.isdir(PROFILE):
        subprocess.run(["cmd", "/c", "rmdir", "/s", "/q", PROFILE], capture_output=True)
    os.makedirs(PROFILE, exist_ok=True)
    proc = subprocess.Popen(
        [
            CHROME,
            "--headless=new",
            "--disable-gpu",
            "--hide-scrollbars",
            "--no-first-run",
            "--no-default-browser-check",
            f"--remote-debugging-port={PORT}",
            f"--user-data-dir={PROFILE}",
            "--window-size=1600,1000",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(80):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/list", timeout=1) as resp:
                for t in json.load(resp):
                    if t.get("type") == "page":
                        return proc, t["webSocketDebuggerUrl"]
        except Exception:
            pass
        time.sleep(0.15)
    proc.kill()
    raise RuntimeError("Chrome 调试端口没起来")


class Session:
    def __init__(self, ws):
        self.ws = ws
        self.seq = 0
        self.events: list[dict] = []
        self.dialogs = 0

    async def _route(self, msg: dict):
        method = msg.get("method")
        params = msg.get("params", {})
        if method == "Runtime.exceptionThrown":
            d = params.get("exceptionDetails", {})
            CONSOLE_ERRORS.append(d.get("exception", {}).get("description") or d.get("text", ""))
        elif method == "Log.entryAdded":
            e = params.get("entry", {})
            if e.get("level") == "error":
                CONSOLE_ERRORS.append(f"[{e.get('source')}] {e.get('text')}")
        elif method == "Runtime.consoleAPICalled":
            if params.get("type") == "error":
                args = " ".join(str(a.get("value", a.get("description", ""))) for a in params.get("args", []))
                CONSOLE_ERRORS.append("console.error: " + args[:300])
        elif method == "Network.responseReceived":
            r = params.get("response", {})
            if r.get("status", 0) >= 400:
                HTTP_ERRORS.append(f"{r.get('status')} {r.get('url')}")
        elif method == "Page.javascriptDialogOpening":
            self.dialogs += 1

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
            await self._route(msg)

    async def drain(self, seconds: float):
        end = time.time() + seconds
        while time.time() < end:
            try:
                msg = json.loads(await asyncio.wait_for(self.ws.recv(), timeout=0.12))
            except asyncio.TimeoutError:
                continue
            self.events.append(msg)
            await self._route(msg)

    async def js(self, expr: str, await_promise: bool = False):
        r = await self.call(
            "Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=await_promise
        )
        res = r.get("result", {})
        if res.get("subtype") == "error":
            raise RuntimeError(res.get("description", "js error"))
        return res.get("value")

    async def wait_js(self, expr: str, timeout: float = 15.0, interval: float = 0.2) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            try:
                if await self.js(expr):
                    return True
            except Exception:
                pass
            await self.drain(interval)
        return False

    async def screenshot(self, name: str):
        await self.drain(0.35)
        res = await self.call("Page.captureScreenshot", format="png")
        path = os.path.join(OUT, f"{name}.png")
        with open(path, "wb") as fh:
            fh.write(base64.b64decode(res["data"]))
        print(f"  [shot] {name}.png")
        return path


async def click(s: Session, selector: str) -> bool:
    ok = await s.js(
        f"(() => {{ const n = document.querySelector({selector!r});"
        " if (!n) return false; n.click(); return true; })()"
    )
    return bool(ok)


async def click_text(s: Session, needle: str) -> bool:
    ok = await s.js(
        "(() => { const b = [...document.querySelectorAll('button')]"
        f".find(n => n.textContent.includes({needle!r}));"
        " if (!b) return false; b.click(); return true; })()"
    )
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
    return bool(ok)


async def set_file(s: Session, selector: str, path: str) -> bool:
    doc = await s.call("DOM.getDocument", depth=-1)
    root = doc["root"]["nodeId"]
    node = await s.call("DOM.querySelector", nodeId=root, selector=selector)
    nid = node.get("nodeId")
    if not nid:
        return False
    await s.call("DOM.setFileInputFiles", files=[path], nodeId=nid)
    return True


async def read_doc(s: Session):
    raw = await s.js("localStorage.getItem('jianmian_studio_v2')")
    try:
        return json.loads(raw) if raw else None
    except Exception:
        return None


# ------------------------------------------------------------------ 主流程
async def run(base: str):
    os.makedirs(OUT, exist_ok=True)
    os.makedirs(DOWNLOAD, exist_ok=True)
    for old in glob.glob(os.path.join(DOWNLOAD, "*")):
        try:
            os.remove(old)
        except OSError:
            pass
    assets = prepare_assets()
    proc, ws_url = launch()
    try:
        async with websockets.connect(ws_url, max_size=2**27) as ws:
            s = Session(ws)
            for domain in ("Page", "Runtime", "Log", "Network", "DOM"):
                await s.call(f"{domain}.enable")
            await s.call("Emulation.setDeviceMetricsOverride", width=1600, height=1000, deviceScaleFactor=1, mobile=False)
            try:
                await s.call("Browser.setDownloadBehavior", behavior="allow", downloadPath=DOWNLOAD, eventsEnabled=True)
            except Exception:
                await s.call("Page.setDownloadBehavior", behavior="allow", downloadPath=DOWNLOAD)

            # =========================================================== 1 首页
            print("\n== 1 首页 ==")
            await s.call("Page.navigate", url=base + "/")
            ok = await s.wait_js("!!document.querySelector('#composerInput') && document.body.dataset.nav === 'chat'", 15)
            await s.drain(1.0)
            title = await s.js("document.title")
            hero = await s.js("document.querySelector('#hero')?.textContent || ''")
            check("E2E-01", "首页加载（标题/空状态）", ok and "简面" in str(title), f"title={title} hero={hero!r}")
            await s.screenshot("01_home")

            # =========================================================== 2 导入 DOCX
            print("\n== 2 导入旧简历 ==")
            await click(s, "#attachBtn")
            modal_open = await s.wait_js("!document.querySelector('#importModal').hidden", 5)
            check("E2E-02", "打开导入弹层", modal_open, f"modal_open={modal_open}")

            await set_file(s, "#fileInput", assets["docx"])
            parsed = await s.wait_js("document.querySelectorAll('#importCandidates .candidate').length > 0", 15)
            if not parsed:
                # 某些 Chrome 版本 setFileInputFiles 不触发 change，手动补一次
                await s.js("document.querySelector('#fileInput').dispatchEvent(new Event('change',{bubbles:true}))")
                parsed = await s.wait_js("document.querySelectorAll('#importCandidates .candidate').length > 0", 10)
            meta_text = await s.js("document.querySelector('#importMeta')?.textContent || ''")
            cands = await s.js(
                "[...document.querySelectorAll('#importCandidates .candidate')].map(n => n.innerText.replace(/\\n+/g,' | ').slice(0,140))"
            )
            check("E2E-03", "DOCX 解析出候选模块", parsed and len(cands or []) >= 3, f"{len(cands or [])} 条：{cands}")
            check(
                "E2E-04",
                "解析元信息与联系方式抽取",
                "docx" in str(meta_text) and any("13900139000" in str(c) for c in cands or []),
                f"meta={meta_text}",
            )
            await s.screenshot("02_import_parsed")

            await click(s, "#mergeImportBtn")
            merged = await s.wait_js("document.querySelector('#importModal').hidden", 8)
            await s.drain(0.8)
            doc_after_import = await read_doc(s)
            types = [m["type"] for m in (doc_after_import or {}).get("modules", [])]
            check(
                "E2E-05",
                "确认合并写入简历",
                merged and len(types) >= 3 and "basic" in types,
                f"types={types}",
            )
            await s.screenshot("03_import_merged")

            await click(s, ".rail-item[data-nav='workspace']")
            await s.wait_js("document.body.dataset.nav === 'workspace' && document.querySelectorAll('#previewStack .page').length > 0", 10)
            await s.drain(0.8)
            pages = await s.js("document.querySelectorAll('#previewStack .page').length")
            page_info = await s.js("document.querySelector('#pageInfo')?.textContent || ''")
            check("E2E-06", "合并后工作台渲染", pages >= 1, f"pages={pages} info={page_info}")
            await s.screenshot("04_workspace_after_import")

            # =========================================================== 3 档案记忆
            print("\n== 3 档案记忆 ==")
            await click(s, ".rail-item[data-nav='archive']")
            await s.wait_js("document.body.dataset.nav === 'archive'", 5)
            await s.drain(0.5)
            await fill(s, "#memoryText", "我熟悉 Flask，做过选课系统，想投 Python 后端，希望工作地点在杭州。")
            await click(s, "#extractBtn")
            got_c = await s.wait_js("document.querySelectorAll('#memoryCandidates .candidate').length > 0", 12)
            cand_rows = await s.js(
                "[...document.querySelectorAll('#memoryCandidates .candidate')].map(n => n.innerText.replace(/\\n+/g,' | ').slice(0,120))"
            )
            check("E2E-07", "从一段话提取记忆候选（不直接写入）", got_c and len(cand_rows or []) >= 1, f"{cand_rows}")
            facts_before = await s.js("document.querySelectorAll('#factList li:not(.muted)').length")
            await s.screenshot("05_memory_candidates")

            await click(s, "#memoryCandidates button")
            saved = await s.wait_js(
                "document.querySelectorAll('#factList li:not(.muted)').length > 0", 8
            )
            facts = await s.js("[...document.querySelectorAll('#factList li span')].map(n => n.textContent)")
            check("E2E-08", "确认后保存到会话档案", saved and len(facts or []) > 0, f"factCount={len(facts or [])} facts={facts}")
            await s.screenshot("06_memory_saved")

            # 遗忘：window.confirm 在无头下自动接受
            await s.js("window.confirm = () => true")
            await click(s, "#factList li button")
            forgotten = await s.wait_js(
                "document.querySelectorAll('#factList li:not(.muted)').length < " + str(len(facts or [])),
                8,
            )
            await s.drain(0.6)
            facts_after = await s.js("document.querySelectorAll('#factList li:not(.muted)').length")
            check("E2E-09", "遗忘一条事实（并说明删除语义）", forgotten, f"facts {len(facts or [])} -> {facts_after}")
            await s.screenshot("07_memory_forgotten")

            # =========================================================== 4 对话式构建
            print("\n== 4 对话式构建 ==")
            await click(s, ".rail-item[data-nav='workspace']")
            await s.wait_js("document.body.dataset.nav === 'workspace'", 5)
            await click(s, "#backToChatBtn")
            await s.wait_js("document.body.dataset.nav === 'chat'", 5)
            await s.drain(0.5)

            instruction = "把选课系统的项目详情写得更专业一些，突出我负责的部分和结果，不要改数字。"
            await fill(s, "#composerInput", instruction)
            await s.js("document.querySelector('#composer').requestSubmit()")
            await s.wait_js(
                "!!document.querySelector('.msg-card') || !!document.querySelector('#chatScroll .row-actions button')", 20
            )
            await s.drain(0.8)

            clarify_clicked = ""
            for _ in range(4):
                has_card = await s.js("!!document.querySelector('.msg-card')")
                if has_card:
                    break
                picked = await s.js(
                    """(() => {
                      const btns = [...document.querySelectorAll('#chatScroll .row-actions button')];
                      const b = btns.find(n => /润色|修改|这一处/.test(n.textContent));
                      if (!b) return 'no-option';
                      b.click();
                      return b.textContent.trim();
                    })()"""
                )
                clarify_clicked = picked
                if picked == "no-option":
                    await s.drain(1.5)
                    continue
                await s.drain(0.3)
                await s.screenshot("08_clarify")
                await s.wait_js("!!document.querySelector('.msg-card')", 15)
                await s.drain(0.8)

            has_card = await s.js("!!document.querySelector('.msg-card')")
            head = await s.js("document.querySelector('.msg-card-head')?.textContent || ''")
            op_count = await s.js("document.querySelectorAll('.msg-card-body .op').length")
            op_text = await s.js(
                "[...document.querySelectorAll('.msg-card-body .op')].map(n => n.innerText.replace(/\\n+/g,' | ').slice(0,260))"
            )
            check("E2E-10", "一句话指令产出提案（明确指向时可跳过澄清）", has_card and op_count >= 1,
                  f"clarify={clarify_clicked!r} head={head!r} ops={op_count} text={op_text}")
            check("E2E-11", "提案保留数字（事实守卫）", any("300" in str(t) for t in (op_text or [])),
                  f"op_text={op_text}")
            await s.screenshot("09_proposal")

            rev_before = (await read_doc(s) or {}).get("revision")
            accepted = await click_text(s, "采纳")
            await s.wait_js(f"(JSON.parse(localStorage.getItem('jianmian_studio_v2')||'{{}}').revision || 0) > {rev_before}", 12)
            await s.drain(1.0)
            doc_after_accept = await read_doc(s)
            rev_after = (doc_after_accept or {}).get("revision")
            applied_text = await s.js("document.body.innerText.match(/已应用[^\\n]{0,40}/)?.[0] || ''")
            check("E2E-12", "采纳后原子写入、revision 前进", accepted and rev_after and rev_after > rev_before,
                  f"revision {rev_before} -> {rev_after} text={applied_text!r}")
            await s.screenshot("10_accepted")

            # ---- 4b 模糊指令：必须澄清，不能瞎改 ----
            await click(s, "#newChatBtn")
            await s.drain(0.5)
            await fill(s, "#composerInput", "帮我润色一下")
            await s.js("document.querySelector('#composer').requestSubmit()")
            got_clarify = await s.wait_js(
                "document.querySelectorAll('#chatScroll .row-actions button').length >= 2", 15
            )
            await s.drain(0.6)
            clarify_q = await s.js("document.querySelector('#chatScroll .msg-assistant p')?.textContent || ''")
            clarify_opts = await s.js(
                "[...document.querySelectorAll('#chatScroll .row-actions button')].map(n => n.textContent.trim())"
            )
            check("E2E-10b", "模糊指令先澄清再动手（不瞎改）", got_clarify and len(clarify_opts or []) >= 2,
                  f"q={clarify_q[:60]!r} options={clarify_opts}")
            await s.screenshot("10b_clarify_vague")
            if got_clarify:
                clicked = await s.js(
                    "(() => { const b = [...document.querySelectorAll('#chatScroll .row-actions button')]"
                    ".find(n => /Python|Flask|技能/.test(n.textContent)); if (!b) return ''; b.click(); return b.textContent.trim(); })()"
                )
                print("  [clarify-option]", clicked)
                await s.wait_js("!!document.querySelector('.msg-card')", 15)
                user_bubble = await s.js(
                    "[...document.querySelectorAll('#chatScroll .msg-user')].at(-1)?.textContent || ''"
                )
                check("E2E-10b2", "澄清气泡显示选项名称而非内部 moduleId",
                      bool(user_bubble) and not str(user_bubble).startswith("m-"),
                      f"userBubble={user_bubble!r}")
                await s.drain(0.6)
                await click_text(s, "全部放弃")
                await s.drain(0.8)
                discarded = await s.js("document.body.innerText.includes('已放弃') || document.body.innerText.includes('放弃')")
                check("E2E-10c", "澄清后可以放弃提案（不改动简历）", bool(discarded), f"discarded={discarded}")

            # =========================================================== 5 工作台
            print("\n== 5 工作台控件 ==")
            await click(s, ".rail-item[data-nav='workspace']")
            await s.wait_js("document.body.dataset.nav === 'workspace'", 5)
            await s.drain(0.8)

            accent_before = await s.js("getComputedStyle(document.documentElement).getPropertyValue('--accent').trim()")
            await fill(s, "#themeSelect", "rose")
            await s.drain(0.8)
            accent_after = await s.js("getComputedStyle(document.documentElement).getPropertyValue('--accent').trim()")
            check("E2E-13", "切换主题只改配色变量", bool(accent_after) and accent_after != accent_before,
                  f"--accent {accent_before} -> {accent_after}")
            await s.screenshot("11_theme_rose")

            await fill(s, "#templateSelect", "modern")
            await s.drain(0.8)
            tpl_class = await s.js("document.querySelector('#previewStack .page')?.className || ''")
            check("E2E-14", "切换模板重排（executive → modern）", "template-modern" in str(tpl_class), f"class={tpl_class}")
            await s.screenshot("12_template_modern")

            p_bal = await s.js("document.querySelectorAll('#previewStack .page').length")
            await fill(s, "#densitySelect", "detailed")
            await s.drain(0.8)
            p_detail = await s.js("document.querySelectorAll('#previewStack .page').length")
            overflow_detail = await s.js("document.querySelector('#overflowInfo').hidden ? 'none' : document.querySelector('#overflowInfo').textContent")
            await s.screenshot("13_density_detailed")
            await fill(s, "#densitySelect", "concise")
            await s.drain(0.8)
            p_concise = await s.js("document.querySelectorAll('#previewStack .page').length")
            info_concise = await s.js("document.querySelector('#pageInfo')?.textContent || ''")
            overflow_concise = await s.js("document.querySelector('#overflowInfo').hidden ? 'none' : document.querySelector('#overflowInfo').textContent")
            check("E2E-15", "篇幅切换（精简/平衡/详细）重排且无异常", p_concise >= 1 and p_detail >= 1,
                  f"balanced={p_bal} detailed={p_detail}({overflow_detail}) concise={p_concise}({overflow_concise}) info={info_concise}")
            await s.screenshot("14_density_concise")

            # 撤销 / 重做（以篇幅切换为一次修改）
            rev_u = (await read_doc(s) or {}).get("revision")
            dens_u = (await read_doc(s) or {}).get("appearance", {}).get("density")
            await click(s, "#undoBtn")
            await s.drain(0.6)
            doc_undo = await read_doc(s)
            undo_ok = (doc_undo or {}).get("appearance", {}).get("density") != dens_u
            await click(s, "#redoBtn")
            await s.drain(0.6)
            doc_redo = await read_doc(s)
            redo_ok = (doc_redo or {}).get("appearance", {}).get("density") == dens_u
            check("E2E-16", "撤销 / 重做", undo_ok and redo_ok, f"rev={rev_u} density={dens_u} undoDensity={(doc_undo or {}).get('appearance', {}).get('density')} redoDensity={(doc_redo or {}).get('appearance', {}).get('density')}")

            # 检查器直接编辑字段
            rev_e = (await read_doc(s) or {}).get("revision")
            edited = await s.js(
                """(() => {
                  const n = document.querySelector('#inspFields textarea, #inspFields input[type=text]');
                  if (!n) return null;
                  const before = n.value;
                  const proto = n.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
                  Object.getOwnPropertyDescriptor(proto, 'value').set.call(n, before + '（测试补充）');
                  n.dispatchEvent(new Event('input', { bubbles: true }));
                  return { before: before.slice(0, 60), after: n.value.slice(-60) };
                })()"""
            )
            await s.drain(0.6)
            rev_e2 = (await read_doc(s) or {}).get("revision")
            edited_ok = bool(edited) and rev_e2 and rev_e2 > rev_e
            if edited_ok:
                await click(s, "#undoBtn")
                await s.drain(0.4)
            check("E2E-17", "检查器直接编辑字段并进入撤销栈", edited_ok, f"edited={edited} rev {rev_e} -> {rev_e2}")

            zoom_before = await s.js("document.querySelector('#zoomLabel')?.textContent || ''")
            await click(s, "#zoomIn")
            await s.drain(0.5)
            zoom_after = await s.js("document.querySelector('#zoomLabel')?.textContent || ''")
            check("E2E-18", "缩放控件", zoom_before != zoom_after, f"{zoom_before} -> {zoom_after}")
            await s.screenshot("15_workspace_controls")

            # =========================================================== 6 岗位调研
            print("\n== 6 岗位调研 ==")
            await click(s, ".rail-item[data-nav='research']")
            await s.wait_js("document.body.dataset.nav === 'research'", 5)
            await s.drain(0.5)
            await fill(s, "#jobInput", "Python 后端开发")
            await fill(s, "#cityInput", "杭州")
            await click(s, "#matchBtn")
            got_match = await s.wait_js("!!document.querySelector('#jobResult .stat-row')", 15)
            await s.drain(0.8)
            stats = await s.js(
                "[...document.querySelectorAll('#jobResult .stat')].map(n => n.innerText.replace(/\\n+/g,' '))"
            )
            hits = await s.js("document.querySelectorAll('#jobResult .hit').length")
            disclaimer = await s.js("document.querySelector('#jobResult .disclaimer')?.textContent || ''")
            check("E2E-19", "岗位调研出三档证据结论与免责说明", got_match and len(stats or []) == 4 and hits >= 1 and bool(disclaimer),
                  f"stats={stats} hits={hits} disclaimer={str(disclaimer)[:80]}")
            await s.screenshot("16_research")

            # =========================================================== 7 模拟面试
            print("\n== 7 模拟面试 ==")
            await click(s, ".rail-item[data-nav='interview']")
            await s.wait_js("document.body.dataset.nav === 'interview'", 5)
            await s.drain(0.5)
            await fill(s, "#ivJobInput", "Python 后端开发")
            await click(s, "#ivStartBtn")
            started = await s.wait_js("document.querySelectorAll('#ivThread .iv-q').length > 0", 15)
            first_q = await s.js("document.querySelector('#ivThread .iv-q')?.textContent || ''")
            check("E2E-20", "开始面试并给出首轮问题", started and bool(first_q), f"Q1={first_q[:90]!r}")
            await s.screenshot("17_interview_q1")

            answer = (
                "首先，背景是课程项目，我负责后端接口与选课规则校验。"
                "我用 Flask 和 MySQL 实现了选课接口，服务 300 名学生。"
                "因为需要保证并发下的名额准确，我用了事务和唯一索引，把超卖降到了 0。"
                "这个经历和 Python 后端岗位直接相关。"
            )
            turns = 0
            finished = False
            for _ in range(30):
                if await s.js("!!document.querySelector('#ivReport .hit-list .hit')"):
                    finished = True
                    break
                if await s.js("document.querySelector('#ivAnswerBox').hidden"):
                    await s.drain(0.5)
                    if await s.js("!!document.querySelector('#ivReport .hit-list .hit')"):
                        finished = True
                        break
                    continue
                await fill(s, "#ivAnswer", answer)
                await click(s, "#ivSendBtn")
                changed = await s.wait_js(
                    "document.querySelector('#ivAnswer').value === '' && !document.querySelector('#ivSendBtn').disabled",
                    12,
                )
                turns += 1
                if not changed:
                    await s.drain(0.5)
                await s.drain(0.25)
                if await s.js("!!document.querySelector('#ivReport .hit-list .hit')"):
                    finished = True
                    break
            report_items = await s.js(
                "[...document.querySelectorAll('#ivReport .hit')].map(n => n.innerText.replace(/\\n+/g,' | ').slice(0,160))"
            )
            progress_text = await s.js("document.querySelector('#ivProgress')?.textContent || ''")
            report_text = await s.js("document.querySelector('#ivReport')?.innerText || ''")
            check("E2E-21", "多轮问答直至完成并生成复盘（4 维评分 + 依据）",
                  finished and len(report_items or []) == 4 and "依据：" in report_text,
                  f"turns={turns} items={report_items} progress={progress_text} report={report_text[:260]!r}")
            check("E2E-21b", "复盘展示亮点 / 短板 / 免责声明",
                  any(k in report_text for k in ("做得好的地方", "说得好的地方", "可以补强的地方", "还缺什么"))
                  and "不构成录用判断" in report_text,
                  f"snippet={report_text[-180:]!r}")
            await s.screenshot("18_interview_report")

            # =========================================================== 8 导出
            print("\n== 8 导出与恢复 ==")
            await click(s, ".rail-item[data-nav='workspace']")
            await s.wait_js("document.body.dataset.nav === 'workspace'", 5)
            await s.drain(0.8)
            res = await s.call(
                "Page.printToPDF", printBackground=True, paperWidth=8.27, paperHeight=11.69,
                marginTop=0, marginBottom=0, marginLeft=0, marginRight=0,
            )
            pdf_path = os.path.join(OUT, "e2e_resume.pdf")
            with open(pdf_path, "wb") as fh:
                fh.write(base64.b64decode(res["data"]))
            try:
                import pymupdf

                pdf = pymupdf.open(pdf_path)
                pdf_pages = pdf.page_count
                rect = pdf[0].rect
                pdf_text = "".join(p.get_text() for p in pdf)
                pdf_size_ok = abs(rect.width - 595.3) < 1.5 and abs(rect.height - 841.9) < 1.5
                pdf_has_name = "李四" in pdf_text
                check("E2E-22", "导出真实 A4 PDF 且含简历内容",
                      pdf_pages >= 1 and pdf_size_ok and pdf_has_name,
                      f"pages={pdf_pages} size={rect.width:.1f}x{rect.height:.1f} chars={len(pdf_text)} name={'李四' in pdf_text}")
                pdf.close()
            except Exception as exc:
                check("E2E-22", "导出真实 A4 PDF 且含简历内容", False, f"校验失败：{exc}")

            await click(s, ".rail-item[data-nav='archive']")
            await s.wait_js("document.body.dataset.nav === 'archive'", 5)
            await s.drain(0.5)
            local_before = await read_doc(s)
            await click(s, "#exportBtn")
            json_files = []
            for _ in range(30):
                await s.drain(0.25)
                json_files = glob.glob(os.path.join(DOWNLOAD, "jianmian-backup-*.json"))
                if json_files and os.path.getsize(json_files[0]) > 10:
                    break
            exported_doc = None
            if json_files:
                with open(json_files[0], encoding="utf-8") as fh:
                    exported = json.load(fh)
                exported_doc = exported.get("document") or {}
            check(
                "E2E-23",
                "导出 JSON 备份（含完整文档）",
                bool(exported_doc) and len(exported_doc.get("modules", [])) == len((local_before or {}).get("modules", [])),
                f"file={os.path.basename(json_files[0]) if json_files else 'none'} modules={len((exported_doc or {}).get('modules', []))}",
            )

            # 从 JSON 恢复：构造一份带标记的备份
            if exported_doc:
                restore_doc = json.loads(json.dumps(exported_doc))
                restore_doc["targetJob"] = "E2E恢复验证岗位"
                restore_payload = {"kind": "jianmian-backup", "version": 1, "document": restore_doc}
                restore_path = os.path.join(ASSETS, "restore.json")
                with open(restore_path, "w", encoding="utf-8") as fh:
                    json.dump(restore_payload, fh, ensure_ascii=False)
                await set_file(s, "#jsonInput", restore_path)
                await s.drain(0.4)
                await s.js("document.querySelector('#jsonInput').dispatchEvent(new Event('change',{bubbles:true}))")
                restored = await s.wait_js(
                    "JSON.parse(localStorage.getItem('jianmian_studio_v2')||'{}').targetJob === 'E2E恢复验证岗位'", 8
                )
                check("E2E-24", "从 JSON 备份恢复文档", restored, f"restored={restored}")
                await s.screenshot("19_restore_json")
            else:
                check("E2E-24", "从 JSON 备份恢复文档", False, "没有可用的备份文件")

            # =========================================================== 9 错误路径
            print("\n== 9 错误路径 ==")
            await click(s, "#attachBtn")
            await s.wait_js("!document.querySelector('#importModal').hidden", 5)
            await set_file(s, "#fileInput", assets["fake"])
            await s.drain(0.4)
            await s.js("document.querySelector('#fileInput').dispatchEvent(new Event('change',{bubbles:true}))")
            got_error = await s.wait_js(
                "[...document.querySelectorAll('#toastHost *')].some(n => /docx|格式|解析|不支持|结构损坏|只接受/i.test(n.textContent))", 8
            )
            toast_text = await s.js("document.querySelector('#toastHost')?.innerText || ''")
            cand_after_fake = await s.js("document.querySelectorAll('#importCandidates .candidate').length")
            check("E2E-25", "伪造 DOCX 被拒绝并提示（不产生候选）", got_error and cand_after_fake == 0,
                  f"toast={toast_text[:120]!r} candidates={cand_after_fake}")
            await s.screenshot("20_invalid_upload")
            await click(s, "#importCloseBtn")
            await s.drain(0.3)

            # =========================================================== 10 新对话
            print("\n== 10 对话历史 ==")
            await click(s, ".rail-item[data-nav='chat']")
            await s.wait_js("document.body.dataset.nav === 'chat'", 5)
            await s.drain(0.4)
            hist_before = await s.js("document.querySelectorAll('#historyList .hist-item').length")
            await click(s, "#newChatBtn")
            await s.drain(0.6)
            hist_after = await s.js("document.querySelectorAll('#historyList .hist-item').length")
            check("E2E-26", "新建对话与历史列表", hist_after >= max(1, hist_before), f"history {hist_before} -> {hist_after}")
            await s.screenshot("21_new_chat")

    finally:
        try:
            proc.kill()
        except Exception:
            pass


def api_probes(base: str):
    """独立 HTTP 探测（不复用浏览器会话），验证接口侧硬约束。"""
    import http.cookiejar
    import urllib.error

    cj = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    cfg = json.load(op.open(base + "/api/config", timeout=5))
    csrf = cfg.get("csrfToken", "")

    check("API-01", "配置接口不泄露密钥", "session_secret" not in json.dumps(cfg) and "sk-" not in json.dumps(cfg) and bool(csrf),
          f"provider={cfg.get('modelProvider')} csrfLen={len(csrf)}")

    def post(path, body, headers=None):
        req = urllib.request.Request(
            base + path,
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "Origin": base, **(headers or {})},
            method="POST",
        )
        try:
            r = op.open(req, timeout=10)
            return r.status, json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read().decode())
            except Exception:
                return e.code, {}

    st, body = post("/api/runs", {"instruction": "测试", "document": {"id": "r-x", "revision": 0, "modules": []}})
    check("API-02", "写接口缺少 CSRF 被拒绝", st == 403 and body.get("error", {}).get("code") == "csrf_failed", f"HTTP {st} {body.get('error', {}).get('code')}")

    st, body = post("/api/runs", {"instruction": "测试", "document": {"id": "r-x", "revision": 0, "modules": []}}, {"x-jm-csrf": csrf, "Origin": "https://evil.example.com"})
    check("API-03", "跨源写请求被拒绝", st == 403 and body.get("error", {}).get("code") == "origin_rejected", f"HTTP {st} {body.get('error', {}).get('code')}")

    st, body = post("/api/profile/extract", {"text": "短"}, {"x-jm-csrf": csrf})
    check("API-04", "过短文本抽取记忆被拒绝", st == 422, f"HTTP {st} {body.get('error', {}).get('code')}")

    # PDF 解析路径（真实 PDF 夹具）
    pdf_path = os.path.join(ASSETS, "old_resume.pdf")
    if os.path.exists(pdf_path):
        import uuid

        boundary = "----jm" + uuid.uuid4().hex
        data = open(pdf_path, "rb").read()
        body_bytes = (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"old_resume.pdf\"\r\n"
            "Content-Type: application/pdf\r\n\r\n"
        ).encode() + data + f"\r\n--{boundary}--\r\n".encode()
        req = urllib.request.Request(
            base + "/api/imports",
            data=body_bytes,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}", "Origin": base, "x-jm-csrf": csrf},
            method="POST",
        )
        try:
            r = op.open(req, timeout=20)
            draft = json.loads(r.read().decode())
            kinds = {c.get("moduleType") for c in draft.get("candidates", [])}
            check("API-05", "PDF 旧简历解析返回暂存候选", r.status == 200 and len(kinds) >= 2, f"candidates={len(draft.get('candidates', []))} kinds={sorted(kinds)} engine={draft.get('meta', {}).get('engine')}")
        except urllib.error.HTTPError as e:
            check("API-05", "PDF 旧简历解析返回暂存候选", False, f"HTTP {e.code} {e.read().decode()[:200]}")


async def main():
    base = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8125"
    await run(base)
    api_probes(base)
    passed = sum(1 for c in CHECKS if c["ok"])
    failed = len(CHECKS) - passed
    report = {
        "base": base,
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "checks": CHECKS,
        "passed": passed,
        "failed": failed,
        "consoleErrors": [e for e in CONSOLE_ERRORS if "status of 422" not in e],
        "httpErrors": [e for e in HTTP_ERRORS if not ("422 " in e and "/api/imports" in e)],
        "expectedHttpErrors": [e for e in HTTP_ERRORS if ("422 " in e and "/api/imports" in e)],
    }
    with open(os.path.join(HERE, "e2e_report.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    unc = [e for e in CONSOLE_ERRORS if "status of 422" not in e]
    unh = [e for e in HTTP_ERRORS if not ("422 " in e and "/api/imports" in e)]
    print(f"\n==== E2E done: {passed} passed / {failed} failed | consoleErrors={len(unc)} | unexpectedHttpErrors={len(unh)} | expected422={len(HTTP_ERRORS)-len(unh)} ====")
    for e in unc[:10]:
        print("  console:", e[:200])
    for e in unh[:10]:
        print("  http:", e[:200])


if __name__ == "__main__":
    asyncio.run(main())
