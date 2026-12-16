"""模拟面试（M11，第 9.5 节）。

状态机：准备 → 提问 → 等待回答 → 基于回答追问 → 阶段小结 → 结束报告。
- 每轮绑定 `questionId`；提交回答必须带 `turnId`，同一 turnId 重放不会推进到下一问；
- rubric 版本化，评价维度：表达清晰度 / 具体证据 / 技术解释 / 岗位相关性；
- "项目真实性"改写为"表述可解释性 / 证据充分度"，不让模型断言造假或决定录用。
"""

from __future__ import annotations

import re
import secrets
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import errors
from .resume import ResumeDocument

InterviewState = Literal["preparing", "questioning", "awaiting_answer", "probing", "summarizing", "finished"]

RUBRIC_VERSION = "rubric-v2"
#: 每个维度都必须给出：评分标准、本次回答里的原文证据、下一步建议。
#: `technical` 只在技术岗位适用；非技术岗位不展示、也不参与任何加权。
RUBRIC_DIMENSIONS: tuple[dict[str, str], ...] = (
    {
        "key": "clarity",
        "name": "表达结构与清晰度",
        "hint": "结构清楚、信息密度合适",
        "criterion": "先给结论，再分点或按时序展开；句子完整、长度适中（参考 2 分钟内讲完）。",
    },
    {
        "key": "action",
        "name": "具体行动与个人贡献",
        "hint": "说清自己做了什么，而不是只讲团队",
        "criterion": "明确说出「我」做了什么动作、负责哪一部分，而不是只讲背景或团队。",
    },
    {
        "key": "evidence",
        "name": "结果与可验证证据",
        "hint": "有可核对的动作、数据与结果",
        "criterion": "给出可核对的结果、数字、时间范围、上线或服务对象。",
    },
    {
        "key": "technical",
        "name": "技术理解与决策理由",
        "hint": "能解释原理、取舍与边界",
        "criterion": "能解释为什么这样做、放弃了什么、边界在哪（仅技术岗位展示）。",
        "technical": "1",
    },
    {
        "key": "relevance",
        "name": "与目标 JD 的相关性",
        "hint": "与目标岗位要求对齐",
        "criterion": "回答呼应 JD / 岗位要求里的关键点，而不是泛泛而谈。",
    },
)

#: 技术岗位的判定词。岗位名里出现非技术词时优先按非技术处理，
#: 避免「产品经理」因为 JD 里写了「数据分析」就被技术维度误伤。
_TECH_ROLE_MARKERS = (
    "开发", "工程师", "算法", "后端", "前端", "全栈", "测试", "运维", "研发", "技术", "架构",
    "编程", "机器学习", "深度学习", "人工智能", "数据分析", "数据开发", "数据挖掘", "AI",
    "Python", "Java", "Go", "C++", "C#", "JavaScript", "TypeScript", "SQL", "Rust",
)
_NON_TECH_ROLE_MARKERS = (
    "产品经理", "产品运营", "运营", "市场", "销售", "人力", "HR", "招聘", "财务", "会计",
    "法务", "行政", "设计", "编辑", "记者", "教师", "翻译", "客服", "公关", "品牌",
)

TOPIC_BANK: tuple[dict[str, str], ...] = (
    {"id": "t-intro", "name": "自我介绍", "seed": "用两分钟介绍你自己，并说明为什么适合{job}。"},
    {"id": "t-project", "name": "项目深挖", "seed": "挑一个你最想讲的项目，说明你具体负责的部分。"},
    {"id": "t-tradeoff", "name": "技术取舍", "seed": "这个项目里你做过哪些技术取舍？为什么这样选？"},
    {"id": "t-debug", "name": "问题排查", "seed": "讲一次你排查最久的问题，你的定位过程是什么？"},
    {"id": "t-collab", "name": "协作沟通", "seed": "讲一次你和他人意见不一致的经历，最后如何推进？"},
    {"id": "t-growth", "name": "学习能力", "seed": "最近半年你自学了什么？怎么验证学会了？"},
    {"id": "t-career", "name": "岗位理解", "seed": "你理解{role}的核心职责是什么？"},
    {"id": "t-risk", "name": "压力追问", "seed": "如果{company}这个岗位的关键指标没达成，你会先看什么？"},
)

MAX_FOLLOW_UPS_PER_TOPIC = 2
#: 单场面试最多沉淀多少条"记忆要点"，避免会话膨胀
MAX_NOTES = 40

