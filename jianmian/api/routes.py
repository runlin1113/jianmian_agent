"""业务路由（第 12.1 节首批 API）。

刻意**没有** POST /resumes：简历主数据留在浏览器，服务端只保存 run 的工作副本。
这样"服务端不持久化简历正文"不是一句声明，而是路由上根本不存在这个入口。
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse

from ..application.runs import public_view
from ..domain import errors
from ..domain.interview import InterviewBrief
from ..domain.model_providers import KEY_MAX_LEN, catalog
from ..domain.modules import DEFAULT_APPEARANCE, DENSITY_BUDGETS, MODULE_SPECS, TEMPLATES, THEMES
from ..domain.resume import document_from_text, new_document, validate_document
from ..security.net import UploadRejected
from .guards import client_ip, session_id
from .schemas import (
    Decision,
    ForgetPlanIn,
    ImportTextIn,
    InterviewAnswerIn,
    InterviewCandidatesIn,
    InterviewProposalIn,
    InterviewStartIn,
    JdMatchIn,
    JobMatchIn,
    MemoryConfirmIn,
    MemoryExtractIn,
    ModelProbeIn,
    ProfileSyncIn,
    RunStart,
)

router = APIRouter()


def _services(request: Request):
    return request.app.state.services


def _model_choice(request: Request) -> tuple[str | None, str | None, str | None]:
    """从请求头取 (Key, 厂商, 模型)。

    - Key 只走 `x-jm-byok`：不进 JSON、不进日志、不进事件、不回显；
    - 厂商与模型**不是**密钥，但仍只接受注册表内的 id 与安全字符集的模型名；
    - 三者在 Key 为空时都返回 None，回到服务端默认模型。
    """
    settings = _services(request).container.settings
    if not settings.allow_byok:
        return None, None, None
    key = (request.headers.get("x-jm-byok") or "").strip()
    if any(ch in key for ch in "\r\n\x00") or len(key) > KEY_MAX_LEN:
        raise errors.DomainError("invalid_key", "Key 格式不合法", status=400)
    provider = (request.headers.get("x-jm-provider") or "").strip().lower()[:40] or None
    model = (request.headers.get("x-jm-model") or "").strip()[:80] or None
    return key or None, provider, model


async def _read_upload(request: Request, upload: UploadFile | None) -> tuple[str, bytes]:
    if upload is None:
        raise errors.contract_error("缺少 file 字段")
    limit = _services(request).container.settings.max_upload_bytes
    data = await upload.read(limit + 1)
    if len(data) > limit:
        raise UploadRejected("payload_too_large", f"文件超过 {limit // (1024 * 1024)} MB 上限")
    return upload.filename or "upload", data


# ----------------------------------------------------------------------
# 基础
# ----------------------------------------------------------------------
@router.get("/healthz")
async def healthz() -> dict[str, Any]:
    return {"ok": True}


@router.post("/session")
async def bootstrap_session(request: Request) -> dict[str, Any]:
    services = _services(request)
    sid = session_id(request)
    return {
        "csrfToken": services.container.signer.csrf_token(sid),
        "expiresIn": services.container.settings.run_ttl_seconds,
    }


@router.get("/config")
async def get_config(request: Request) -> dict[str, Any]:
    services = _services(request)
    settings = services.container.settings
    sid = session_id(request)
    return {
        **settings.public_view(),
        "csrfToken": services.container.signer.csrf_token(sid),
        "limits": {
            "maxInstructionChars": 4000,
            "maxFormatRepairs": settings.max_format_repairs,
            "runBudgetSeconds": settings.run_budget_seconds,
            "runTtlSeconds": settings.run_ttl_seconds,
            "maxEventsPerRun": settings.max_events_per_run,
        },
    }


# ----------------------------------------------------------------------
# 模型厂商（自带 Key）
# ----------------------------------------------------------------------
@router.get("/model/providers")
async def model_providers(request: Request) -> dict[str, Any]:
    """厂商目录：只下发可选厂商、建议模型与 Key 获取地址，不含任何密钥。"""
    settings = _services(request).container.settings
    return {
        "providers": catalog(
            settings.byok_providers,
            allow_local=settings.allow_local_model,
            custom_ready=bool(settings.custom_base_url),
        ),
        "allowByok": settings.allow_byok,
        "customReady": bool(settings.custom_base_url),
        "keyMaxLength": KEY_MAX_LEN,
        "note": "Key 只在本次请求的请求头里出现，服务端不落盘、不写日志、不回显。",
    }


@router.post("/model/probe")
async def probe_model(request: Request, payload: ModelProbeIn) -> dict[str, Any]:
    """测试连接：一次最小请求，验证 Key / 厂商 / 模型名三者是否对得上。"""
    services = _services(request)
    key, provider, model = _model_choice(request)
    return await services.container.probe_model(
        key, payload.provider or provider, payload.model or model
    )


@router.get("/meta/modules")
async def meta_modules() -> dict[str, Any]:
    """模块注册表：前端据此动态渲染编辑器与字段权限提示。"""
    return {
        "modules": [
            {
                "type": spec.type,
                "zh": spec.zh,
                "icon": spec.icon,
                "slot": spec.slot,
                "multiple": spec.multiple,
                "skippable": spec.skippable,
                "titleField": spec.title_field,
                "aiTarget": spec.ai_target,
                "fields": [
                    {
                        "name": f.name,
                        "label": f.label,
                        "kind": f.kind,
                        "policy": f.policy,
                        "aiEditable": f.ai_editable,
                        "maxLength": f.max_length,
                    }
                    for f in spec.fields
                ],
            }
            for spec in MODULE_SPECS
        ],
        "templates": list(TEMPLATES),
        "themes": list(THEMES),
        "defaultAppearance": DEFAULT_APPEARANCE,
        "densityBudgets": DENSITY_BUDGETS,
    }


@router.get("/meta/toolbox")
async def meta_toolbox(request: Request) -> dict[str, Any]:
    """工具目录（只读）：前端可以展示"智能体能做什么 / 不能做什么"。"""
    registry = _services(request).container.registry
    return {"tools": registry.catalog()}  # type: ignore[union-attr]


# ----------------------------------------------------------------------
# Run
# ----------------------------------------------------------------------
@router.post("/runs")
async def create_run(request: Request, payload: RunStart) -> JSONResponse:
    services = _services(request)
    sid = session_id(request)
    byok_key, provider, model = _model_choice(request)
    record = await services.runs.create(
        sid,
        payload,
        byok_key=byok_key,
        provider=provider,
        model=model,
        request_id=getattr(request.state, "request_id", ""),
    )
    return JSONResponse(status_code=202, content=public_view(record))


@router.get("/runs/{run_id}")
async def get_run(request: Request, run_id: str) -> dict[str, Any]:
    record = _services(request).runs.get(run_id, session_id(request))
    return public_view(record)


@router.get("/runs/{run_id}/events")
async def stream_events(request: Request, run_id: str):
    services = _services(request)
    sid = session_id(request)
    record = services.runs.get(run_id, sid)  # 先做所有权校验，再开流

    after = 0
    last_event_id = request.headers.get("last-event-id") or request.query_params.get("after") or "0"
    try:
        after = max(0, int(last_event_id))
    except ValueError:
        after = 0

    async def gen():
        yield "retry: 2000\n\n"
        async for item in services.runs.events_since(record.id, sid, after):
            if item["type"] == "heartbeat":
                yield ": ping\n\n"
                continue
            data = json.dumps(item, ensure_ascii=False)
            head = f"id: {item['seq']}\nevent: {item['type']}\n"
            yield f"{head}data: {data}\n\n"

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.post("/runs/{run_id}/decisions")
async def decide(request: Request, run_id: str, payload: Decision) -> dict[str, Any]:
    services = _services(request)
    byok_key, provider, model = _model_choice(request)
    return await services.runs.decide(
        run_id, session_id(request), payload, byok_key=byok_key, provider=provider, model=model
    )


@router.post("/runs/{run_id}/cancel")
async def cancel_run(request: Request, run_id: str) -> dict[str, Any]:
    record = _services(request).runs.cancel(run_id, session_id(request))
    return public_view(record)


# ----------------------------------------------------------------------
# 导入
# ----------------------------------------------------------------------
@router.post("/imports")
async def create_import(request: Request, file: UploadFile | None = File(default=None)) -> dict[str, Any]:
    filename, data = await _read_upload(request, file)
    draft = await _services(request).imports.ingest(session_id(request), filename=filename, data=data)
    return _services(request).imports.public_view(draft)


@router.post("/imports/text")
async def create_text_import(request: Request, payload: ImportTextIn) -> dict[str, Any]:
    services = _services(request)
    draft = services.imports.ingest_text(session_id(request), payload.text, filename=payload.filename)
    return services.imports.public_view(draft)


@router.get("/imports/{import_id}")
async def get_import(request: Request, import_id: str) -> dict[str, Any]:
    services = _services(request)
    draft = services.imports.get(import_id, session_id(request))
    return services.imports.public_view(draft)


# ----------------------------------------------------------------------
# 岗位匹配
# ----------------------------------------------------------------------
@router.post("/jobs/match")
async def match_job(request: Request, payload: JobMatchIn) -> dict[str, Any]:
    document = validate_document(payload.document)
    report = await _services(request).jobs.match(
        target_job=payload.targetJob, document=document, city=payload.city, limit=payload.limit
    )
    return report.model_dump(mode="json")


@router.post("/jobs/jd")
async def match_jd(request: Request, payload: JdMatchIn) -> dict[str, Any]:
    """对用户粘贴的 JD 做逐条对照；不抓取招聘网站，不保存 JD。"""
    document = validate_document(payload.document)
    byok_key, provider, model = _model_choice(request)
    report = await _services(request).jobs.match_jd(
        target_job=payload.targetJob,
        role=payload.role,
        jd=payload.jd,
        document=document,
        city=payload.city,
        byok_key=byok_key,
        provider=provider,
        model=model,
    )
    return report.model_dump(mode="json")


# ----------------------------------------------------------------------
# 面试
# ----------------------------------------------------------------------
@router.post("/interviews")
async def start_interview(request: Request, payload: InterviewStartIn) -> dict[str, Any]:
    services = _services(request)
    role = (payload.role or payload.targetJob).strip()
    brief = InterviewBrief(
        company=payload.company,
        role=role,
        jd=payload.jd,
        highlights=payload.highlights,
    )
    if payload.resumeText.strip():
        # 粘贴文本：原样装进素材，不解析不猜字段
        document = document_from_text(payload.resumeText, target_job=role)
    elif payload.document:
        document = validate_document(payload.document)
    else:
        raise errors.contract_error("面试需要一份简历：先接当前简历，或粘贴一段经历")
    if not document.text_blocks():
        raise errors.contract_error("简历还是空的：先写一段经历再来面试")
    byok_key, provider, model = _model_choice(request)
    session, question = await services.interviews.create(
        session_id(request),
        document=document,
        target_job=role,
        brief=brief,
        topics=payload.topics,
        byok_key=byok_key,
        provider=provider,
        model=model,
    )
    return {"question": question, **services.interviews.public(session)}


@router.get("/interviews/{interview_id}")
async def get_interview(request: Request, interview_id: str) -> dict[str, Any]:
    services = _services(request)
    return services.interviews.public(services.interviews.get(session_id(request), interview_id))


@router.post("/interviews/{interview_id}/turns")
async def answer_interview(
    request: Request, interview_id: str, payload: InterviewAnswerIn
) -> dict[str, Any]:
    services = _services(request)
    byok_key, provider, model = _model_choice(request)
    return await services.interviews.answer(
        session_id(request),
        interview_id,
        turn_id=payload.turnId,
        text=payload.answer,
        byok_key=byok_key,
        provider=provider,
        model=model,
    )


@router.get("/interviews/{interview_id}/report")
async def interview_report(request: Request, interview_id: str) -> dict[str, Any]:
    services = _services(request)
    report = services.interviews.report(session_id(request), interview_id)
    return report.model_dump(mode="json")


@router.post("/interviews/{interview_id}/candidates")
async def interview_candidates(
    request: Request, interview_id: str, payload: InterviewCandidatesIn
) -> dict[str, Any]:
    """按当前简历重算「可补进简历」的候选；只读，不写简历。"""
    document = validate_document(payload.document)
    candidates = _services(request).interviews.candidates(
        session_id(request), interview_id, document
    )
    return {
        "candidates": candidates,
        "note": "候选来自你在本场面试里的原话；未确认、未生成提案之前不会改动简历。",
    }


@router.post("/interviews/{interview_id}/proposals")
async def interview_proposals(
    request: Request, interview_id: str, payload: InterviewProposalIn
) -> dict[str, Any]:
    """生成待确认的简历修改提案；应用仍走 /runs/{id}/decisions。"""
    document = validate_document(payload.document)
    return _services(request).interviews.propose(
        session_id(request),
        interview_id,
        document=document,
        items=payload.items,
        request_id=getattr(request.state, "request_id", ""),
    )


# ----------------------------------------------------------------------
# 记忆
# ----------------------------------------------------------------------
@router.get("/profile")
async def get_profile(request: Request) -> dict[str, Any]:
    return _services(request).profile.public(session_id(request))


@router.put("/profile")
async def sync_profile(request: Request, payload: ProfileSyncIn) -> dict[str, Any]:
    services = _services(request)
    services.profile.replace(session_id(request), [fact.model_dump(mode="json") for fact in payload.facts])
    return services.profile.public(session_id(request))


@router.delete("/session/data")
async def clear_session_data(request: Request) -> dict[str, bool]:
    await _services(request).clear_session(session_id(request))
    return {"cleared": True}


@router.post("/profile/extract")
async def extract_memory(request: Request, payload: MemoryExtractIn) -> dict[str, Any]:
    services = _services(request)
    byok_key, provider, model = _model_choice(request)
    candidates = await services.profile.extract(
        session_id(request), payload.text, category=payload.category,
        byok_key=byok_key, provider=provider, model=model
    )
    return {
        "candidates": [c.model_dump(mode="json") for c in candidates],
        "note": "候选需要你确认后才会保存；不确认就不会进入任何后续上下文。",
    }


@router.post("/profile/facts")
async def confirm_memory(request: Request, payload: MemoryConfirmIn) -> dict[str, Any]:
    services = _services(request)
    services.profile.confirm(session_id(request), payload.candidates)
    return services.profile.public(session_id(request))


@router.delete("/profile/facts/{fact_id}")
async def forget_memory(request: Request, fact_id: str) -> dict[str, Any]:
    services = _services(request)
    profile, plan = services.profile.forget(session_id(request), fact_id)
    return {**services.profile.public(session_id(request)), "plan": plan}


@router.post("/profile/forget-plan")
async def forget_plan(request: Request, payload: ForgetPlanIn) -> dict[str, Any]:
    return _services(request).profile.forget_plan(payload.scope, fact_id=payload.factId)


# ----------------------------------------------------------------------
# 演示辅助（只读、无副作用，便于排查环境）
# ----------------------------------------------------------------------
@router.get("/debug/limits")
async def debug_limits(request: Request) -> dict[str, Any]:
    services = _services(request)
    settings = services.container.settings
    sid = session_id(request)
    return {
        "clientIp": client_ip(request),
        "dailyTokens": settings.daily_token_budget,
        "budgetRemaining": services.container.budget.remaining(sid),
        "runStats": services.container.store.stats(),
        "modelProvider": settings.model_provider,
        "resume": new_document().summary(),
    }
