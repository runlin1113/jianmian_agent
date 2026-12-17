"""请求/响应契约（前端类型由此生成，见 packages/contracts）。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ..application.interviews import CandidatePick
from ..application.runs import Decision, RunStart
from ..domain.memory import ConfirmedFact


class SessionOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    csrfToken: str
    expiresIn: int = 0


class ModelProbeIn(BaseModel):
    """测试连接：厂商与模型可从请求体给，也可只靠请求头。"""

    model_config = ConfigDict(extra="forbid")

    provider: str = Field(default="", max_length=40)
    model: str = Field(default="", max_length=80)


class JobMatchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    targetJob: str = Field(min_length=1, max_length=80)
    document: dict[str, Any]
    city: str = Field(default="", max_length=40)
    limit: int = Field(default=5, ge=1, le=10)


class JdMatchIn(BaseModel):
    """粘贴 JD 做逐条对照。长度与字段在这里先挡一层，业务校验再给可读提示。"""

    model_config = ConfigDict(extra="forbid")

    targetJob: str = Field(default="", max_length=80)
    role: str = Field(default="", max_length=60)
    city: str = Field(default="", max_length=40)
    jd: str = Field(min_length=1, max_length=4000)
    document: dict[str, Any]


class InterviewCandidatesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: 浏览器里的当前简历；候选映射要按它算，而不是按面试时的旧版本
    document: dict[str, Any]


class InterviewProposalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document: dict[str, Any]
    items: list[CandidatePick] = Field(min_length=1, max_length=8)


class InterviewStartIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: 浏览器里的当前简历；粘贴文本时可以为空
    document: dict[str, Any] | None = None
    targetJob: str = Field(default="", max_length=80)
    company: str = Field(default="", max_length=60)
    role: str = Field(default="", max_length=60)
    #: 岗位描述 / JD 摘录，用来决定追问方向
    jd: str = Field(default="", max_length=2000)
    #: 我的特点，一条一句
    highlights: list[str] = Field(default_factory=list, max_length=8)
    #: 粘贴的简历文本（没有本地简历时用它）
    resumeText: str = Field(default="", max_length=1500)
    topics: list[str] | None = Field(default=None, max_length=8)


class InterviewAnswerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    turnId: str = Field(min_length=1, max_length=40)
    answer: str = Field(min_length=1, max_length=4000)


class MemoryConfirmIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidates: list[dict[str, Any]] = Field(min_length=1, max_length=20)


class MemoryExtractIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=6, max_length=4000)
    category: str = Field(default="", pattern="^(|basic|education|project|internship|campus|skill|certification|growth|job_preference)$")


class ImportTextIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=20, max_length=20000)
    filename: str = Field(default="手动粘贴的简历文本", max_length=160)


class ProfileSyncIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    facts: list[ConfirmedFact] = Field(default_factory=list, max_length=200)


class ForgetPlanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: str = Field(pattern="^(document_only|memory_only|everywhere)$")
    factId: str | None = Field(default=None, max_length=60)


__all__ = [
    "RunStart",
    "Decision",
    "SessionOut",
    "JobMatchIn",
    "JdMatchIn",
    "InterviewStartIn",
    "InterviewAnswerIn",
    "InterviewCandidatesIn",
    "InterviewProposalIn",
    "MemoryConfirmIn",
    "MemoryExtractIn",
    "ImportTextIn",
    "ForgetPlanIn",
]
