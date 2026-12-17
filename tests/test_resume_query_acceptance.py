"""Three isolated query→proposal→confirmed-resume acceptance iterations.

The source facts below are manually transcribed from the supplied image-only PDF
(the PDF itself has no extractable text layer and this project has no OCR engine),
so this exercises the "扫描件的人工识别替代路径" rather than OCR. The test prints
no resume content and uses the explicit deterministic mock adapter only as a
stable workflow test double; it is not a real-provider quality evaluation.
"""
from __future__ import annotations

import copy
import re

from conftest import wait_run

# 人工转录的素材（扫描件替代路径）；测试不打印其中内容。
SOURCE_TEXT = "\n".join([
    "求职意向：AI 产品经理",
    "教育背景",
    "2023.09-2027.06 深圳技术大学 人工智能 本科",
    "项目经历",
    "2026.04-2026.09 简面智能简历撰写平台",
    "负责产品设计、功能测试与提示词设计，使用 HTML、Cloudflare Pages 与 DeepSeek 完成开发和上线。",
    "2025.11-2025.12 WE LIVING 游戏化生活管理软件",
    "负责产品设计和 AI 协作开发，设计核心模块并完成 Web 端部署。",
    "个人技能",
    "熟悉提示词工程、多轮需求拆解、项目设计与用户画像分析。",
])

_MODULE_FIELDS = {
    "basic": {"name", "phone", "email", "job", "github"},
    "education": {"school", "major", "degree", "time", "course"},
    "project": {"proj_name", "role", "time", "tech", "desc"},
    "internship": {"company", "position", "time", "desc"},
    "skills": {"skills"},
    "honor": {"honor_name", "time", "level"},
    "summary": {"eval"},
}

_FACT_RE = re.compile(r"(?:19|20)\d{2}(?:[.\-/]\d{1,2})?|\d+(?:\.\d+)?%?|[A-Za-z][A-Za-z0-9.+#-]*")


def _facts(text: str) -> set[str]:
    """数字、日期与英文专名：改写不得增删。"""
    return set(_FACT_RE.findall(text or ""))


def _review_and_confirm(imported: dict, empty_doc: dict) -> tuple[dict, dict[str, dict]]:
    """模拟用户在暂存区逐条审阅：核对来源、补全遗漏字段，再确认合并。"""
    draft = imported
    blocks = {block["id"]: block["text"] for block in draft["blocks"]}
    document = copy.deepcopy(empty_doc)
    document["targetJob"] = "AI 产品经理"
    document["modules"] = []
    by_type: dict[str, dict] = {}

    for index, candidate in enumerate(draft["candidates"]):
        module_type = candidate["moduleType"]
        fields = _MODULE_FIELDS.get(module_type)
        if fields is None:
            continue
        # 每个候选都必须能校对：有可编辑字段，也有可回看的来源文字。
        assert candidate["data"], f"候选缺少可编辑字段：{module_type}"
        source = " ".join(blocks[block_id] for block_id in candidate.get("sourceBlockIds", []))
        assert source.strip(), f"候选没有来源文字，用户无法校对：{module_type}"

        data = {key: value for key, value in candidate["data"].items() if key in fields}
        if module_type == "project":
            # 回归：含「使用 …」的正文曾被误判为技术栈，导致 desc 为空。
            assert str(data.get("desc", "")).strip(), "项目描述必须从来源块识别，不能留空"
            assert data["desc"].strip() in source, "项目描述必须来自来源文字，而不是猜出来的"
        if not any(str(value).strip() for value in data.values()):
            continue
        if module_type == "basic" and any(m["type"] == "basic" for m in document["modules"]):
            continue
        module = {"id": f"accepted-{index}", "type": module_type, "order": index, "data": data}
        document["modules"].append(module)
        by_type.setdefault(module_type, module)

    projects = [m for m in document["modules"] if m["type"] == "project"]
    assert len(projects) == 2, f"应识别出两个项目：{[m['type'] for m in document['modules']]}"
    assert all(m["data"].get("desc", "").strip() for m in projects)
    return document, {"first": projects[0], "second": projects[1]}


def test_three_queries_turn_supplied_resume_facts_into_confirmed_resume(client, csrf, empty_doc):
    imported = client.post("/api/imports/text", json={"text": SOURCE_TEXT}, headers=csrf)
    assert imported.status_code == 200
    assert imported.json()["candidates"], "提供的简历素材应进入用户可审阅的导入候选"
    document, projects = _review_and_confirm(imported.json(), empty_doc)

    queries = [
        ("把第一个项目详情写得更专业，保留所有事实", "first", "second"),
        ("把第二个项目详情改得更简洁，保留所有事实", "second", "first"),
        ("把第一个项目详情润色得更清晰，保留所有事实", "first", "second"),
    ]
    completed = 0
    for query, target_key, other_key in queries:
        target = projects[target_key]
        other = projects[other_key]
        before_doc = copy.deepcopy(document)
        before_desc = target["data"]["desc"]
        other_desc = other["data"]["desc"]

        started = client.post("/api/runs", json={
            "instruction": query,
            "document": before_doc,
            "targetJob": "AI 产品经理",
        }, headers=csrf)
        assert started.status_code == 202
        run_id = started.json()["runId"]
        snapshot = wait_run(client, run_id)

        # 真实契约：有可审阅提案时为 awaiting_user；ready 只代表没有可改之处。
        assert snapshot["status"] == "awaiting_user", {
            "status": snapshot.get("status"),
            "intent": snapshot.get("intent"),
            "subIntent": snapshot.get("subIntent"),
            "warningKinds": [w.get("kind") for w in snapshot.get("warnings") or []],
            "steps": snapshot.get("steps"),
        }
        proposal = snapshot.get("proposal") or {}
        operations = proposal.get("operations") or []
        assert operations, "query 必须产出可审阅的简历修改提案，而不是空跑"
        assert proposal["baseRevision"] == before_doc["revision"]
        assert len(operations) == 1 and operations[0]["field"] == "desc"
        assert operations[0]["moduleId"] == target["id"], "指令指向的项目必须被准确命中"
        assert operations[0]["after"].strip() != before_desc.strip(), "提案必须真的改了表达"
        assert _facts(operations[0]["after"]) <= _facts(before_desc), "改写不能新增事实（数字/日期/专名）"
        assert _facts(before_desc) <= _facts(operations[0]["after"]), "改写不能丢失事实（数字/日期/专名）"

        # 采纳前简历不变
        assert document["revision"] == before_doc["revision"]

        decision = client.post(f"/api/runs/{run_id}/decisions", json={
            "kind": "proposal", "action": "accept", "document": before_doc,
        }, headers=csrf)
        assert decision.status_code == 200
        accepted = decision.json()
        assert accepted["applied"] is True
        next_document = accepted["document"]
        assert next_document["revision"] == before_doc["revision"] + 1
        next_modules = {m["id"]: m for m in next_document["modules"]}
        assert next_modules[target["id"]]["data"]["desc"] == operations[0]["after"]
        assert next_modules[other["id"]]["data"]["desc"] == other_desc, "没点名的模块不能被顺手改动"
        assert set(next_modules) == {m["id"] for m in before_doc["modules"]}, "提案不能增删模块"

        document = next_document
        projects[target_key] = next_modules[target["id"]]
        completed += 1

    assert completed == 3
    assert document["revision"] == 3
    final_descs = {m["id"]: m["data"]["desc"] for m in document["modules"] if m["type"] == "project"}
    assert len(set(final_descs.values())) == 2
