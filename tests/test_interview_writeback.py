"""面试复盘 → 简历修改提案，以及可解释的量表。

这里盯的是安全边界，不是文案：
1. 候选必须带来源，且只能来自本场回答；
2. 只生成提案，用户确认前不写简历；
3. 采纳仍受版本冲突与事实守卫约束；
4. 量表每项都有标准与可回查的原句，没有证据就不硬打分。
"""

from __future__ import annotations

import copy
from pathlib import Path

import pytest

from jianmian.domain.interview import (
    InterviewReport,
    InterviewSession,
    ScoreEvidence,
    ScoreItem,
    _verify_quotes,
)

WEB = Path(__file__).resolve().parents[1] / "apps" / "web"

ANSWERS = [
    "我在选课系统里负责选课接口和规则校验，用 Flask 实现，服务 300 名学生。",
    "因为要防止超选，我用了数据库行锁，最后 300 人并发没出现超额选课。",
    "排查最久的一次是连接池泄漏，最后定位到没关游标。",
    "我负责把重复查询抽成缓存，接口从 800ms 降到 120ms。",
    "我先看监控和错误日志，再看最近一次发布改了什么。",
]


def _finish_interview(
    client,
    csrf,
    document: dict,
    *,
    role: str = "后端开发",
    company: str = "字节跳动",
    jd: str = "熟悉 Python 与 MySQL",
    topics: list[str] | None = None,
    answers: list[str] | None = None,
) -> dict:
    started = client.post(
        "/api/interviews",
        json={
            "document": document,
            "company": company,
            "role": role,
            "jd": jd,
            "topics": topics or ["t-project", "t-debug"],
            "highlights": ["做过选课系统"],
        },
        headers=csrf,
    )
    assert started.status_code == 200, started.text
    session = started.json()
    pool = answers or ANSWERS
    for index in range(20):
        if session["state"] == "finished":
            break
        turn = session["turns"][-1]
        reply = client.post(
            f"/api/interviews/{session['interviewId']}/turns",
            json={"turnId": turn["turnId"], "answer": pool[index % len(pool)]},
            headers=csrf,
        )
        assert reply.status_code == 200, reply.text
        session = reply.json()["session"]
    assert session["state"] == "finished"
    return session


def _candidates(client, csrf, session: dict, document: dict) -> list[dict]:
    response = client.post(
        f"/api/interviews/{session['interviewId']}/candidates",
        json={"document": document},
        headers=csrf,
    )
    assert response.status_code == 200, response.text
    return response.json()["candidates"]


def _create_proposal(client, csrf, session: dict, document: dict, text: str, *, candidate: dict | None = None):
    candidate = candidate or next(item for item in _candidates(client, csrf, session, document) if item["moduleId"])
    return client.post(
        f"/api/interviews/{session['interviewId']}/proposals",
        json={
            "document": document,
            "items": [
                {
                    "candidateId": candidate["candidateId"],
                    "moduleId": candidate["moduleId"],
                    "field": candidate["field"],
                    "text": text,
                }
            ],
        },
        headers=csrf,
    )


# ---------------------------------------------------------------- 量表
def test_report_every_score_has_criterion_and_quoted_evidence(client, csrf, sample_doc):
    session = _finish_interview(client, csrf, sample_doc)
    report = session["report"]
    assert report["rubricVersion"] == "rubric-v2"
    assert report["dimensions"], "应下发本次适用的维度与标准"
    answers = [turn["answer"] for turn in session["turns"] if turn["answer"]]
    for item in report["scores"]:
        assert item["name"] and item["criterion"], "每个维度都要能解释按什么给分"
        assert item["basis"]
        for evidence in item["evidence"]:
            assert evidence["quote"] in "\n".join(answers), "引用必须来自本次回答"
        if item["score"] is None:
            assert item["insufficient"] is True
            assert item["confidence"] == "low"
        assert 0 <= (item["score"] or 0) <= 5
    assert "练习反馈" in report["disclaimer"]
    assert "录用" in report["disclaimer"]


def test_non_technical_role_never_shows_technical_dimension(client, csrf, sample_doc):
    session = _finish_interview(
        client,
        csrf,
        sample_doc,
        role="产品经理",
        jd="负责需求分析与数据分析，推动跨团队协作",
    )
    dims = {item["dimension"] for item in session["report"]["scores"]}
    assert "technical" not in dims, "非技术岗位不能被技术词汇指标误伤"
    assert {"clarity", "action", "evidence", "relevance"} <= dims


