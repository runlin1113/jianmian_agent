"""Interview experience regressions: resume requirement, model failure handling,
prompt version/context assembly, and the immersive-call frontend contract.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from jianmian.adapters.model_mock import MockModelProvider
from jianmian.api.app import create_app
from jianmian.application.container import build_container
from jianmian.application.services import Services
from jianmian.config import Settings
from jianmian.domain import errors
from jianmian.ports.model import ModelResult

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "apps" / "web"


def _services(tmp_path, **overrides) -> Services:
    values = dict(
        env="test", debug=True, model_provider="mock",
        session_secret="test-secret-key-for-hmac-only",
        job_db_path=str(tmp_path / "jobs.sqlite3"),
        rate_limit_per_minute=10_000, rate_limit_burst=5_000,
        daily_token_budget=1_000_000,
    )
    values.update(overrides)
    return Services.build(build_container(Settings(**values)))


def _client(services: Services):
    return TestClient(create_app(services=services, settings=services.container.settings))


def _csrf(client) -> dict[str, str]:
    return {"x-jm-csrf": client.get("/api/config").json()["csrfToken"]}


class _CapturingModel(MockModelProvider):
    def __init__(self):
        super().__init__()
        self.requests = []

    async def generate(self, request):
        self.requests.append(request)
        return await super().generate(request)


class _RaisingModel(MockModelProvider):
    async def generate(self, request):
        raise RuntimeError("upstream detail sk-secret-should-not-leak")


class _NotOkModel(MockModelProvider):
    async def generate(self, request):
        return ModelResult(ok=False, error="upstream detail sk-secret-should-not-leak")


class _EmptyQuestionModel(MockModelProvider):
    async def generate(self, request):
        return ModelResult(ok=True, structured={"question": ""})


def test_interview_cannot_start_without_a_usable_resume(client, csrf, empty_doc):
    missing = client.post("/api/interviews", json={"role": "后端开发"}, headers=csrf)
    assert missing.status_code == 422
    assert missing.json()["error"]["code"] == "contract_violation"
    assert "简历" in missing.json()["error"]["message"]

    blank = client.post("/api/interviews", json={"role": "后端开发", "document": empty_doc}, headers=csrf)
    assert blank.status_code == 422
    assert "空" in blank.json()["error"]["message"]


def test_interview_without_server_key_fails_clearly_instead_of_using_mock(tmp_path, sample_doc):
    services = _services(tmp_path, model_provider="deepseek", owner_key=None)
    try:
        with _client(services) as client:
            response = client.post("/api/interviews", json={
                "role": "后端开发", "document": sample_doc,
            }, headers=_csrf(client))
        assert response.status_code == 503
        error = response.json()["error"]
        assert error["code"] == "model_unavailable"
        assert "Key" in error["message"]
        assert error["retryable"] is False
        assert "Traceback" not in response.text and "sk-" not in response.text
        assert services.interviews._sessions == {}, "模型不可用时不能留下半截面试会话"
    finally:
        services.shutdown()


@pytest.mark.parametrize("model_factory", [_RaisingModel, _NotOkModel])
def test_interview_provider_failure_returns_readable_503_without_leaking(tmp_path, sample_doc, model_factory):
    services = _services(tmp_path, model_provider="deepseek", owner_key="sk-test-placeholder")
    services.container.model_for = lambda *args, **kwargs: model_factory()
    try:
        with _client(services) as client:
            response = client.post("/api/interviews", json={
                "role": "后端开发", "document": sample_doc,
            }, headers=_csrf(client))
        assert response.status_code == 503
        error = response.json()["error"]
        assert error["code"] == "upstream_unavailable"
        assert "面试官模型" in error["message"]
        assert error["retryable"] is True
        assert "sk-secret-should-not-leak" not in response.text
        assert "RuntimeError" not in response.text
        assert services.interviews._sessions == {}
    finally:
        services.shutdown()


def test_explicit_mock_mode_falls_back_to_rule_question_when_model_returns_empty(tmp_path, sample_doc):
    services = _services(tmp_path, model_provider="mock")
    services.container.model_for = lambda *args, **kwargs: _EmptyQuestionModel()
    try:
        with _client(services) as client:
            response = client.post("/api/interviews", json={
                "role": "后端开发", "document": sample_doc,
            }, headers=_csrf(client))
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["question"].strip(), "显式 mock 模式应退回确定性演示问题"
        assert body["turns"] and body["turns"][-1]["question"] == body["question"]
    finally:
        services.shutdown()


def test_byok_failure_never_silently_falls_back_to_rule_question(tmp_path):
    services = _services(tmp_path, model_provider="mock")
    services.container.model_for = lambda *args, **kwargs: _RaisingModel()
    try:
        with pytest.raises(errors.DomainError) as exc:
            asyncio.run(services.interviews._model_call(
                "interview_question", {"topic": "项目深挖"}, byok_key="sk-test-placeholder", max_tokens=200,
            ))
        assert exc.value.code == "upstream_unavailable"
        assert exc.value.status == 503
    finally:
        services.shutdown()


def test_prompt_versions_are_v3_and_carry_personalization_fields():
    from jianmian.prompts.registry import render_prompt

    system, user, version = render_prompt("interview_question", {
        "target_job": "后端开发", "company": "示例科技", "role": "后端开发",
        "jd": "熟悉 Python 与 MySQL", "highlights": "负责过选课系统",
        "topic": "项目深挖", "resume_spans": "负责选课接口开发",
        "memory": "候选人提到排课冲突校验", "transcript": "问：讲讲选课系统\n答：我负责后端接口",
    })
    assert version == "interview_question/v3"
    assert "根据候选人回答灵活选择追问角度" in system
    assert "不给作答提示" in system
    for value in ("示例科技", "后端开发", "熟悉 Python 与 MySQL", "负责过选课系统", "项目深挖",
                  "负责选课接口开发", "候选人提到排课冲突校验", "我负责后端接口"):
        assert value in user, value
    assert "{" not in user.replace('{"question":"', "").replace("}", "")

    system, user, version = render_prompt("interview_followup", {
        "question": "你负责哪部分？", "answer": "我负责排课冲突校验",
        "company": "示例科技", "role": "后端开发",
        "memory": "候选人提到 3000 人同时选课", "transcript": "问：你负责哪部分？\n答：我负责排课冲突校验",
    })
    assert version == "interview_followup/v3"
    assert "结合上一题、回答和此前已确认的上下文" in system
    for value in ("你负责哪部分？", "我负责排课冲突校验", "3000 人同时选课", "示例科技"):
        assert value in user, value


def test_interview_model_receives_resume_spans_memory_and_transcript(client, csrf, sample_doc, services):
    capture = _CapturingModel()
    original = services.container.model_for
    services.container.model_for = lambda *args, **kwargs: capture
    try:
        started = client.post("/api/interviews", json={
            "document": sample_doc, "company": "示例科技", "role": "后端开发",
            "jd": "熟悉 Python 与 MySQL，负责接口开发", "highlights": ["负责过选课系统", "做过压力测试"],
            "targetJob": "后端开发",
        }, headers=csrf)
        assert started.status_code == 200, started.text
        session = started.json()
        first = capture.requests[0]
        assert first.task == "interview_question"
        inputs = first.inputs
        assert inputs["company"] == "示例科技" and inputs["role"] == "后端开发"
        assert "熟悉 Python 与 MySQL" in inputs["jd"]
        assert "负责过选课系统" in inputs["highlights"]
        assert inputs["resume_spans"].strip(), "首问必须带简历原文片段"
        assert any(token in inputs["resume_spans"] for token in ("选课系统", "Flask", "图书管理系统"))
        assert inputs["topic"]
        assert "memory" in inputs and "transcript" in inputs

        turn_id = session["turns"][-1]["turnId"]
        answer = "我在选课系统里负责后端接口开发，用 Flask 写了排课冲突校验，把冲突检测从手工改成自动。"
        replied = client.post(f"/api/interviews/{session['interviewId']}/turns", json={
            "turnId": turn_id, "answer": answer,
        }, headers=csrf)
        assert replied.status_code == 200, replied.text

        follow = capture.requests[-1]
        assert follow.task in {"interview_followup", "interview_question"}
        assert "答：" in follow.inputs["transcript"]
        assert "排课冲突校验" in follow.inputs["transcript"]
        assert follow.inputs["memory"].strip(), "第二轮必须带上从回答里记住的要点"
        if follow.task == "interview_followup":
            assert follow.inputs["question"] and answer[:10] in follow.inputs["answer"]
            assert follow.inputs["company"] == "示例科技"
    finally:
        services.container.model_for = original


def test_interview_accepts_current_resume_or_pasted_text(client, csrf, sample_doc):
    by_doc = client.post("/api/interviews", json={
        "role": "后端开发", "document": sample_doc,
    }, headers=csrf)
    assert by_doc.status_code == 200, by_doc.text
    pasted = client.post("/api/interviews", json={
        "role": "后端开发",
        "resumeText": "教育背景\n2023.09-2027.06 江城大学 计算机科学与技术 本科\n项目经历\n负责选课系统接口开发。",
    }, headers=csrf)
    assert pasted.status_code == 200, pasted.text
    assert pasted.json()["interviewId"] != by_doc.json()["interviewId"]


def test_interview_frontend_requires_explicit_resume_choice_and_uses_current_resume():
    js = (WEB / "js" / "interview.js").read_text(encoding="utf-8")
    app_js = (WEB / "js" / "app.js").read_text(encoding="utf-8")
    html = (WEB / "index.html").read_text(encoding="utf-8")

    # 默认不替用户选简历；未选择时阻止开始并提示三条路径
    assert 'this.source = "";' in js
    assert "先选这一场用哪份简历" in js
    assert 'this.els.useLocalBtn.focus()' in js
    # 选择「用当前简历」后，真实 payload 带上浏览器里的当前简历
    assert "payload.document = this.store.doc" in js
    assert "payload.resumeText = text" in js
    # 导入合并后简历变化会刷新面试准备区，但需用户点「用当前简历」确认
    assert "this.store.subscribe(() => this.refreshResumeCard())" in js
    assert "已选用当前简历" in js
    # 面试准备区可打开导入弹窗
    assert 'id="ivImportResumeBtn"' in html
    assert '$("#ivImportResumeBtn")?.addEventListener("click", () => openModal("#importModal"))' in app_js
    # 沉浸式通话区：隐藏历史与多余内容，核心只留一个回答输入框，Esc 可离开
    assert "iv-fullscreen" in js and "iv-fullscreen" in (WEB / "css" / "app.css").read_text(encoding="utf-8")
    assert 'event.key === "Escape"' in js
    call_html = html[html.index('id="ivCall"'):html.index('id="ivReport"')]
    assert call_html.count("<textarea") == 1 and 'id="ivAnswer"' in call_html
    assert 'this.els.answer.focus()' in js
