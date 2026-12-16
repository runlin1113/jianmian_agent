"""岗位匹配用例（M10）。

两条路径刻意分开，不要合并成一条：

- `match`：对本地岗位种子样本做技能匹配，结论只描述这批样本；
- `match_jd`：对用户粘贴的一份具体 JD 做逐条对照，结论只描述这份 JD 与当前简历。

`match_jd` 的模型只参与「把一行要求拆成更准的关键词」，拆完必须能回查 JD 原文；
分类、引用与建议都由确定性代码完成，模型失败时退回规则，不影响可用性。
"""

from __future__ import annotations

from ..domain.jd import (
    JdMatchReport,
    build_report as build_jd_report,
    merge_terms,
    split_jd_requirements,
    validate_jd_input,
    validate_model_requirements,
)
from ..domain.jobs import (
    DEFAULT_DISCLAIMER,
    MatchReport,
    SkillHit,
    classify_skill,
)
from ..domain import errors
from ..domain.resume import ResumeDocument
from ..ports.model import ModelRequest, estimate_tokens
from .container import AppContainer


class JobService:
    def __init__(self, container: AppContainer) -> None:
        self.container = container

    async def match(
        self, *, target_job: str, document: ResumeDocument, city: str = "", limit: int = 5
    ) -> MatchReport:
        jobs = await self.container.job_provider.search(
            role=target_job, city=city, limit=max(1, min(limit, 10))
        )
        skills: list[str] = []
        for job in jobs:
            for skill in job.skills:
                if skill not in skills:
                    skills.append(skill)

        blocks = document.text_blocks()
        hits: list[SkillHit] = []
        for skill in skills:
            low = skill.lower()
            spans = [f"{module_type}:{text[:40]}" for _, module_type, _, text in blocks if low in text.lower()]
            jd_hits = [job.id for job in jobs if skill in job.skills]
            hit = classify_skill(skill, resume_spans=spans, jd_hits=jd_hits)
            hit.evidenceIds = jd_hits
            hits.append(hit)

        return MatchReport(
            targetJob=target_job,
            hits=hits,
            citations=[
                {
                    "jobId": job.id,
                    "role": job.role,
                    "city": job.city,
                    "sourceName": job.sourceName,
                    "sourceUrl": job.sourceUrl,
                    "fetchedAt": job.fetchedAt.isoformat() if job.fetchedAt else "",
                    "isSample": job.isSample,
                }
                for job in jobs
            ],
            sampleSize=len(jobs),
            disclaimer=DEFAULT_DISCLAIMER.format(n=len(jobs)),
            fallbackUsed=True,
            suggestions=[hit.suggestion for hit in hits if hit.suggestion][:6],
        )

    async def match_jd(
        self,
        *,
        target_job: str,
        jd: str,
        document: ResumeDocument,
        city: str = "",
        role: str = "",
        byok_key: str | None = None,
        provider: str | None = None,
        model: str | None = None,
    ) -> JdMatchReport:
        cleaned = validate_jd_input(jd)
        lines = split_jd_requirements(cleaned)
        if not lines:
            raise errors.contract_error(
                "这段 JD 里没有可对照的具体要求：请把「岗位职责 / 任职要求」原文按行贴进来，"
                "至少包含一条完整要求",
                field="jd",
            )

        accepted, model_state = await self._model_terms(
            cleaned, lines, target_job, byok_key=byok_key, provider=provider, model=model
        )
        requirements = merge_terms(lines, accepted)

        if model_state == "used":
            method = "rules+model"
            note = (
                "模型只参与把这些要求拆成更细的关键词；每条要求和术语都已回查 JD 原文，"
                "对照结论、状态与引用由确定性规则给出。"
            )
        elif model_state == "rejected":
            method = "rules"
            note = "模型给出的拆解无法在 JD 原文里定位，已整条丢弃，本次改用规则拆解。"
        elif model_state == "empty":
            method = "rules"
            note = "模型本次没有返回可用的拆解，已改用规则拆解；结论不受影响。"
        else:
            method = "rules"
            note = "本次按行与关键词做规则拆解（离线模式或模型不可用时同样可用）。"

        return build_jd_report(
            targetJob=target_job or role,
            role=role,
            city=city,
            jd_text=cleaned,
            requirements=requirements,
            document=document,
            method=method,  # type: ignore[arg-type]
            model_note=note,
        )

    # ------------------------------------------------------------------
    async def _model_terms(
        self,
        jd_text: str,
        lines: list[str],
        target_job: str,
        *,
        byok_key: str | None,
        provider: str | None = None,
        model: str | None = None,
    ) -> tuple[list[dict], str]:
        """返回 (通过校验的拆解, 状态)。

        状态用于向用户解释「这次到底用没用模型」，而不是把失败说成成功。
        """
        try:
            adapter = self.container.model_for(byok_key, provider, model)
        except Exception:
            return [], "unavailable"
        budget = self.container.budget_for(byok=bool(byok_key))
        payload = "\n".join(lines)
        estimated = estimate_tokens(payload) + 600
        lease = budget.reserve("jd", estimated)
        if lease is None:
            return [], "unavailable"
        try:
            result = await adapter.generate(
                ModelRequest(
                    task="jd_extract",
                    inputs={"target_job": target_job, "jd": payload, "lines": payload},
                    maxTokens=600,
                )
            )
        except Exception:
            budget.release(lease)
            return [], "unavailable"
        if not result.ok or not isinstance(result.structured, dict):
            budget.settle(lease, 0)
            return [], "unavailable"
        budget.settle(lease, result.usage.totalTokens or estimated)
        raw_entries = result.structured.get("requirements")
        accepted = validate_model_requirements(result.structured, jd_text, lines=lines)
        if accepted:
            return accepted, "used"
        if isinstance(raw_entries, list) and raw_entries:
            return [], "rejected"
        return [], "empty"
