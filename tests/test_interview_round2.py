"""模拟面试第二轮完善：简历素材、明确岗位、多轮记忆、不给作答提示。

覆盖点与需求一一对应：
1. 面试必须有一份简历（本地文档或粘贴文本）；
2. 公司 / 岗位 / JD / 我的特点进入会话，问题与复盘都用到；
3. 提问环节**不给**作答提示（界面与提示词两头都守）；
4. 多轮交互 + 跨轮记忆（InterviewNote 回引，且不写进简历）；
5. 摄像头麦克风在浏览器侧可用（权限策略不再整体禁用）。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from jianmian.application.interviews import InterviewService
from jianmian.domain import errors
from jianmian.domain.interview import (
    MAX_FOLLOW_UPS_PER_TOPIC,
    InterviewBrief,
    InterviewSession,
    InterviewTurn,
    build_report,
    extract_notes,
    keyword_units,
    needs_follow_up,
)
from jianmian.domain.resume import document_from_text, new_document, validate_document
from jianmian.prompts.registry import render_prompt

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "apps" / "web"


# ---------------------------------------------------------------- 目标设定
def test_brief_label_and_units_cover_role_and_jd():
    brief = InterviewBrief(
        company="字节跳动",
        role="后端开发（Python）",
        jd="熟悉 Python、MySQL，有 Kubernetes 经验优先",
        highlights=["重构过 3 万行遗留代码"],
    )
    assert brief.label == "字节跳动 · 后端开发（Python）"
    units = brief.units()
    # 中文按二元组切，英文词原样保留
    assert "后端" in units and "python" in units and "kubernetes" in units
    # 停用词不进入匹配单元
    assert "熟悉" not in units and "优先" not in units


def test_blank_brief_leaves_label_empty():
    assert InterviewBrief().label == ""
    assert InterviewBrief(role="数据分析").label == "数据分析"


def test_keyword_units_ignores_short_and_stopwords():
    units = keyword_units("负责 了解 良好 a 与")
    assert all(len(u) >= 2 for u in units)
    assert "负责" not in units


# ---------------------------------------------------------------- 简历素材
def test_document_from_text_keeps_original_lines():
    text = "张三 13800138000\n选课系统：用 Flask 实现选课，服务 300 人\n图书管理：负责借阅接口"
    doc = document_from_text(text, target_job="Python 后端")
    blocks = doc.text_blocks()
    assert blocks, "粘贴的文本必须成为可引用的素材"
    joined = "\n".join(b[3] for b in blocks)
    assert "服务 300 人" in joined and "借阅接口" in joined
    assert doc.revision >= 1
    assert doc.targetJob == "Python 后端"


def test_document_from_text_rejects_too_short_or_too_long():
    with pytest.raises(errors.DomainError):
        document_from_text("太短")
    with pytest.raises(errors.DomainError):
        document_from_text("经历" * 700)


def test_empty_document_has_no_blocks():
    assert not new_document().text_blocks()


# ---------------------------------------------------------------- 追问策略
def _turn(answer: str) -> InterviewTurn:
    return InterviewTurn(
        turnId="turn-abcd",
        questionId="q-1",
        topicId="t-project",
        question="讲讲你的项目",
        answer=answer,
    )


def test_short_answer_needs_follow_up_concrete_answer_does_not():
    assert needs_follow_up(_turn("做了个系统。"))
    concrete = "我用 Flask 重构了选课系统，把接口响应从 800ms 降到 120ms，因为加了索引并缓存了课程列表，最后上线跑了一学期。"
    assert needs_follow_up(_turn(concrete)) is False


def test_concrete_numbers_and_outcome_skip_follow_up_even_if_short():
    short_but_concrete = "我加了行锁，最后 300 人并发也没出现超选，上线挺稳。"
    assert 25 <= len(short_but_concrete) < 60
    assert needs_follow_up(_turn(short_but_concrete)) is False
    numbers_without_outcome = "我改了三个接口，响应 120ms。"
    assert needs_follow_up(_turn(numbers_without_outcome)) is True


def test_concrete_numbers_and_outcome_skip_follow_up_even_if_short():
    short_but_concrete = "我加了行锁，最后 300 人并发也没出现超选，上线挺稳。"
    assert 25 <= len(short_but_concrete) < 60
    assert needs_follow_up(_turn(short_but_concrete)) is False
    numbers_without_outcome = "我改了三个接口，响应 120ms。"
    assert needs_follow_up(_turn(numbers_without_outcome)) is True


def test_follow_up_capped_then_advances_topic():
    session = InterviewSession(resumeId="r-1", resumeRevision=0, targetJob="后端").start(["t-project"])
    session = session.ask("再具体点？")
    for _ in range(MAX_FOLLOW_UPS_PER_TOPIC + 1):
        session = session.answer(session.turns[-1].turnId, "短")
        session = session.next_question_or_advance(follow_up=True)
        if session.state == "questioning":
            session = session.ask("再具体点？")
    assert session.followUps == 0
    assert session.currentTopicIndex == 1


def test_concrete_answer_skips_remaining_follow_ups():
    session = InterviewSession(resumeId="r-1", resumeRevision=0, targetJob="后端").start(["t-project", "t-debug"])
    session = session.ask("讲讲项目")
    session = session.answer(
        session.turns[-1].turnId,
        "我先把课程列表抽成缓存，再给选课表加了联合索引，接口响应从 800ms 降到 120ms，"
        "结果压测时 QPS 提了 3 倍，最后上线跑完一个学期。",
    )
    session = session.next_question_or_advance(follow_up=needs_follow_up(session.turns[-1]))
    assert session.currentTopicIndex == 1 and session.followUps == 0


# ---------------------------------------------------------------- 记忆要点
def test_extract_notes_prefers_sentences_with_numbers():
    turn = _turn(
        "我先看了慢查询日志。后来给选课表加了联合索引，响应从 900ms 降到 110ms，300 人并发没再超时。"
        "这件事我印象很深。"
    )
    notes = extract_notes(turn)
    assert notes, "带数字与动作的句子必须被记住"
    assert any(ch.isdigit() for ch in notes[0].text)
    assert notes[0].kind == "证据"
    # 确定性：同样的回答重复抽取结果一致（noteId 也稳定）
    again = extract_notes(turn)
    assert [n.model_dump() for n in notes] == [n.model_dump() for n in again]


def test_extract_notes_skips_empty_and_short_answers():
    assert extract_notes(_turn("")) == []
    assert extract_notes(_turn("还行")) == []


def test_session_remembers_without_duplicates():
    session = InterviewSession(resumeId="r-1", resumeRevision=0).start(["t-project"])
    turn = _turn("我给选课表加了索引，响应从 900ms 降到 110ms。")
    session = session.ask(turn.question)
    session = session.answer(session.turns[-1].turnId, turn.answer)
    notes = extract_notes(session.turns[-1])
    session = session.remember(notes)
    session = session.remember(notes)  # 重放不重复记
    assert len(session.notes) == len(notes)
    assert session.memory_digest()
    assert "索引" in session.memory_digest()


def test_memory_digest_prefers_other_topics():
    session = InterviewSession(resumeId="r-1", resumeRevision=0).start(["t-project", "t-debug"])
    turn = _turn("我给选课表加了索引，响应从 900ms 降到 110ms。")
    session = session.ask(turn.question)
    session = session.answer(session.turns[-1].turnId, turn.answer)
    session = session.remember(extract_notes(session.turns[-1]))
    digest = session.memory_digest(exclude_topic="t-debug")
    assert "索引" in digest


# ---------------------------------------------------------------- 兜底提问
def test_fallback_follow_up_quotes_what_candidate_said():
    service = InterviewService(container=None)  # 只测纯函数式的兜底文案
    session = InterviewSession(resumeId="r-1", resumeRevision=0).start(["t-project"])
    assert "再具体" in service._fallback_follow_up(session)
    turn = _turn("我给选课表加了索引，响应从 900ms 降到 110ms。")
    session = session.ask(turn.question)
    session = session.answer(session.turns[-1].turnId, turn.answer)
    session = session.remember(extract_notes(session.turns[-1]))
    question = service._fallback_follow_up(session)
    assert "索引" in question, "兜底追问必须回引候选人自己说过的话（这就是记忆）"


def test_fallback_topic_question_fills_company_and_role():
    service = InterviewService(container=None)
    session = InterviewSession(
        resumeId="r-1",
        resumeRevision=0,
        brief=InterviewBrief(company="字节跳动", role="后端开发"),
    ).start(["t-intro", "t-career"])
    intro = service._fallback_topic_question(session, {"name": "自我介绍", "seed": "为什么适合{job}。"})
    assert "字节跳动" in intro and "后端开发" in intro
    career = service._fallback_topic_question(session, {"name": "岗位理解", "seed": "你理解{role}的核心职责是什么？"})
    assert "后端开发" in career


# ---------------------------------------------------------------- 提示词
def test_prompt_renders_placeholders_and_keeps_json_examples():
    _, user, version = render_prompt(
        "interview_question",
        {
            "company": "字节跳动",
            "role": "后端开发",
            "jd": "熟悉 Python",
            "highlights": "重构遗留代码",
            "topic": "项目深挖",
            "resume_spans": "选课系统",
            "memory": "- 加了索引",
            "transcript": "",
        },
    )
    assert version.endswith("/v3")
    assert "字节跳动" in user and "熟悉 Python" in user
    assert "{company}" not in user
    # JSON 示例的花括号不能被当成占位符吃掉
    assert '{"question":""}' in user


def test_interview_prompts_forbid_answer_hints():
    for task in ("interview_question", "interview_followup"):
        system, _, _ = render_prompt(task, {})
        assert "不给作答提示" in system or "不给提示" in system
        assert "示范答案" in system


def test_rewrite_prompt_follows_the_user_request_with_flexible_wording():
    from jianmian.prompts.registry import render_prompt

    system, user, version = render_prompt("rewrite_field", {
        "instruction":"写得更像我本人，重点讲清楚我负责的接口设计",
        "target_job":"Python 后端", "module_label":"项目经历", "field_label":"项目详情",
        "text":"负责接口开发并编写测试",
    })
    assert version.endswith("/v2")
    assert "写得更像我本人" in user and "接口设计" in user
    assert "不套用固定句式" in system


# ---------------------------------------------------------------- 复盘
def test_report_uses_jd_units_and_notes():
    session = InterviewSession(
        resumeId="r-1",
        resumeRevision=0,
        targetJob="字节跳动 · 后端开发",
        brief=InterviewBrief(company="字节跳动", role="后端开发", jd="熟悉 Python 与 Kubernetes"),
    ).start(["t-project"])
    session = session.ask("讲讲你的项目")
    session = session.answer(session.turns[-1].turnId, "我用 Python 写了选课接口，服务 300 人，响应 120ms。")
    session = session.remember(extract_notes(session.turns[-1]))
    report = build_report(session)
    relevance = next(s for s in report.scores if s.dimension == "relevance")
    assert "命中" in relevance.basis
    assert any("kubernetes" in gap.lower() for gap in report.gaps), "JD 里提过但没展开的点要说出来"
    assert report.memoryCandidates and report.memoryCandidates[0]["text"]


def test_report_flags_missing_jd_units_without_claiming_inability():
    session = InterviewSession(
        resumeId="r-1",
        resumeRevision=0,
        brief=InterviewBrief(role="算法", jd="熟悉 PyTorch 与分布式训练"),
    ).start(["t-intro"])
    session = session.ask("介绍一下你自己")
    session = session.answer(session.turns[-1].turnId, "我是学生，做过课程项目，喜欢写代码。")
    report = build_report(session)
    joined = " ".join(report.gaps)
    assert "岗位描述里提到但本次没有展开" in joined
    assert "不会" not in joined


# ---------------------------------------------------------------- 接口
def test_api_interview_requires_resume(client, csrf):
    response = client.post("/api/interviews", json={"targetJob": "后端"}, headers=csrf)
    # 领域校验统一走 contract_violation（422），文案要让人知道缺的是简历
    assert response.status_code in {400, 422}
    assert "简历" in response.json()["error"]["message"]


def test_api_interview_accepts_pasted_resume(client, csrf):
    response = client.post(
        "/api/interviews",
        json={
            "resumeText": "张三\n用 Flask 写过选课系统，服务 300 名学生",
            "company": "字节跳动",
            "role": "后端开发",
            "jd": "熟悉 Python 与 MySQL",
            "highlights": ["独立完成过选课系统"],
        },
        headers=csrf,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["company"] == "字节跳动"
    assert body["role"] == "后端开发"
    assert body["brief"]["jd"].startswith("熟悉 Python")
    assert body["question"]
    # 第一问不能是"教你怎么答"的提示
    assert "建议" not in body["question"] and "可以这样答" not in body["question"]


def test_api_interview_full_multi_turn_with_memory(client, csrf, sample_doc):
    started = client.post(
        "/api/interviews",
        json={
            "document": sample_doc,
            "company": "字节跳动",
            "role": "后端开发",
            "jd": "熟悉 Python 与 MySQL",
            "highlights": ["做过选课系统"],
        },
        headers=csrf,
    ).json()
    interview_id = started["interviewId"]
    session = started
    answers = [
        "我用 Flask 写了选课接口，服务 300 名学生，响应 120ms。",
        "因为要防止超选，我用了数据库行锁，最后没出现超额选课。",
        "我把重复查询抽成缓存，接口从 800ms 降到 120ms。",
        "排查最久的一次是连接池泄漏，最后定位到没关游标。",
        "我和队友对接口规范有分歧，最后按文档先定契约再各自实现。",
        "我最近在学 MySQL 索引原理，用自己的项目做了压测验证。",
        "我理解这个岗位要保证接口稳定和数据库查询效率。",
        "先看监控和错误日志，再看最近一次发布改了什么。",
        "我还会补一个回归用例，避免同样的问题再犯。",
        "我没有别的要补充的了。",
    ]
    for _ in range(40):
        if session.get("state") == "finished":
            break
        turn = session["turns"][-1]
        reply = client.post(
            f"/api/interviews/{interview_id}/turns",
            json={"turnId": turn["turnId"], "answer": answers[len(session["turns"]) % len(answers)]},
            headers=csrf,
        )
        assert reply.status_code == 200, reply.text
        body = reply.json()
        session = body["session"]
        if body["finished"]:
            break
    assert session["state"] == "finished"
    assert session["notes"], "多轮下来必须留下记忆要点"
    assert session["notes"][0]["text"]
    report = session["report"]
    assert report and report["scores"]
    relevance = next(s for s in report["scores"] if s["dimension"] == "relevance")
    assert "命中" in relevance["basis"]


# ---------------------------------------------------------------- 界面与安全头
def test_answer_placeholder_gives_no_hint():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    match = re.search(r'id="ivAnswer"[^>]*placeholder="([^"]*)"', html, re.S)
    assert match, "答案输入框必须有说明文字"
    placeholder = match.group(1)
    for banned in ("STAR", "情境", "建议", "可以这样说", "先讲", "然后讲"):
        assert banned not in placeholder


def test_interview_page_documents_no_hint_and_mic_release():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert "不会提示你怎么回答" in html
    assert 'id="ivVideo"' in html and 'id="ivLevel"' in html
    assert 'id="ivCompany"' in html and 'id="ivResumeText"' in html


def test_permissions_policy_allows_camera_and_mic():
    from jianmian.api.middleware import build_csp

    csp = build_csp()
    assert "media-src" in csp and "blob:" in csp


def test_security_headers_allow_self_camera(client):
    client.get("/api/config")  # 建立会话
    response = client.get("/")
    policy = response.headers["permissions-policy"]
    assert "microphone=(self)" in policy
    assert "camera=(self)" in policy
    assert "geolocation=()" in policy


def test_document_stub_uses_original_revision():
    document = validate_document({"id": "r-9", "revision": 4, "modules": []})
    service = InterviewService(container=None)
    session = InterviewSession(resumeId=document.id, resumeRevision=document.revision)
    stub = service._document(session)
    assert stub.id == "r-9" and stub.revision == 4


# ---------------------------------------------------------------- 素材引用
def _two_projects():
    return validate_document(
        {
            "id": "r-two",
            "revision": 0,
            "modules": [
                {"id": "m-basic", "type": "basic", "order": 0, "data": {"job": "Python 后端开发实习"}},
                {
                    "id": "m-p1",
                    "type": "project",
                    "order": 1,
                    "data": {"proj_name": "选课系统", "role": "后端", "desc": "负责选课接口与规则校验，支持 300 名学生同时选课"},
                },
                {
                    "id": "m-p2",
                    "type": "project",
                    "order": 2,
                    "data": {"proj_name": "图书管理系统", "role": "全栈", "desc": "负责前端页面与借阅接口，实现借还书与逾期提醒"},
                },
            ],
        }
    )


def test_project_topic_quotes_the_first_project_not_a_header_field():
    service = InterviewService(container=None)
    refs = service._resume_refs(_two_projects(), "t-project")
    assert refs, "必须挑得到项目原文"
    assert "选课接口" in refs[0]["text"], "第一个项目才是默认要讲的那一个"
    # 头部字段（求职意向）不能被当作项目锚点
    assert all("后端开发实习" not in ref["text"] for ref in refs)


def test_rubric_names_are_exposed_for_the_ui(client, csrf):
    body = client.post(
        "/api/interviews",
        json={"resumeText": "张三，用 Python 做过选课系统", "role": "后端开发"},
        headers=csrf,
    ).json()
    names = {item["key"]: item["name"] for item in body["rubric"]}
    # rubric-v2：维度名与评分标准一起下发，界面要能解释「这一分按什么给」
    assert names["clarity"] == "表达结构与清晰度"
    assert names["relevance"] == "与目标 JD 的相关性"
    assert all(item["criterion"] for item in body["rubric"])


# ---------------------------------------------------------------- 素材引用
def _two_projects():
    return validate_document(
        {
            "id": "r-two",
            "revision": 0,
            "modules": [
                {"id": "m-basic", "type": "basic", "order": 0, "data": {"job": "Python 后端开发实习"}},
                {
                    "id": "m-p1",
                    "type": "project",
                    "order": 1,
                    "data": {"proj_name": "选课系统", "role": "后端", "desc": "负责选课接口与规则校验，支持 300 名学生同时选课"},
                },
                {
                    "id": "m-p2",
                    "type": "project",
                    "order": 2,
                    "data": {"proj_name": "图书管理系统", "role": "全栈", "desc": "负责前端页面与借阅接口，实现借还书与逾期提醒"},
                },
            ],
        }
    )


def test_project_topic_quotes_the_first_project_not_a_header_field():
    service = InterviewService(container=None)
    refs = service._resume_refs(_two_projects(), "t-project")
    assert refs, "必须挑得到项目原文"
    assert "选课接口" in refs[0]["text"], "第一个项目才是默认要讲的那一个"
    # 头部字段（求职意向）不能被当作项目锚点
    assert all("后端开发实习" not in ref["text"] for ref in refs)


def test_rubric_names_are_exposed_for_the_ui(client, csrf):
    body = client.post(
        "/api/interviews",
        json={"resumeText": "张三，用 Python 做过选课系统", "role": "后端开发"},
        headers=csrf,
    ).json()
    names = {item["key"]: item["name"] for item in body["rubric"]}
    # rubric-v2：维度名与评分标准一起下发，界面要能解释「这一分按什么给」
    assert names["clarity"] == "表达结构与清晰度"
    assert names["relevance"] == "与目标 JD 的相关性"
    assert all(item["criterion"] for item in body["rubric"])


def test_offline_follow_up_quotes_a_whole_clause_not_a_fragment():
    from jianmian.adapters.model_mock import follow_up

    question = follow_up("", "因为要防止超选，我用了数据库行锁，最后没出现超额选课，压测 QPS 到 80。")["question"]
    assert "「因为要防止超」" not in question, "不能把半截话当关键词引用"
    assert "数据库行锁" in question or "QPS 到 80" in question
    assert "指标" not in question, "追问里不能暗示该用什么指标回答"


def test_offline_follow_up_quotes_a_whole_clause_not_a_fragment():
    from jianmian.adapters.model_mock import follow_up

    question = follow_up("", "因为要防止超选，我用了数据库行锁，最后没出现超额选课，压测 QPS 到 80。")["question"]
    assert "「因为要防止超」" not in question, "不能把半截话当关键词引用"
    assert "数据库行锁" in question or "QPS 到 80" in question
    assert "指标" not in question, "追问里不能暗示该用什么指标回答"
