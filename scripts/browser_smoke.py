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
BASE_URL = os.getenv("JIANMIAN_BASE_URL", "http://127.0.0.1:8000").rstrip("/")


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
            await call("Page.navigate", {"url":BASE_URL + "/"})
            await asyncio.sleep(2)
            assert await evaluate("document.querySelector('[data-page=workspace]') !== null"), "workspace failed to boot"
            assert await evaluate("document.querySelector('#onboarding').hidden === false"), "first-use guide did not open"
            assert await evaluate("document.querySelector('#onboardingStep').textContent.includes('1 / 5')"), "guide should have 5 steps"
            await evaluate("document.querySelector('#onboardingNext').click()")
            assert await evaluate("document.querySelector('#onboardingStep').textContent.includes('2 / 5') && document.querySelector('#onboardingTitle').textContent.length > 0"), "guide next step failed"
            await evaluate("document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}))")
            assert await evaluate("document.querySelector('#onboarding').hidden === true && localStorage.getItem('jianmian_onboarding_v1') === 'done'"), "Escape did not close the guide"
            await evaluate("localStorage.removeItem('jianmian_onboarding_v1')")
            await call("Page.reload")
            await asyncio.sleep(1)
            assert await evaluate("document.querySelector('#onboarding').hidden === false"), "guide should reopen without stored flag"
            await evaluate("document.querySelector('#onboardingSkip').click()")
            assert await evaluate("localStorage.getItem('jianmian_onboarding_v1') === 'done'"), "skip did not persist"
            await evaluate("localStorage.setItem('jianmian_chats_v1', JSON.stringify([{id:'a',title:'Alpha chat',updatedAt:2,messages:[{role:'user',text:'alpha keyword'}]},{id:'b',title:'Beta chat',updatedAt:1,messages:[{role:'user',text:'beta keyword'}]}]))")
            await call("Page.reload")
            await asyncio.sleep(1)
            await evaluate("document.querySelector('#historySearch').value='  BETA  '; document.querySelector('#historySearch').dispatchEvent(new Event('input',{bubbles:true}))")
            assert await evaluate("document.querySelectorAll('#historyList .hist-row').length === 1 && document.querySelector('#historyList .hist-title').textContent === 'Beta chat'"), "history search failed"
            await evaluate("window.confirm=()=>true; document.querySelector('#historyList .hist-delete').click()")
            assert await evaluate("JSON.parse(localStorage.getItem('jianmian_chats_v1')).length === 1"), "single history delete failed"
            print("PASS first-use guide skip and searchable/deletable history")
            await evaluate("document.querySelector('#attachBtn').click()")
            await evaluate("document.querySelector('#manualImportText').value='林同学\\n求职意向：Python 后端开发\\n教育背景\\n2023.09-2027.06 江城大学 计算机科学与技术 本科\\n项目经历\\n选课系统 2025.03-2025.06\\n技术栈：Flask、SQLite\\n负责课程选课接口开发并编写自动化测试。'; document.querySelector('#manualImportBtn').click()")
            await asyncio.sleep(1)
            assert await evaluate("document.querySelectorAll('#importCandidates .candidate').length >= 2"), "manual import did not produce candidates"
            assert await evaluate("document.querySelector('#manualImportText').value.includes('江城大学')"), "pasted text must stay visible until the user finishes reviewing"
            review = await evaluate("""(() => {
              const cards=[...document.querySelectorAll('#importCandidates .candidate')];
              const heads=cards.map(c=>c.querySelector('.candidate-head')?.textContent||'');
              const proj=cards.find(c=>(c.querySelector('.candidate-head')?.textContent||'').includes('项目'));
              if (!proj) return {ok:false, heads};
              const areas=[...proj.querySelectorAll('textarea')];
              const area=areas.find(t=>t.value.includes('负责课程'));
              if (!area) return {ok:false, heads, values:areas.map(t=>t.value)};
              area.value='负责选课接口开发与自动化测试（已校对）';
              area.dispatchEvent(new Event('input',{bubbles:true}));
              const edu=cards.find(c=>(c.querySelector('.candidate-head')?.textContent||'').includes('教育'));
              if (edu) edu.querySelector('input[type=checkbox]').click();
              return {ok:Boolean(edu), heads};
            })()""")
            assert review["ok"], f"candidate edit/reject controls missing: {review}"
            await evaluate("document.querySelector('#mergeImportBtn').click()")
            await asyncio.sleep(.5)
            merged = await evaluate("(() => { const d=JSON.parse(localStorage.getItem('jianmian_studio_v2')); const p=d.modules.find(m=>m.type==='project'); return {n:d.modules.length, hasEdu:d.modules.some(m=>m.type==='education'), desc:p?.data?.desc||''}; })()")
            assert merged["n"] >= 2, "confirmed import failed"
            assert merged["hasEdu"] is False, "unchecked candidate should not be merged"
            assert merged["desc"] == "负责选课接口开发与自动化测试（已校对）", "edited candidate field was not merged"
            assert await evaluate("document.querySelectorAll('.market-link-grid a[target=_blank][rel*=noopener]').length >= 4"), "employment links are missing"
            await evaluate("document.body.classList.add('iv-fullscreen')")
            assert await evaluate("getComputedStyle(document.querySelector('.rail')).display === 'none' && getComputedStyle(document.querySelector('#ivThread')).display === 'none'"), "immersive interview layout failed"
            await evaluate("document.body.classList.remove('iv-fullscreen')")
            print("PASS resume text import, review/merge, research links, immersive interview layout")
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

            # 面试：必须先显式选用简历素材；选中后真实进入沉浸式通话间，Esc 可离开
            interview_doc = {
                "id": "browser-interview", "schemaVersion": "1.1", "revision": 1, "targetJob": "后端工程师",
                "modules": [
                    {"id": "basic", "type": "basic", "order": 1, "data": {"name": "测试用户", "job": "后端工程师"}},
                    {"id": "proj", "type": "project", "order": 2, "data": {
                        "proj_name": "选课系统", "role": "后端", "time": "2025.03-2025.06",
                        "tech": "Flask、SQLite", "desc": "负责选课接口开发，服务 300 名学生。"}},
                    {"id": "summary", "type": "summary", "order": 3, "data": {"eval": "熟悉 Python 与 Flask。"}},
                ],
                "appearance": {"template": "modern", "theme": "navy", "density": "balanced", "zoom": 0.75},
                "recovery": [],
            }
            await evaluate("localStorage.setItem('jianmian_studio_v2', " + json.dumps(json.dumps(interview_doc, ensure_ascii=False)) + ")")
            await call("Page.reload")
            await asyncio.sleep(1.5)
            await evaluate("document.querySelector('[data-nav=interview]').click()")
            await asyncio.sleep(.8)
            await evaluate("document.querySelector('#ivRole').value='后端工程师'; document.querySelector('#ivStartBtn').click()")
            assert await evaluate("document.querySelector('#ivCall').hidden === true && (document.querySelector('.toast-host')?.innerText||'').includes('先选这一场用哪份简历')"), "interview should require an explicit resume choice"
            await evaluate("document.querySelector('#ivUseLocalBtn').click()")
            assert await evaluate("document.querySelector('#ivUseLocalBtn').textContent.includes('已选用当前简历')"), "using current resume was not acknowledged"
            await evaluate("document.querySelector('#ivStartBtn').click()")
            await asyncio.sleep(2)
            diag = await evaluate("({callHidden:document.querySelector('#ivCall').hidden, full:document.body.classList.contains('iv-fullscreen'), toast:(document.querySelector('.toast-host')?.innerText||''), btn:document.querySelector('#ivStartBtn').textContent, disabled:document.querySelector('#ivStartBtn').disabled, setupHidden:document.querySelector('#ivSetup').hidden, role:document.querySelector('#ivRole').value})")
            assert diag["callHidden"] is False and diag["full"] is True, f"interview call did not open in immersive mode: {diag}"
            assert await evaluate("document.activeElement && document.activeElement.id === 'ivAnswer'"), "answer input should receive focus"
            await evaluate("document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}))")
            await asyncio.sleep(.5)
            assert await evaluate("!document.body.classList.contains('iv-fullscreen') && document.querySelector('#ivCall').hidden === true && document.querySelector('#ivSetup').hidden === false"), "Escape did not leave the interview room"
            print("PASS explicit resume choice, immersive interview call, focus and Escape leave")

            await call("Emulation.setDeviceMetricsOverride", {"width":390,"height":844,"deviceScaleFactor":1,"mobile":True})
            mobile = await evaluate("({inspector:getComputedStyle(document.querySelector('.wb-inspector')).display, width:document.documentElement.scrollWidth, viewport:innerWidth})")
            assert mobile["inspector"] != "none", "mobile editor fields are hidden"
            assert mobile["width"] <= mobile["viewport"] + 2, f"mobile page overflows horizontally: {mobile}"
            assert await evaluate("document.querySelector('.page') !== null"), "mobile resume preview missing"
            await evaluate("document.querySelector('#onboarding').hidden=false")
            guide = await evaluate("(() => { const r=document.querySelector('.onboarding-card').getBoundingClientRect(); return {w:r.width, vw:innerWidth}; })()")
            assert guide["w"] <= guide["vw"], f"onboarding card overflows on mobile: {guide}"
            await evaluate("document.querySelector('#onboarding').hidden=true")
            print("PASS 390px editor, preview, responsive width and guide fit")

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