def test_technical_dimension_is_insufficient_without_technical_evidence(client, csrf, sample_doc):
    plain = [
        "我在社团里负责活动报名表，服务 300 名同学。",
        "我把流程写成文档，最后大家都能照着做。",
        "我先收集意见，再和老师确认时间。",
    ]
    session = _finish_interview(client, csrf, sample_doc, answers=plain)
    technical = next(item for item in session["report"]["scores"] if item["dimension"] == "technical")
    assert technical["score"] is None and technical["insufficient"] is True
    assert "不代表" in technical["note"]


def test_verify_quotes_drops_anything_not_in_answers():
    session = InterviewSession(resumeId="r-1", resumeRevision=0).start(["t-project"])
    session = session.ask("讲讲你的项目")
    session = session.answer(session.turns[-1].turnId, "我用 Flask 写了选课接口，服务 300 名学生。")
    report = InterviewReport(
        sessionId=session.id,
        scores=[
            ScoreItem(
                dimension="evidence",
                score=4,
                evidence=[
                    ScoreEvidence(turnId="turn-1", turnIndex=1, quote="我用 Flask 写了选课接口"),
                    ScoreEvidence(turnId="turn-1", turnIndex=1, quote="这段是模型编的引文"),
                ],
            )
        ],
    )
    cleaned = _verify_quotes(report, [t for t in session.turns if t.answer])
    quotes = [item.quote for item in cleaned.scores[0].evidence]
    assert quotes == ["我用 Flask 写了选课接口"]


# ---------------------------------------------------------------- 候选
def test_candidates_carry_source_and_do_not_touch_the_resume(client, csrf, sample_doc):
    session = _finish_interview(client, csrf, sample_doc)
    before = copy.deepcopy(sample_doc)
    candidates = _candidates(client, csrf, session, sample_doc)
    assert candidates, "回答里点名了「选课系统」，应至少给出一条候选"
    targeted = next(item for item in candidates if item["moduleId"])
    assert targeted["moduleId"] == "m-proj-1"
    assert targeted["field"] == "desc"
    assert targeted["turnId"] and targeted["turnIndex"] >= 1
    assert targeted["quote"] in "\n".join(turn["answer"] for turn in session["turns"])
    assert targeted["suggestedText"].startswith("使用 Flask 实现选课功能")
    assert sample_doc == before, "读取候选不能改动浏览器简历"


