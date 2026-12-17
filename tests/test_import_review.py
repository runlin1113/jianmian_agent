"""Import review regressions: missing fields stay blank but keep their source text.

The scan-PDF fallback pastes text, turns it into candidates, and asks the user to
review each field. These tests pin the two failure modes found in review:
1. a sentence containing 「使用 …」 was mistaken for a tech-stack line and the
   project description came out empty;
2. candidate source blocks only covered the title line, so the reviewer could not
   see the text a field was derived from.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _draft(client, csrf, text: str) -> dict:
    response = client.post("/api/imports/text", json={"text": text}, headers=csrf)
    assert response.status_code == 200, response.text
    return response.json()


def test_project_description_with_usage_sentence_is_not_swallowed_by_tech(client, csrf):
    draft = _draft(client, csrf, "\n".join([
        "求职意向：AI 产品经理",
        "项目经历",
        "2026.04-2026.09 简面智能简历撰写平台",
        "负责产品设计、功能测试与提示词设计，使用 HTML、Cloudflare Pages 与 DeepSeek 完成开发和上线。",
        "2025.11-2025.12 生活管理软件",
        "负责产品设计和 AI 协作开发，设计核心模块并完成 Web 端部署。",
    ]))
    projects = [c for c in draft["candidates"] if c["moduleType"] == "project"]
    assert len(projects) == 2
    first, second = projects
    assert first["data"]["desc"].startswith("负责产品设计"), "含「使用」的正文必须留在描述里"
    assert first["data"]["tech"] == "", "正文里的「使用 HTML」不是技术栈键值行"
    assert "HTML" in first["data"]["desc"]
    assert second["data"]["desc"].startswith("负责产品设计和"), second["data"]["desc"]

    # 来源块要覆盖标题与正文，校对时能看到依据
    blocks = {block["id"]: block["text"] for block in draft["blocks"]}
    for project in projects:
        source = " ".join(blocks[block_id] for block_id in project["sourceBlockIds"] if block_id in blocks)
        assert project["data"]["desc"] in source
        assert project["data"]["proj_name"] in source


def test_explicit_tech_stack_label_is_still_extracted_and_kept_out_of_description(client, csrf):
    draft = _draft(client, csrf, "\n".join([
        "项目经历",
        "选课系统 2025.03-2025.06",
        "技术栈：Flask、SQLite",
        "负责选课接口开发并编写自动化测试。",
    ]))
    project = next(c for c in draft["candidates"] if c["moduleType"] == "project")
    assert project["data"]["tech"] == "Flask、SQLite"
    assert project["data"]["desc"] == "负责选课接口开发并编写自动化测试。"
    assert "技术栈" not in project["data"]["desc"]


def test_missing_fields_stay_blank_and_retain_source_for_manual_correction(client, csrf):
    draft = _draft(client, csrf, "\n".join([
        "项目经历",
        "课程表工具 2025.01-2025.02",
        "做了一个课表导出小工具，支持导出为表格文件。",
    ]))
    project = next(c for c in draft["candidates"] if c["moduleType"] == "project")
    # 原文没有写角色/技术栈：留空让用户补，不猜。
    assert project["data"]["role"] == ""
    assert project["data"]["tech"] == ""
    assert project["data"]["desc"]
    assert project["sourceBlockIds"], "字段遗漏时更要保留来源文字，用户才知道该补什么"
    blocks = {block["id"]: block["text"] for block in draft["blocks"]}
    source = " ".join(blocks[block_id] for block_id in project["sourceBlockIds"] if block_id in blocks)
    assert project["data"]["desc"] in source


def test_every_import_candidate_points_at_existing_source_blocks(client, csrf):
    draft = _draft(client, csrf, "\n".join([
        "林同学",
        "求职意向：Python 后端开发",
        "电话 13800138000 邮箱 lin@example.com",
        "https://github.com/example",
        "教育背景",
        "2023.09-2027.06 江城大学 计算机科学与技术 本科",
        "项目经历",
        "选课系统 2025.03-2025.06",
        "技术栈：Flask、SQLite",
        "负责课程选课接口开发并编写自动化测试。",
        "专业技能",
        "熟悉 Python、Flask 与 SQLite。",
    ]))
    block_ids = {block["id"] for block in draft["blocks"]}
    assert draft["candidates"]
    for candidate in draft["candidates"]:
        assert candidate["sourceBlockIds"], f"{candidate['moduleType']} 候选没有来源块"
        assert set(candidate["sourceBlockIds"]) <= block_ids
    basic = next(c for c in draft["candidates"] if c["moduleType"] == "basic")
    assert basic["data"]["github"] == "https://github.com/example"
    assert basic["sourceBlockIds"], "主页链接也要记录来源块"


def test_import_review_ui_edits_fields_shows_source_and_allows_rejection():
    source = (ROOT / "apps/web/js/imports.js").read_text(encoding="utf-8")
    # 每个字段都可编辑，且初始值真的显示出来（textarea 的 value 属性不会渲染内容）
    assert 'el("textarea", {class:"candidate-text"' in source
    assert "input.value = value" in source
    assert "candidate.data[key] = input.value" in source
    # 来源文字可见，且没有来源时明确说明而不是留空
    assert "来源文字：" in source
    assert "未记录来源文字，请对照原简历逐项核对" in source
    # 用 div 包候选卡，避免嵌套 label 点击输入框时误切换「是否合并」复选框
    assert 'el("div", { class: "candidate" }' in source
    assert 'el("label", { class: "candidate" }' not in source
    # 粘贴的原文要保留到用户校对/合并之后，不能在渲染候选时就被清掉
    assert source.count('this.els.manualText.value = ""') == 1
    clear_body = source[source.index("clear() {"):]
    assert 'this.els.manualText.value = ""' in clear_body
    # 取消勾选 = 拒绝这条候选
    assert "this.checked.delete(index)" in source