# ---------------------------------------------------------------------------
# 目标设定：公司 / 岗位 / JD / 我的特点
# ---------------------------------------------------------------------------
_STOP_UNITS = frozenset(
    {
        "我们", "你们", "他们", "负责", "要求", "岗位", "工作", "相关", "优先", "熟悉", "具备",
        "能力", "经验", "以及", "或者", "能够", "公司", "团队", "任职", "职责", "加分", "以上",
        "左右", "进行", "参与", "完成", "使用", "了解", "掌握", "良好", "一定", "其他", "根据",
    }
)
_UNIT_RE = re.compile(r"[A-Za-z][A-Za-z0-9+#._\-]{1,24}|[\u4e00-\u9fff]{2,}")


def keyword_units(text: str, *, limit: int = 24) -> list[str]:
    """把岗位描述切成可核对的匹配单元：英文词原样保留，中文按二元组切。

    不做分词模型，只为了"回答里有没有正面呼应岗位"这一件事：
    二元组会让「后端开发」也能被「后端」命中，代价是噪声略高，但对打分够用。
    """
    units: list[str] = []
    for token in _UNIT_RE.findall(text or ""):
        if token in _STOP_UNITS:
            continue
        if token.isascii():
            units.append(token.lower())
        elif len(token) == 2:
            units.append(token)
        else:
            units.extend(token[i : i + 2] for i in range(len(token) - 1))
        if len(units) >= limit * 3:
            break
    seen: set[str] = set()
    kept: list[str] = []
    for unit in units:
        # 二元组也会切出停用词（「经验优先」→「优先」），这里再筛一遍
        if len(unit) < 2 or unit in seen or unit in _STOP_UNITS:
            continue
        seen.add(unit)
        kept.append(unit)
        if len(kept) >= limit:
            break
    return kept


class InterviewBrief(BaseModel):
    """面试目标：越具体，问题才越像这一场面试。"""

    model_config = ConfigDict(extra="forbid")

    company: str = Field(default="", max_length=60)
    role: str = Field(default="", max_length=60)
    jd: str = Field(default="", max_length=2000)
    #: 我的特点 / 想让人记住的点，一条一句
    highlights: list[str] = Field(default_factory=list, max_length=8)

    @field_validator("company", "role", "jd")
    @classmethod
    def _strip(cls, v: str) -> str:
        return " ".join((v or "").split())

    @field_validator("highlights")
    @classmethod
    def _clean_highlights(cls, v: list[str]) -> list[str]:
        return [" ".join(h.split())[:80] for h in v if h and h.strip()][:8]

    @property
    def label(self) -> str:
        parts = [p for p in (self.company, self.role) if p]
        return " · ".join(parts)

    def units(self) -> list[str]:
        """用于"是否呼应岗位"的匹配单元；岗位名权重最高，其次 JD 与自述特点。"""
        return keyword_units(" ".join([self.role, self.jd, *self.highlights]))


class InterviewNote(BaseModel):
    """面试过程中的"记忆要点"：候选人自己说过的、可复述的具体内容。

    只用来让面试官前后呼应（"你刚才提到…"），不进入简历、不算能力事实。
    """

    model_config = ConfigDict(extra="forbid")

    noteId: str
    turnId: str
    topicId: str
    text: str = Field(max_length=160)
    #: 证据 = 带数字/结果；经历 = 具体动作描述
    kind: Literal["证据", "经历"] = "经历"


_SENT_SPLIT = re.compile(r"[。！？!?；;\n]+")
_EVIDENCE_WORDS = (
    "负责", "优化", "实现", "解决", "上线", "提升", "降低", "重构", "设计",
    "排查", "测试", "部署", "结果", "指标", "落地", "接入",
)


def extract_notes(turn: "InterviewTurn", *, limit: int = 3) -> list[InterviewNote]:
    """从一轮回答里挑出可回引的要点。规则确定、可复现，不调用模型。"""
    answer = (turn.answer or "").strip()
    if len(answer) < 16:
        return []
    scored: list[tuple[int, str]] = []
    for raw in _SENT_SPLIT.split(answer):
        sentence = raw.strip(" ，,、\t")
        if len(sentence) < 8:
            continue
        score = 0
        has_number = any(ch.isdigit() for ch in sentence)
        if has_number:
            score += 3
        if any(word in sentence for word in _EVIDENCE_WORDS):
            score += 2
        if "我" in sentence:
            score += 1
        if score <= 0:
            continue
        scored.append((score, sentence))
    scored.sort(key=lambda item: -item[0])
    notes: list[InterviewNote] = []
    for index, (_, sentence) in enumerate(scored[:limit]):
        notes.append(
            InterviewNote(
                noteId=f"n-{turn.turnId[-4:]}-{index}",
                turnId=turn.turnId,
                topicId=turn.topicId,
                text=sentence[:160],
                kind="证据" if any(ch.isdigit() for ch in sentence) else "经历",
            )
        )
    return notes


