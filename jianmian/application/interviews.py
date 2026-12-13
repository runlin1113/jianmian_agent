"""多轮面试用例（M12）。

边界：
- 面试表现**不会**自动升级成"熟练某技术"的能力事实（第 11.1 节）；
- 评分是规则基线 + 可引用的原句，模型只补建议文案，不改分数算法；
- 轮次用 turnId 对齐，重复提交返回 409 而不是重复推进；
- 面试官只提问，**不给作答提示、不给示范答案**（提示会让人背答案，练不出东西）；
- 跨轮的"记忆"来自候选人自己的原句（InterviewNote），只用于前后呼应，不写简历。
"""

from __future__ import annotations

import time
from typing import Any

from ..domain import errors
from ..domain.interview import (
    MAX_FOLLOW_UPS_PER_TOPIC,
    RUBRIC_DIMENSIONS,
    TOPIC_BANK,
    InterviewBrief,
    InterviewReport,
    InterviewSession,
    build_report,
    extract_notes,
    needs_follow_up,
)
from ..domain.resume import ResumeDocument
from ..ports.model import ModelRequest, estimate_tokens
from .container import AppContainer


class InterviewService:
    def __init__(self, container: AppContainer) -> None:
        self.container = container
        self._sessions: dict[str, tuple[str, InterviewSession, float]] = {}
        self._documents: dict[str, ResumeDocument] = {}
        self._ttl = 3600.0
        self._max = 300

    async def create(
        self,
        session_id: str,
        *,
        document: ResumeDocument,
        target_job: str = "",
        brief: InterviewBrief | None = None,
        topics: list[str] | None = None,
        byok_key: str | None = None,
        provider: str | None = None,
        model: str | None = None,
    ) -> tuple[InterviewSession, str]:
        goal = brief or InterviewBrief()
        label = goal.label or (target_job or "").strip()
        session = InterviewSession(
            resumeId=document.id,
            resumeRevision=document.revision,
            targetJob=label[:80],
            brief=goal,
        ).start(topics)
        session, question = await self._ask_next(
            session, document, byok_key=byok_key, provider=provider, model=model
        )
        self._documents[session.id] = document
        self._save(session_id, session)
        return session, question

    async def answer(
        self,
        session_id: str,
        interview_id: str,
        *,
        turn_id: str,
        text: str,
        byok_key: str | None = None,
        provider: str | None = None,
        model: str | None = None,
    ) -> dict[str, Any]:
        session = self._require(session_id, interview_id)
        session = session.answer(turn_id, text)  # turnId 不匹配 → 409
        # 回答里说过的具体内容进入会话记忆，后面几轮可以回引
        session = session.remember(extract_notes(session.turns[-1]))
        if session.state == "probing":
            session = session.next_question_or_advance(follow_up=needs_follow_up(session.turns[-1]))
        if session.state == "summarizing":
            report = build_report(session)
            session = session.finish(report)
            self._save(session_id, session)
            return {"finished": True, "session": self.public(session), "report": report.model_dump(mode="json")}

        document = self._document(session)
        session, question = await self._ask_next(
            session, document, byok_key=byok_key, provider=provider, model=model
        )
        self._save(session_id, session)
        return {"finished": False, "session": self.public(session), "question": question}

    def get(self, session_id: str, interview_id: str) -> InterviewSession:
        return self._require(session_id, interview_id)

    def report(self, session_id: str, interview_id: str) -> InterviewReport:
        session = self._require(session_id, interview_id)
        if session.report is None:
            raise errors.DomainError("report_not_ready", "还没有完成所有主题，无法生成复盘", status=409)
        return session.report

    # ------------------------------------------------------------------
    async def _ask_next(
        self,
        session: InterviewSession,
        document: ResumeDocument,
        *,
        byok_key: str | None,
        provider: str | None = None,
        model: str | None = None,
    ) -> tuple[InterviewSession, str]:
        topic = TOPIC_BANK[min(session.currentTopicIndex, len(TOPIC_BANK) - 1)]
        refs = self._resume_refs(document, topic["id"])
        spans = "\n".join(r["text"] for r in refs)[:1200]
        brief = session.brief
        memory = session.memory_digest(exclude_topic=topic["id"])
        transcript = self._transcript(session)

        question = ""
        previous = session.turns[-1] if session.turns else None
        if session.followUps and previous is not None and previous.answer:
            # 追问要基于上一轮回答，而不是换一个主题重开
            question = await self._model_call(
                "interview_followup",
                {
                    "question": previous.question,
                    "answer": previous.answer[:1500],
                    "company": brief.company,
                    "role": brief.role or session.targetJob,
                    "memory": memory,
                    "transcript": transcript,
                },
                byok_key=byok_key,
                provider=provider,
                model=model,
                max_tokens=300,
            )
            if not question:
                question = self._fallback_follow_up(session)
        else:
            question = await self._model_call(
                "interview_question",
                {
                    "target_job": session.targetJob or "这个岗位",
                    "company": brief.company or "（未指定公司）",
                    "role": brief.role or session.targetJob or "这个岗位",
                    "jd": brief.jd or "（未提供岗位描述）",
                    "highlights": "、".join(brief.highlights) or "（未填写）",
                    "topic": topic["name"],
                    "resume_spans": spans,
                    "memory": memory,
                    "transcript": transcript,
                },
                byok_key=byok_key,
                provider=provider,
                model=model,
                max_tokens=400,
            )
            if not question:
                question = self._fallback_topic_question(session, topic)
        return session.ask(question[:400], resume_refs=refs), question

    def _fallback_topic_question(self, session: InterviewSession, topic: dict[str, str]) -> str:
        """模型不可用时的确定性问题：把公司/岗位填进主题模板，不做任何作答提示。"""
        brief = session.brief
        label = brief.label or session.targetJob
        return (
            topic["seed"]
            .replace("{job}", label or "这个岗位")
            .replace("{role}", brief.role or "这个岗位")
            .replace("{company}", brief.company)
        )

    def _fallback_follow_up(self, session: InterviewSession) -> str:
        """模型不可用时的追问：优先回引候选人自己刚说过的那句话，这就是"记得"。"""
        if session.notes:
            note = session.notes[-1]
            return f"你提到「{note.text[:40]}」，就这一点再具体讲一层，你自己实际做了什么？"
        previous = session.turns[-1] if session.turns else None
        snippet = (previous.answer[:24] if previous and previous.answer else "").strip()
        if snippet:
            return f"你刚才说「{snippet}」，能再展开讲讲吗？"
        return "这一块能再具体一点吗？"

    def _transcript(self, session: InterviewSession) -> str:
        """只带最近三轮问答，控制上下文长度；更早的内容靠 notes 兜底。"""
        lines: list[str] = []
        for turn in session.turns[-3:]:
            if not turn.answer:
                continue
            lines.append(f"问：{turn.question[:120]}\n答：{turn.answer[:300]}")
        return "\n".join(lines)

    async def _model_call(
        self,
        task: str,
        inputs: dict,
        *,
        byok_key: str | None,
        max_tokens: int,
        provider: str | None = None,
        model: str | None = None,
    ) -> str:
        """走预算的结构化调用；任何失败都降级为规则问题，不向用户报错。"""
        try:
            adapter = self.container.model_for(byok_key, provider, model)
        except Exception:
            return ""
        subject = "interview"
        budget = self.container.budget_for(byok=bool(byok_key))
        estimated = estimate_tokens(str(inputs)) + max_tokens
        lease = budget.reserve(subject, estimated)
        if lease is None:
            return ""
        try:
            result = await adapter.generate(
                ModelRequest(task=task, inputs=inputs, maxTokens=max_tokens)
            )
        except Exception:
            budget.release(lease)
            return ""
        if not result.ok or not result.structured:
            budget.settle(lease, 0)
            return ""
        budget.settle(lease, result.usage.totalTokens or estimated)
        return str(result.structured.get("question") or "").strip()

    def _resume_refs(self, document: ResumeDocument, topic_id: str) -> list[dict]:
        """挑与该主题最相关的 1—2 句原文作追问锚点。

        只按关键词命中会挑到「求职意向：Python 后端开发」这种头部字段，
        所以再按模块类型加权：项目类主题优先项目/实习，别让自我介绍的材料去答技术取舍。
        """
        keywords = {
            "t-intro": ("我", "负责", "熟悉"),
            "t-project": ("项目", "开发", "实现"),
            "t-tradeoff": ("选型", "技术", "架构"),
            "t-debug": ("问题", "排查", "修复"),
            "t-collab": ("团队", "协作", "沟通"),
            "t-growth": ("学习", "自学", "课程"),
            "t-career": ("岗位", "职责", "实习"),
            "t-risk": ("指标", "上线", "风险"),
        }.get(topic_id, ())
        preferred = {
            "t-intro": ("summary", "project"),
            "t-project": ("project", "internship"),
            "t-tradeoff": ("project", "internship"),
            "t-debug": ("project", "internship"),
            "t-collab": ("project", "internship"),
            "t-growth": ("education", "honor", "summary"),
            "t-career": ("internship", "project"),
            "t-risk": ("project", "internship"),
        }.get(topic_id, ())
        #: 一句话以上的正文才适合当追问锚点；短标签（职位、项目名）本身没有信息量
        body_fields = {"desc", "eval", "course", "skills"}
        scored: list[tuple[int, int, dict]] = []
        preferred_seen = 0
        for index, (_, module_type, field, text) in enumerate(document.text_blocks()):
            body = text.strip()
            if not body:
                continue
            hits = sum(1 for key in keywords if key.lower() in body.lower())
            score = hits * 2
            if module_type in preferred:
                score += 2
                # 简历靠前的项目通常是"最想讲的那一个"，同等条件下优先问它
                if preferred_seen == 0 and field in body_fields and len(body) >= 16:
                    score += 2
                if field in body_fields:
                    preferred_seen += 1
            elif module_type == "basic":
                score -= 2
            if field in body_fields and len(body) >= 16:
                score += 2
            elif len(body) < 16:
                score -= 2
            # 带数字的表述通常更具体，追问起来更有东西可挖
            if any(ch.isdigit() for ch in body):
                score += 1
            if score <= 0:
                continue
            scored.append((score, index, {"moduleType": module_type, "text": body[:120]}))
        scored.sort(key=lambda item: (-item[0], item[1]))
        return [entry for _, _, entry in scored[:2]]

    def _document(self, session: InterviewSession) -> ResumeDocument:
        """优先用建会话时的原文；缓存过期则用空壳，绝不误用别的版本。"""
        document = self._documents.get(session.id)
        if document is not None:
            return document
        return ResumeDocument(id=session.resumeId, revision=session.resumeRevision, modules=[])

    def _save(self, session_id: str, session: InterviewSession) -> None:
        if len(self._sessions) >= self._max:
            oldest = min(self._sessions.items(), key=lambda kv: kv[1][2])
            self._sessions.pop(oldest[0], None)
            self._documents.pop(oldest[0], None)
        self._sessions[session.id] = (session_id, session, time.time() + self._ttl)

    def _require(self, session_id: str, interview_id: str) -> InterviewSession:
        entry = self._sessions.get(interview_id)
        if entry is None or entry[2] < time.time():
            self._sessions.pop(interview_id, None)
            self._documents.pop(interview_id, None)
            raise errors.not_found("面试会话")
        if entry[0] != session_id:
            raise errors.forbidden("该面试会话属于其他会话")
        return entry[1]

    def public(self, session: InterviewSession) -> dict[str, Any]:
        return {
            "interviewId": session.id,
            "state": session.state,
            "targetJob": session.targetJob,
            "brief": session.brief.model_dump(mode="json"),
            "company": session.brief.company,
            "role": session.brief.role,
            "progress": session.progress(),
            "turns": [
                {
                    "turnId": t.turnId,
                    "topicId": t.topicId,
                    "question": t.question,
                    "answer": t.answer,
                    "depth": t.depth,
                    "resumeRefs": t.resumeRefs,
                }
                for t in session.turns
            ],
            "notes": [n.model_dump(mode="json") for n in session.notes],
            "maxFollowUps": MAX_FOLLOW_UPS_PER_TOPIC,
            "topics": [{"id": t["id"], "name": t["name"]} for t in TOPIC_BANK],
            #: 评分维度的中文名，界面据此把 clarity 这类 key 翻成人话
            "rubric": [{"key": d["key"], "name": d["name"], "hint": d["hint"]} for d in RUBRIC_DIMENSIONS],
            "report": session.report.model_dump(mode="json") if session.report else None,
        }

    def purge(self) -> int:
        now = time.time()
        dead = [key for key, value in self._sessions.items() if value[2] < now]
        for key in dead:
            self._sessions.pop(key, None)
            self._documents.pop(key, None)
        return len(dead)
