"""记忆管理用例（M13）。

长期档案在浏览器 localStorage；服务端这里只是**会话级临时镜像**，
用于"这一轮对话里我确认过的事实"能被上下文装配读到，并随会话过期清空。

规则：
- 模型提出的候选必须由用户确认才进入档案；
- 用户可更正、可遗忘；遗忘时区分"只从简历删""只停止记忆""全部清除"。
"""

from __future__ import annotations

import time
from typing import Any

from ..domain import errors
from ..domain.memory import (
    MEMORY_KINDS,
    ConfirmedFact,
    ForgetScope,
    MemoryCandidate,
    ProfileMemory,
    plan_forget,
)
from ..ports.model import ModelRequest
from ..ports.model_calls import generate_metered
from ..security.ids import opaque_id
from .container import AppContainer


class ProfileService:
    def __init__(self, container: AppContainer) -> None:
        self.container = container
        self._profiles: dict[str, tuple[ProfileMemory, float]] = {}
        self._ttl = 1800.0
        self._max = 500

    def get(self, session_id: str) -> ProfileMemory:
        self._roll()
        entry = self._profiles.get(session_id)
        if entry is None:
            return ProfileMemory()
        return entry[0]

    def replace(self, session_id: str, facts: list[dict]) -> ProfileMemory:
        profile = ProfileMemory(facts=facts)
        if len({fact.id for fact in profile.facts}) != len(profile.facts):
            raise errors.contract_error("档案含重复事实 ID")
        self._save(session_id, profile)
        return profile

    def clear(self, session_id: str) -> None:
        self._profiles.pop(session_id, None)

    def confirm(self, session_id: str, candidates: list[dict[str, Any]]) -> ProfileMemory:
        profile = self.get(session_id)
        for raw in candidates[:20]:
            try:
                candidate = MemoryCandidate.model_validate({**raw, "id": raw.get("id") or opaque_id("fact", 4)})
            except Exception as exc:
                raise errors.contract_error(f"记忆候选不合法：{exc}") from exc
            if len(candidate.text.strip()) < 4:
                raise errors.contract_error("记忆文本过短")
            profile = profile.confirm_candidate(candidate)
        self._save(session_id, profile)
        return profile

    def forget(self, session_id: str, fact_id: str) -> tuple[ProfileMemory, dict]:
        profile = self.get(session_id)
        if not any(f.id == fact_id for f in profile.facts):
            raise errors.not_found("该条记忆")
        self._save(session_id, profile.forget_fact(fact_id))
        return self.get(session_id), plan_forget("memory_only", fact_id=fact_id)

    def forget_plan(self, scope: str, *, fact_id: str | None = None) -> dict:
        if scope not in {"document_only", "memory_only", "everywhere"}:
            raise errors.contract_error("scope 必须是 document_only / memory_only / everywhere")
        return plan_forget(scope, fact_id=fact_id)  # type: ignore[arg-type]

    async def extract(
        self,
        session_id: str,
        text: str,
        *,
        category: str = "",
        byok_key: str | None = None,
        provider: str | None = None,
        model: str | None = None,
    ) -> list[MemoryCandidate]:
        """从对话里提候选，不直接写入。"""
        if len(text.strip()) < 6:
            raise errors.contract_error("文本过短，无法抽取记忆")
        adapter = self.container.model_for(byok_key, provider, model)
        budget = self.container.budget_for(byok=bool(byok_key))
        result = await generate_metered(adapter, budget, session_id,
            ModelRequest(task="memory_extract", inputs={"text": text[:4000], "category": category}, maxTokens=500))
        if not result.ok or not result.structured:
            raise errors.upstream_unavailable("模型没有返回可用的记忆候选")
        out: list[MemoryCandidate] = []
        raw_items = result.structured.get("candidates")
        if not isinstance(raw_items, list):
            raw_items = []
        for raw in raw_items[:8]:
            if not isinstance(raw, dict) or not str(raw.get("text", "")).strip():
                continue
            kind = category or str(raw.get("kind") or "fact").strip()
            if kind not in MEMORY_KINDS:
                kind = "fact"  # 模型编了个不存在的类别：不报 500，归到普通事实
            try:
                candidate = MemoryCandidate(
                    id=opaque_id("mem", 4),
                    kind=kind,
                    text=str(raw["text"])[:1000],
                    reason=str(raw.get("reason", ""))[:120],
                )
            except Exception:
                continue
            out.append(candidate)
        return out

    def context_facts(self, session_id: str, *, job: str = "", limit: int = 8) -> list[str]:
        return [fact.text for fact in self.get(session_id).relevant_for(job=job, limit=limit)]

    # ------------------------------------------------------------------
    def _save(self, session_id: str, profile: ProfileMemory) -> None:
        if session_id not in self._profiles and len(self._profiles) >= self._max:
            oldest = min(self._profiles.items(), key=lambda kv: kv[1][1])
            self._profiles.pop(oldest[0], None)
        self._profiles[session_id] = (profile, time.time() + self._ttl)

    def _roll(self) -> None:
        now = time.time()
        dead = [key for key, value in self._profiles.items() if value[1] < now]
        for key in dead:
            self._profiles.pop(key, None)

    def public(self, session_id: str) -> dict[str, Any]:
        profile = self.get(session_id)
        return {
            "facts": [f.model_dump(mode="json") for f in profile.facts],
            "projects": profile.projects,
            "jobPreferences": profile.jobPreferences,
            "writingPreferences": profile.writingPreferences,
            "interests": profile.interests,
            "scope": "session",
            "note": "服务端只保留会话级临时档案；长期档案在你的浏览器里，可导出 JSON 备份。",
        }


__all__ = ["ProfileService", "ConfirmedFact", "ForgetScope"]