def needs_follow_up(turn: "InterviewTurn | None") -> bool:
    """回答够不够具体：短得没信息，或者只有形容词没有数字/结果，就值得追一轮。

    数字 + 结果的组合已经是"能落地的回答"，即使句子不长也直接换主题，
    否则一场面试会耗在同一个项目上。
    """
    if turn is None:
        return True
    answer = (turn.answer or "").strip()
    if len(answer) < 25:
        return True
    has_number = any(ch.isdigit() for ch in answer)
    has_outcome = any(word in answer for word in ("结果", "上线", "提升", "降低", "所以", "最后", "因为"))
    if has_number and has_outcome:
        return False
    return len(answer) < 60


class InterviewTurn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    turnId: str
    questionId: str
    topicId: str
    question: str
    answer: str = ""
    #: 追问轮次：0 = 主题首问，1..N = 追问
    depth: int = 0
    askedAt: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    answeredAt: datetime | None = None
    #: 关联的简历表述（可定位到模块/字段）
    resumeRefs: list[dict] = Field(default_factory=list)


ScoreConfidence = Literal["high", "medium", "low"]


class ScoreEvidence(BaseModel):
    """一条来自本次回答的原文证据。`quote` 必须是该回答的子串。"""

    model_config = ConfigDict(extra="forbid")

    turnId: str
    turnIndex: int = 0
    topicId: str = ""
    quote: str = Field(min_length=1, max_length=120)


class ScoreItem(BaseModel):
    """一个评价维度：分数 + 标准 + 原文证据 + 建议 + 置信度。

    `score=None` 表示证据不足：不硬给分，界面显示「证据不足」。
    """

    model_config = ConfigDict(extra="forbid")

    dimension: str
    name: str = ""
    score: int | None = Field(default=None, ge=0, le=5)
    criterion: str = ""
    basis: str = ""
    advice: str = ""
    evidence: list[ScoreEvidence] = Field(default_factory=list)
    confidence: ScoreConfidence = "medium"
    #: 本次回答里没有可评价的内容：显示「证据不足」，而不是打 0 分
    insufficient: bool = False
    #: 解释「这条结论说明什么、不说明什么」
    note: str = ""


class InterviewReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sessionId: str
    rubricVersion: str = RUBRIC_VERSION
    scores: list[ScoreItem] = Field(default_factory=list)
    #: 本次适用的维度（技术维度只在技术岗出现）
    dimensions: list[dict] = Field(default_factory=list)
    highlights: list[str] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
    #: 可回写为简历修改提案的素材（必须经用户确认）
    resumeCandidates: list[dict] = Field(default_factory=list)
    memoryCandidates: list[dict] = Field(default_factory=list)
    proposalHints: list[dict] = Field(default_factory=list)
    disclaimer: str = (
        "评分只基于本场问答文本，是练习反馈：不是录用概率、不是招聘结论，"
        "也不是对你能力的客观认证。没有出现证据的维度会标为「证据不足」。"
    )