def test_candidates_require_finished_interview(client, csrf, sample_doc):
    started = client.post(
        "/api/interviews",
        json={"document": sample_doc, "role": "后端开发"},
        headers=csrf,
    ).json()
    response = client.post(
        f"/api/interviews/{started['interviewId']}/candidates",
        json={"document": sample_doc},
        headers=csrf,
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "report_not_ready"


# ---------------------------------------------------------------- 提案
def test_proposal_is_not_applied_until_the_user_accepts(client, csrf, sample_doc):
    session = _finish_interview(client, csrf, sample_doc)
    candidate = next(item for item in _candidates(client, csrf, session, sample_doc) if item["moduleId"])
    response = _create_proposal(client, csrf, session, sample_doc, candidate["suggestedText"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "awaiting_user"
    assert "document" not in body, "生成提案不是写入，不能回传改过的简历"

    run = client.get(f"/api/runs/{body['runId']}").json()
    assert run["status"] == "awaiting_user"
    assert run["proposal"]["operations"]

    # 用户拒绝 → 简历不变
    rejected = client.post(
        f"/api/runs/{body['runId']}/decisions",
        json={"kind": "proposal", "action": "reject"},
        headers=csrf,
    )
    assert rejected.status_code == 200
    assert rejected.json()["applied"] is False
    assert rejected.json()["document"] is None

    # 重新生成再采纳 → 只在确认后写入
    again = _create_proposal(client, csrf, session, sample_doc, candidate["suggestedText"])
    accepted = client.post(
        f"/api/runs/{again.json()['runId']}/decisions",
        json={"kind": "proposal", "action": "accept", "document": sample_doc, "opIndexes": [0]},
        headers=csrf,
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["applied"] is True
    written = next(m for m in accepted.json()["document"]["modules"] if m["id"] == "m-proj-1")
    assert candidate["quote"] in written["data"]["desc"]
    assert written["data"]["desc"].startswith("使用 Flask 实现选课功能")


def test_proposal_still_obeys_fact_guard_for_new_numbers(client, csrf, sample_doc):
    session = _finish_interview(client, csrf, sample_doc)
    candidate = next(item for item in _candidates(client, csrf, session, sample_doc) if item["moduleId"])
    current = "使用 Flask 实现选课功能，服务 300 名学生"
    sneaky = f"{current}\n我把并发从 300 提到了 5000"
    response = _create_proposal(client, csrf, session, sample_doc, sneaky)
    assert response.status_code == 200

    applied = client.post(
        f"/api/runs/{response.json()['runId']}/decisions",
        json={"kind": "proposal", "action": "accept", "document": sample_doc, "opIndexes": [0]},
        headers=csrf,
    )
    assert applied.status_code == 422
    error = applied.json()["error"]
    assert error["code"] == "fact_guard_failed"
    assert any("5000" in item["detail"] for item in error["details"]["violations"])
    # 部分写入没有发生：响应里没有 document
    assert "document" not in applied.json()


def test_proposal_rejects_stale_resume_version(client, csrf, sample_doc):
    session = _finish_interview(client, csrf, sample_doc)
    candidate = next(item for item in _candidates(client, csrf, session, sample_doc) if item["moduleId"])
    response = _create_proposal(client, csrf, session, sample_doc, candidate["suggestedText"])
    assert response.status_code == 200

    modified = copy.deepcopy(sample_doc)
    modified["revision"] = 1
    modified["modules"][1]["data"]["desc"] = modified["modules"][1]["data"]["desc"] + "。"
    stale = client.post(
        f"/api/runs/{response.json()['runId']}/decisions",
        json={"kind": "proposal", "action": "accept", "document": modified, "opIndexes": [0]},
        headers=csrf,
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] in {"revision_conflict", "candidate_mismatch"}


def test_no_target_or_unknown_candidate_creates_no_proposal(client, csrf, sample_doc):
    session = _finish_interview(client, csrf, sample_doc)
    unknown = client.post(
        f"/api/interviews/{session['interviewId']}/proposals",
        json={
            "document": sample_doc,
            "items": [{"candidateId": "cand-not-real", "text": "我做过一个系统"}],
        },
        headers=csrf,
    )
    assert unknown.status_code == 409
    error = unknown.json()["error"]
    assert error["code"] == "no_proposal_items"
    assert error["details"]["skipped"], "要说清为什么没生成提案"

    candidate = next(item for item in _candidates(client, csrf, session, sample_doc) if item["needsTarget"])
    no_target = client.post(
        f"/api/interviews/{session['interviewId']}/proposals",
        json={"document": sample_doc, "items": [{"candidateId": candidate["candidateId"], "text": candidate["text"]}]},
        headers=csrf,
    )
    assert no_target.status_code == 409
    assert "还没选目标" in no_target.json()["error"]["details"]["skipped"][0]["reason"]


def test_locked_fields_are_not_writable_from_interview(client, csrf, sample_doc):
    session = _finish_interview(client, csrf, sample_doc)
    candidate = next(item for item in _candidates(client, csrf, session, sample_doc) if item["moduleId"])
    response = client.post(
        f"/api/interviews/{session['interviewId']}/proposals",
        json={
            "document": sample_doc,
            "items": [
                {
                    "candidateId": candidate["candidateId"],
                    "moduleId": "m-proj-1",
                    "field": "proj_name",
                    "text": "被我改掉的项目名",
                }
            ],
        },
        headers=csrf,
    )
    assert response.status_code == 409
    assert "硬事实" in response.json()["error"]["details"]["skipped"][0]["reason"]


# ---------------------------------------------------------------- 前端契约
def test_frontend_exposes_writeback_flow():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert 'id="ivWriteback"' in html
    js = (WEB / "js" / "interview.js").read_text(encoding="utf-8")
    assert "/candidates" in js and "/proposals" in js
    assert 'kind: "proposal"' in js
    assert "证据不足" in js and "标准：" in js


@pytest.mark.parametrize("name", ["clarity", "action", "evidence", "relevance"])
def test_rubric_v2_dimension_names_are_exposed(client, csrf, sample_doc, name):
    started = client.post(
        "/api/interviews",
        json={"document": sample_doc, "role": "后端开发"},
        headers=csrf,
    ).json()
    keys = {item["key"]: item for item in started["rubric"]}
    assert keys[name]["criterion"]
