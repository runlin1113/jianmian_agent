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

from pydantic import BaseModel, ConfigDict, Field

from ..domain import errors
from ..domain.interview import (
    MAX_FOLLOW_UPS_PER_TOPIC,
    RUBRIC_DIMENSIONS,
    TOPIC_BANK,
    WRITABLE_TEXT_FIELDS,
    InterviewBrief,
    InterviewReport,
    InterviewSession,
    build_report,
    build_resume_candidates,
    extract_notes,
    needs_follow_up,
)
from ..domain.modules import get_spec
from ..domain.proposals import ChangeProposal, ReplaceFieldOp, assert_plain_text
from ..domain.resume import ResumeDocument
from ..ports.model import ModelRequest
from ..ports.model_calls import generate_metered
from .container import AppContainer


class CandidatePick(BaseModel):
    """用户对一条候选的处理：选目标字段、可改文本。"""

    model_config = ConfigDict(extra="forbid")

    candidateId: str = Field(min_length=1, max_length=60)
    moduleId: str | None = Field(default=None, max_length=80)
    field: str | None = Field(default=None, max_length=40)
    text: str | None = Field(default=None, max_length=4000)


class InterviewService:
    def __init__(self, container: AppContainer, runs: Any | None = None) -> None:
        self.container = container
        #: 由 Services.build 注入；提案应用仍走 RunService 的既有决策入口
        self.runs = runs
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
            report = build_report(session, self._documents.get(session.id))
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
    # 复盘 → 简历候选 / 修改提案（只生成，不写入）
    # ------------------------------------------------------------------
    def candidates(
        self, session_id: str, interview_id: str, document: ResumeDocument
    ) -> list[dict]:
        """按**当前**简历重新计算候选：同一场面试，简历改了，映射也要跟着变。"""
        session = self._require(session_id, interview_id)
        if session.report is None:
            raise errors.DomainError("report_not_ready", "还没有完成所有主题，无法生成简历候选", status=409)
        return build_resume_candidates(session, document)

    def propose(
        self,
        session_id: str,
        interview_id: str,
        *,
        document: ResumeDocument,
        items: list[CandidatePick],
        request_id: str = "",
    ) -> dict[str, Any]:
        """把用户选中的候选组装成一份 `ChangeProposal`，并挂到一个待确认的 run 上。

        关键点：
        - **不写简历**：这里只创建提案，真正的写入仍由 `POST /runs/{id}/decisions` 完成；
        - 文本必须来自候选原句或用户自己的编辑，服务端只做字段白名单/长度/纯文本校验；
        - 版本与哈希绑定在用户提交的这份简历上，提案生成后简历再改就会 409。
        """
        session = self._require(session_id, interview_id)
        if session.report is None:
            raise errors.DomainError("report_not_ready", "还没有完成所有主题，无法生成修改提案", status=409)
        if self.runs is None:  # pragma: no cover - 装配缺失时明确失败，不静默写入
            raise errors.DomainError("proposal_unavailable", "提案服务未装配，请重启服务", status=503)

        candidates = build_resume_candidates(session, document)
        by_id = {item["candidateId"]: item for item in candidates}
        skipped: list[dict] = []
        grouped: dict[tuple[str, str], dict] = {}

        for pick in items:
            candidate = by_id.get(pick.candidateId)
            if candidate is None:
                skipped.append(
                    {
                        "candidateId": pick.candidateId,
                        "reason": "这条候选在当前简历上已经对不上（可能已改过简历），请刷新复盘后重新选择",
                    }
                )
                continue
            module_id = pick.moduleId or candidate.get("moduleId")
            field = pick.field or candidate.get("field")
            if not module_id or not field:
                skipped.append(
                    {
                        "candidateId": pick.candidateId,
                        "reason": "还没选目标模块/字段，这条只作为素材展示，没有生成写入提案",
                    }
                )
                continue
            module = document.module(module_id)
            if module is None:
                skipped.append({"candidateId": pick.candidateId, "reason": "目标模块在当前简历里不存在"})
                continue
            spec = get_spec(module.type)
            fspec = spec.field(field)
            if fspec is None or fspec.kind == "image":
                skipped.append(
                    {"candidateId": pick.candidateId, "reason": f"「{spec.zh}」没有可写入的字段 {field}"}
                )
                continue
            if field not in WRITABLE_TEXT_FIELDS or fspec.policy not in {"guarded", "open"}:
                skipped.append(
                    {
                        "candidateId": pick.candidateId,
                        "reason": f"「{fspec.label}」属于硬事实或资源字段，AI 不能写入；需要你在工作台手动改",
                    }
                )
                continue

            raw_text = pick.text if pick.text is not None else candidate["suggestedText"]
            text = assert_plain_text(str(raw_text).strip(), where="面试补充内容")
            if not text:
                skipped.append({"candidateId": pick.candidateId, "reason": "内容为空，未生成提案"})
                continue
            if text == str(module.data.get(field) or "").strip():
                skipped.append({"candidateId": pick.candidateId, "reason": "与简历当前内容一致，无需修改"})
                continue

            key = (module_id, field)
            if key in grouped:
                entry = grouped[key]
                if text not in entry["text"]:
                    entry["text"] = f"{entry['text'].rstrip()}\n{text}".strip()
                entry["turnIds"].append(candidate["turnId"])
                entry["quotes"].append(candidate["quote"])
            else:
                grouped[key] = {
                    "moduleId": module_id,
                    "field": field,
                    "moduleType": module.type,
                    "text": text,
                    "turnIds": [candidate["turnId"]],
                    "quotes": [candidate["quote"]],
                }

        operations: list[ReplaceFieldOp] = []
        evidence: list[dict] = []
        for (module_id, field), entry in grouped.items():
            module = document.module(module_id)
            if module is None:
                skipped.append({"candidateId": module_id, "reason": "目标模块在处理过程中消失了"})
                continue
            spec = get_spec(module.type)
            fspec = spec.field(field)
            if fspec is None:
                continue
            if len(entry["text"]) > fspec.max_length:
                skipped.append(
                    {
                        "candidateId": ",".join(entry["turnIds"]),
                        "reason": f"合并后的内容超过「{fspec.label}」的 {fspec.max_length} 字上限，请删减后重试",
                    }
                )
                continue
            operations.append(
                ReplaceFieldOp(
                    moduleId=module_id,
                    field=field,
                    before=str(module.data.get(field) or ""),
                    after=entry["text"],
                    reason=f"面试复盘：来自第 {len(evidence) + 1} 条候选（{spec.zh} · {fspec.label}）",
                    factIds=[],
                )
            )
            evidence.append(
                {
                    "kind": "interview",
                    "interviewId": session.id,
                    "turnIds": entry["turnIds"],
                    "quotes": entry["quotes"][:3],
                }
            )

        if not operations:
            raise errors.DomainError(
                "no_proposal_items",
                "没有可写入的建议：先选好目标模块并确认内容，再生成提案",
                status=409,
                details={"skipped": skipped},
            )

        proposal = ChangeProposal(
            resumeId=document.id,
            baseRevision=document.revision,
            baseHash=document.content_hash(),
            intent="interview_writeback",
            summary=f"来自面试复盘：{len(operations)} 处补充，逐项确认后才会写入",
            operations=operations,  # type: ignore[arg-type]
            evidence=evidence,
        )
        record = self.runs.open_proposal(
            session_id, document, proposal, request_id=request_id
        )
        return {
            "runId": record.id,
            "status": record.status,
            "proposal": proposal.model_dump(mode="json"),
            "skipped": skipped,
            "note": "提案不会自动写入：勾选后点「采纳选中项」才应用；拒绝则简历保持不变。",
        }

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
            if not question and self._rule_fallback_allowed(byok_key):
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
            if not question and self._rule_fallback_allowed(byok_key):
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

    def _rule_fallback_allowed(self, byok_key: str | None) -> bool:
        """只有部署者显式启用离线 mock、且用户没有自带真实 Key 时，才允许规则问题兜底。"""
        return self.container.settings.model_provider.lower() == "mock" and not byok_key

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
        """走预算的结构化调用；只有显式 mock 模式允许退回规则问题。

        - 未配置密钥 / 预算用尽 → 直接抛出可读的 DomainError，由统一错误契约返回；
        - 供应商异常或返回空问题 → 转成「面试官模型暂时不可用」的 503，不把上游细节带出网；
        - 显式 mock（且未带 BYOK）→ 返回空串，由调用方使用确定性演示问题。
        """
        fallback = self._rule_fallback_allowed(byok_key)
        adapter = self.container.model_for(byok_key, provider, model)
        subject = "interview"
        budget = self.container.budget_for(byok=bool(byok_key))
        try:
            result = await generate_metered(adapter, budget, subject,
                ModelRequest(task=task, inputs=inputs, maxTokens=max_tokens))
        except errors.DomainError:
            raise
        except Exception:  # 不把上游/网络异常原文透给用户
            if fallback:
                return ""
            raise errors.upstream_unavailable("面试官模型暂时无法生成问题，请稍后重试")
        if not result.ok or not result.structured:
            if fallback:
                return ""
            raise errors.upstream_unavailable("面试官模型暂时无法生成问题，请稍后重试")
        question = str(result.structured.get("question") or "").strip()
        if not question:
            if fallback:
                return ""
            raise errors.upstream_unavailable("面试官模型没有返回可用的面试问题，请稍后重试")
        return question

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
            #: 评分维度的中文名与标准，界面据此把 clarity 这类 key 翻成人话
            "rubric": [
                {
                    "key": d["key"],
                    "name": d["name"],
                    "hint": d["hint"],
                    "criterion": d["criterion"],
                    "technical": d.get("technical") == "1",
                }
                for d in RUBRIC_DIMENSIONS
            ],
            "report": session.report.model_dump(mode="json") if session.report else None,
        }

    def purge(self) -> int:
        now = time.time()
        dead = [key for key, value in self._sessions.items() if value[2] < now]
        for key in dead:
            self._sessions.pop(key, None)
            self._documents.pop(key, None)
        return len(dead)

    def clear_session(self, session_id: str) -> None:
        for key, value in list(self._sessions.items()):
            if value[0] == session_id:
                self._sessions.pop(key, None)
                self._documents.pop(key, None)