class InterviewSession(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: "iv-" + secrets.token_hex(5))
    resumeId: str
    resumeRevision: int
    targetJob: str = ""
    brief: InterviewBrief = Field(default_factory=InterviewBrief)
    state: InterviewState = "preparing"
    rubricVersion: str = RUBRIC_VERSION
    topicIds: list[str] = Field(default_factory=list)
    currentTopicIndex: int = 0
    followUps: int = 0
    turns: list[InterviewTurn] = Field(default_factory=list)
    notes: list[InterviewNote] = Field(default_factory=list)
    createdAt: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    finishedAt: datetime | None = None
    report: InterviewReport | None = None

    # ---- 状态迁移 ---------------------------------------------------------
    @property
    def current_turn(self) -> InterviewTurn | None:
        return self.turns[-1] if self.turns else None

    def start(self, topics: list[str] | None = None) -> "InterviewSession":
        if self.state != "preparing":
            raise errors.contract_error("会话已经开始")
        chosen = topics or [t["id"] for t in TOPIC_BANK][:6]
        if not chosen:
            raise errors.contract_error("至少需要一个面试主题")
        new = self.model_copy(deep=True)
        new.topicIds = chosen[: len(TOPIC_BANK)]
        new.state = "questioning"
        return new

    def ask(self, question: str, *, resume_refs: list[dict] | None = None) -> "InterviewSession":
        """开出一个新问题（首问或追问），并进入等待回答。"""
        if self.state not in {"questioning", "awaiting_answer", "probing", "summarizing"}:
            raise errors.contract_error(f"当前状态 {self.state} 不能提问")
        if self.state == "awaiting_answer" and self.current_turn and not self.current_turn.answer:
            raise errors.contract_error("上一问还没有回答")
        new = self.model_copy(deep=True)
        topic_id = new.topicIds[min(new.currentTopicIndex, len(new.topicIds) - 1)]
        depth = new.followUps
        new.turns.append(
            InterviewTurn(
                turnId="turn-" + secrets.token_hex(4),
                questionId=f"q-{secrets.token_hex(3)}",
                topicId=topic_id,
                question=question,
                depth=depth,
                resumeRefs=resume_refs or [],
            )
        )
        new.state = "awaiting_answer"
        return new

    def answer(self, turn_id: str, text: str) -> "InterviewSession":
        """提交回答。turnId 不匹配 → 409（防止重试重复推进）。"""
        if self.state != "awaiting_answer":
            raise errors.contract_error(f"当前状态 {self.state} 不接受回答")
        turn = self.current_turn
        if turn is None or turn.turnId != turn_id:
            raise errors.DomainError(
                "turn_conflict",
                "回答与当前轮次不匹配，可能已在其他标签页提交",
                status=409,
                details={"expected": turn.turnId if turn else None},
            )
        if turn.answer:
            return self  # 幂等重放
        if not text.strip():
            raise errors.contract_error("回答不能为空")
        if len(text) > 4000:
            raise errors.contract_error("回答过长（上限 4000 字）")
        new = self.model_copy(deep=True)
        new.turns[-1].answer = text.strip()
        new.turns[-1].answeredAt = datetime.now(timezone.utc)
        new.state = "probing"
        return new

    def next_question_or_advance(self, *, follow_up: bool | None = None) -> "InterviewSession":
        """决定继续追问还是进入下一主题。追问次数有上限，且只在回答不够具体时追问。"""
        new = self.model_copy(deep=True)
        if follow_up is None:
            follow_up = needs_follow_up(self.current_turn)
        if follow_up and new.followUps < MAX_FOLLOW_UPS_PER_TOPIC:
            new.followUps += 1
            new.state = "questioning"
            return new
        new.followUps = 0
        new.currentTopicIndex += 1
        if new.currentTopicIndex >= len(new.topicIds):
            new.state = "summarizing"
            return new
        new.state = "questioning"
        return new

    def remember(self, notes: list[InterviewNote]) -> "InterviewSession":
        """把本轮要点并进会话记忆：按文本去重，只保留最近的 MAX_NOTES 条。"""
        if not notes:
            return self
        new = self.model_copy(deep=True)
        seen = {n.text for n in new.notes}
        for note in notes:
            if note.text in seen:
                continue
            seen.add(note.text)
            new.notes.append(note)
        if len(new.notes) > MAX_NOTES:
            new.notes = new.notes[-MAX_NOTES:]
        return new

    def memory_digest(self, *, exclude_topic: str | None = None, limit: int = 4) -> str:
        """给面试官看的上下文：候选人已经说过的具体内容，用来前后呼应、避免重复问。"""
        picked = [n for n in self.notes if n.topicId != exclude_topic][-limit:]
        if not picked:
            picked = self.notes[-limit:]
        return "\n".join(f"- {n.text}" for n in picked)

    def finish(self, report: InterviewReport) -> "InterviewSession":
        new = self.model_copy(deep=True)
        new.state = "finished"
        new.finishedAt = datetime.now(timezone.utc)
        new.report = report
        return new

    def progress(self) -> dict:
        answered = sum(1 for t in self.turns if t.answer)
        return {
            "topicIndex": self.currentTopicIndex,
            "topicTotal": len(self.topicIds),
            "answered": answered,
            "state": self.state,
            "rubricVersion": self.rubricVersion,
        }


# ---------------------------------------------------------------------------
# 评价量表（rubric-v2）的确定性规则
# ---------------------------------------------------------------------------
_STRUCTURE_MARKERS = (
    "首先", "其次", "然后", "接着", "最后", "第一", "第二", "第三", "一方面", "另一方面",
    "1.", "2.", "3.", "①", "②", "背景", "当时", "结果", "总结", "总的来说",
)
_ACTION_VERBS = (
    "负责", "做了", "实现", "搭建", "设计", "优化", "排查", "推动", "协调", "上线", "重构",
    "编写", "写", "加", "改", "测试", "部署", "参与", "主导", "独立", "完成", "定位", "拆分",
    "调研", "采用", "引入", "用",
)


def _has_action(text: str) -> bool:
    """「我在……负责……」这种把『我』和动作分开说的句子也算个人贡献。"""
    if re.search(r"(?:没有|未曾|没做过|不曾|尚未|not|never|without)\s*[^。；;，,]{0,24}(?:负责|做|实现|设计|部署|参与|manage|built)", text, re.I):
        return False
    return "我" in text and any(verb in text for verb in _ACTION_VERBS)

_RESULT_MARKERS = (
    "提升", "降低", "减少", "缩短", "上线", "覆盖", "服务", "达到", "增长", "节省",
    "稳定", "通过率", "转化", "承载", "从", "降到", "提到",
)
_REASON_MARKERS = (
    "因为", "所以", "取舍", "权衡", "原理", "复杂度", "架构", "索引", "并发", "瓶颈",
    "对比", "没用", "选择", "方案", "边界", "权衡", "原因", "实现方式",
)


def is_technical_role(session: "InterviewSession") -> bool:
    """技术维度是否适用于这场面试。

    先看岗位名：写了「产品经理」就不因为 JD 里出现「数据分析」而启用技术维度。
    岗位名为空时才回退到 JD 与自述特点。
    """
    brief = session.brief
    role_text = " ".join([brief.role or "", session.targetJob or ""])
    low = role_text.lower()
    if any(marker.lower() in low for marker in _NON_TECH_ROLE_MARKERS) and not any(
        marker.lower() in low for marker in _TECH_ROLE_MARKERS
    ):
        return False
    if any(marker.lower() in low for marker in _TECH_ROLE_MARKERS):
        return True
    extra = " ".join([brief.jd, *brief.highlights]).lower()
    return any(marker.lower() in extra for marker in _TECH_ROLE_MARKERS)


def _sentences(answer: str) -> list[str]:
    return [part.strip(" ，,、\t") for part in _SENT_SPLIT.split(answer or "") if len(part.strip(" ，,、\t")) >= 8]


def _quote(answer: str, markers: tuple[str, ...], *, limit: int = 90) -> str:
    """取一句能支撑该维度的原文，并保证返回值是回答的子串（不加省略号）。"""
    sentences = _sentences(answer)
    if not sentences:
        return ""
    hit = next((s for s in sentences if any(m in s for m in markers)), None)
    chosen = hit or max(sentences, key=len)
    return chosen[:limit].rstrip(" ，,、\t")


def _evidence(turns: list["InterviewTurn"], markers: tuple[str, ...], *, limit: int = 2) -> list[ScoreEvidence]:
    out: list[ScoreEvidence] = []
    seen: set[str] = set()
    for index, turn in enumerate(turns, start=1):
        quote = _quote(turn.answer, markers)
        if not quote or quote not in turn.answer or quote in seen:
            continue
        seen.add(quote)
        out.append(
            ScoreEvidence(turnId=turn.turnId, turnIndex=index, topicId=turn.topicId, quote=quote)
        )
        if len(out) >= limit:
            break
    return out


def _score_item(
    key: str,
    *,
    score: int | None,
    basis: str,
    advice: str,
    evidence: list[ScoreEvidence],
    confidence: ScoreConfidence,
    insufficient: bool = False,
    note: str = "",
) -> ScoreItem:
    meta = next((d for d in RUBRIC_DIMENSIONS if d["key"] == key), {"name": key, "criterion": ""})
    return ScoreItem(
        dimension=key,
        name=meta["name"],
        score=None if insufficient or score is None else max(0, min(5, score)),
        criterion=meta["criterion"],
        basis=basis,
        advice=advice,
        evidence=evidence,
        confidence=confidence,
        insufficient=insufficient,
        note=note,
    )


def _dimension_meta(*, technical: bool) -> list[dict]:
    return [
        {"key": d["key"], "name": d["name"], "criterion": d["criterion"], "applicable": True}
        for d in RUBRIC_DIMENSIONS
        if d.get("technical") != "1" or technical
    ]


def _verify_quotes(report: InterviewReport, answered: list["InterviewTurn"]) -> InterviewReport:
    """防御性校验：删掉任何无法在原始回答里定位的引用。

    正常构建路径不会产生假引用；这里挡住的是以后有人改评分规则时不小心拼接了
    模型自由文本的情况——报告里出现的每一句都必须在候选人说过的话里。
    """
    answers = [t.answer for t in answered if t.answer]
    cleaned: list[ScoreItem] = []
    for item in report.scores:
        kept = [ev for ev in item.evidence if any(ev.quote and ev.quote in answer for answer in answers)]
        if len(kept) != len(item.evidence):
            item = item.model_copy(update={"evidence": kept, "confidence": "low"})
        cleaned.append(item)
    return report.model_copy(update={"scores": cleaned})


def build_report(session: InterviewSession, document: "ResumeDocument | None" = None) -> InterviewReport:
    """基于本次回答做**可解释**的规则评分。

    分数只描述「这几段回答」：每项都带标准、原句与建议；没有足够内容时标为证据不足。
    模型不参与打分（第 16 章的可解释基线），因此不会出现无法复核的自由文本判断。
    """
    answered = [t for t in session.turns if t.answer]
    technical = is_technical_role(session)
    dims = _dimension_meta(technical=technical)

    if not answered:
        scores = [
            _score_item(
                d["key"],
                score=None,
                basis="本次没有回答记录",
                advice="先完成至少两轮问答，再生成报告",
                evidence=[],
                confidence="low",
                insufficient=True,
                note="没有回答就没有可评价的内容；这不代表你的能力。",
            )
            for d in dims
        ]
        return InterviewReport(
            sessionId=session.id,
            scores=scores,
            dimensions=dims,
            gaps=["本次没有有效回答"],
        )

    total = len(answered)
    avg_len = sum(len(t.answer) for t in answered) / total
    thin = total < 2  # 只有一轮时不下结构判断
    scores: list[ScoreItem] = []

    # ---- 表达结构与清晰度 --------------------------------------------
    structured = [t for t in answered if any(m in t.answer for m in _STRUCTURE_MARKERS)]
    ratio = len(structured) / total
    scores.append(
        _score_item(
            "clarity",
            score=None if thin else 1 + round(ratio * 3) + (1 if 60 <= avg_len <= 500 else 0),
            basis=f"{len(structured)}/{total} 轮出现分点或时序表述；平均 {int(avg_len)} 字",
            advice="用「结论—做法—结果」三段作答，控制在 2 分钟内",
            evidence=_evidence(structured or answered, _STRUCTURE_MARKERS),
            confidence="high" if total >= 3 and ratio >= 0.5 else "medium",
            insufficient=thin,
            note="" if not thin else "只答了一轮，结构判断不稳定；多答两轮再回来看。",
        )
    )

    # ---- 具体行动与个人贡献 ------------------------------------------
    acted = [t for t in answered if _has_action(t.answer)]
    action_ratio = len(acted) / total
    scores.append(
        _score_item(
            "action",
            score=None if thin else 1 + round(action_ratio * 4),
            basis=f"{len(acted)}/{total} 轮明确说到个人动作与分工",
            advice="用「我 + 动作 + 对象」开头，说清你负责的那一部分，再补结果",
            evidence=_evidence(acted or answered, ("我",)),
            confidence="high" if action_ratio >= 0.5 else ("low" if not acted else "medium"),
            insufficient=thin,
            note="" if acted else "本次回答里没有出现个人动作表述；只说明这几段没讲到，不代表你没做过。",
        )
    )

    # ---- 结果与可验证证据 --------------------------------------------
    with_digits = [t for t in answered if any(ch.isdigit() for ch in t.answer)]
    with_results = [t for t in answered if any(m in t.answer for m in _RESULT_MARKERS)]
    scores.append(
        _score_item(
            "evidence",
            score=None if thin else min(5, 1 + min(3, len(with_digits)) + (1 if len(with_results) > len(with_digits) else 0)),
            basis=f"{len(with_digits)}/{total} 轮含可核对数字；{len(with_results)} 轮有结果表述",
            advice="补一条能给出数字、时间范围或上线事实的例子；数字必须能核对",
            evidence=_evidence(with_digits or with_results or answered, _RESULT_MARKERS + ("0", "1", "2", "3", "4", "5", "6", "7", "8", "9")),
            confidence="high" if len(with_digits) >= 2 else ("low" if not with_digits else "medium"),
            insufficient=thin,
            note="" if with_digits or with_results else "回答里没有数字或结果表述；这是这几段回答的情况，不是对你成果的判断。",
        )
    )

    # ---- 技术理解与决策理由（仅技术岗）--------------------------------
    if technical:
        reasoned = [t for t in answered if any(m in t.answer for m in _REASON_MARKERS)]
        scores.append(
            _score_item(
                "technical",
                score=None if not reasoned else min(5, 1 + len(reasoned)),
                basis=f"{len(reasoned)}/{total} 轮解释到原理、取舍或排查理由",
                advice="对关键选型补一句「为什么不用另一个方案」，并说清边界",
                evidence=_evidence(reasoned, _REASON_MARKERS),
                confidence="high" if len(reasoned) >= 2 else ("low" if not reasoned else "medium"),
                insufficient=not reasoned,
                note="" if reasoned else "这场问答没有出现可评价的技术细节；不代表你不懂技术，可以下一场主动展开一次取舍。",
            )
        )

    # ---- 与目标 JD 的相关性 ------------------------------------------
    units = session.brief.units()
    if not units:
        units = keyword_units(" ".join([session.targetJob or "", *session.brief.highlights]))
    job_label = session.brief.label or session.targetJob or "目标岗位"
    relevant = [t for t in answered if units and any(unit in t.answer.lower() for unit in units)]
    hit_units = sorted({unit for unit in units if any(unit in t.answer.lower() for t in answered)})
    if not units:
        scores.append(
            _score_item(
                "relevance",
                score=None,
                basis="没有提供 JD 或岗位名，缺少对照基准",
                advice="把 JD 或目标岗位填上，这一维度才有意义",
                evidence=[],
                confidence="low",
                insufficient=True,
                note="不是「不相关」：只是没有可对照的岗位要求。",
            )
        )
    else:
        scores.append(
            _score_item(
                "relevance",
                score=min(5, 1 + len(relevant)),
                basis=f"{len(relevant)}/{total} 轮回应「{job_label}」的要求，命中 {len(hit_units)} 个岗位关键词",
                advice="把项目结果翻译成这个岗位关心的指标",
                evidence=_evidence(relevant or answered, tuple(units)),
                confidence="high" if len(relevant) >= 2 else ("low" if not relevant else "medium"),
                note="" if relevant else "本次回答没有正面呼应岗位要求；只说明没讲到，不代表你与岗位不匹配。",
            )
        )

    gaps: list[str] = []
    # JD 里提了、但整场没展开的点：只做提示，不断言候选人不会
    if units:
        missed = sorted(
            [unit for unit in units if unit not in hit_units],
            key=lambda unit: (not unit.isascii(), -len(unit)),
        )
        if missed:
            gaps.append("岗位描述里提到但本次没有展开：" + "、".join(missed[:3]))

    highlights: list[str] = []
    if with_digits:
        highlights.append(f"有证据的回答：{with_digits[0].answer[:60]}")

    candidates = build_resume_candidates(session, document) if document is not None else []
    memory_candidates = [
        {
            "kind": "fact",
            "text": n.text,
            "sourceRef": f"interview:{session.id}:{n.turnId}",
            "reason": "面试中你自己说过、且带具体动作或结果，确认后可写入长期档案",
        }
        for n in session.notes[:4]
    ] or [
        {
            "kind": "fact",
            "text": t.answer[:120],
            "sourceRef": f"interview:{session.id}:{t.turnId}",
            "reason": "面试中补充的新事实，确认后可写入长期档案",
        }
        for t in answered[:3]
    ]
    proposal_hints = [
        {
            "moduleType": "project",
            "field": "desc",
            "reason": "把面试中讲清楚的细节补回简历",
            "sourceTurnId": t.turnId,
        }
        for t in answered[:2]
    ]

    report = InterviewReport(
        sessionId=session.id,
        scores=scores,
        dimensions=dims,
        highlights=highlights,
        gaps=gaps or ["暂无明显缺口，可继续加大追问深度"],
        resumeCandidates=candidates,
        memoryCandidates=memory_candidates,
        proposalHints=proposal_hints,
    )
    return _verify_quotes(report, answered)


# ---------------------------------------------------------------------------
# 面试 → 简历候选（只生成素材，不写简历）
# ---------------------------------------------------------------------------
#: 允许作为回写目标的文本字段：与模块策略里的 guarded/open 保持一致
WRITABLE_TEXT_FIELDS = frozenset({"desc", "eval", "skills", "course", "level"})


def _resume_target(sentence: str, document: "ResumeDocument") -> dict | None:
    """只有回答点名了简历里的项目/公司时，才自动指到那一块。

    不做模糊猜测：目标不明确时交给用户选，或只作为素材展示。
    """
    low = sentence.lower()
    for module in document.sorted_modules():
        if module.type not in {"project", "internship"}:
            continue
        title_field = "proj_name" if module.type == "project" else "company"
        title = str(module.data.get(title_field) or "").strip()
        if len(title) >= 2 and title.lower() in low:
            return {
                "moduleId": module.id,
                "moduleType": module.type,
                "field": "desc",
                "confidence": "high",
                "reason": f"回答里点名了简历中的「{title}」",
            }
    return None


def build_resume_candidates(
    session: InterviewSession,
    document: "ResumeDocument | None",
    *,
    limit: int = 6,
) -> list[dict]:
    """从本场回答里挑出可补进简历的原文片段，并标出来源。

    约束：
    - 文本永远是候选人自己说过的句子（原样截取），不做改写、不推断数字；
    - 目标模块/字段能确定就指出来，不能确定就 `needsTarget=True`，只展示素材；
    - `precheck` 用与服务端 apply 同一套事实守卫预演一次，让用户先看到风险。
    """
    if document is None:
        return []
    from .facts import check_guarded_rewrite, extract_facts, fact_tokens
    from .modules import get_spec

    allowed = fact_tokens(extract_facts(document, status="confirmed"))
    candidates: list[dict] = []
    seen: set[str] = set()
    turns = [t for t in session.turns if t.answer]
    for index, turn in enumerate(turns, start=1):
        marker_pool = _ACTION_VERBS + _RESULT_MARKERS
        sentence = _quote(turn.answer, marker_pool, limit=120)
        if len(sentence) < 8 or sentence in seen:
            continue
        seen.add(sentence)
        target = _resume_target(sentence, document)
        candidate: dict = {
            "candidateId": f"cand-{turn.turnId[-4:]}-{index}",
            "text": sentence,
            "quote": sentence,
            "turnId": turn.turnId,
            "turnIndex": index,
            "topicId": turn.topicId,
            "question": turn.question,
            "sourceKind": "answer",
            "needsTarget": target is None,
            "moduleId": target["moduleId"] if target else None,
            "moduleType": target["moduleType"] if target else None,
            "field": target["field"] if target else None,
            "moduleLabel": "",
            "fieldLabel": "",
            "suggestedText": sentence,
            "confidence": target["confidence"] if target else "medium",
            "reason": target["reason"] if target else "这条来自你的回答；还没确定补到简历哪一块，请先选择目标",
            "precheck": {"ok": True, "violations": []},
        }
        if target:
            module = document.module(target["moduleId"])
            spec = get_spec(module.type) if module else None
            fspec = spec.field(target["field"]) if spec else None
            current = str(module.data.get(target["field"]) or "") if module else ""
            proposed = (current.rstrip() + "\n" + sentence).strip() if current.strip() else sentence
            candidate["moduleLabel"] = f"{spec.zh} · {module.title}" if spec and module else ""
            candidate["fieldLabel"] = fspec.label if fspec else target["field"]
            candidate["suggestedText"] = proposed
            violations: list[dict] = []
            if fspec and len(proposed) > fspec.max_length:
                violations.append(
                    {
                        "kind": "length_overflow",
                        "detail": f"补进去会超过「{fspec.label}」的 {fspec.max_length} 字上限，请先删减",
                        "severity": "block",
                    }
                )
            elif fspec:
                guard = check_guarded_rewrite(current, proposed, allowed_tokens=allowed)
                violations.extend(v.as_dict() for v in guard.violations)
            candidate["precheck"] = {"ok": not violations, "violations": violations}
            if violations:
                candidate["reason"] = (
                    candidate["reason"] + "；这句话包含简历里还没有的数字/日期，事实守卫会拦下，"
                    "请先修改措辞或在工作台手动补充"
                )
        candidates.append(candidate)
        if len(candidates) >= limit:
            break
    return candidates
