"""导入与改写的「说人话」诊断测试。

两条来自真实使用：
1. 导入 PDF 只弹一句「这份文件没能解析出可用文本」，页数超限、加密、扫描件
   三种情况长得一模一样，用户不知道下一步该裁剪、解密还是粘贴；
2. 让模型改写一段空内容（教育背景里只有学校名），界面报
   「模型返回了空文本（upstream_unavailable）」——把「这段是空的」说成「模型坏了」。
"""

from __future__ import annotations

from conftest import collect_events, wait_run

from jianmian.application.imports import parse_failure_message
from jianmian.ports.parser import ParseResult, DocumentBlock


# ------------------------------------------------------------------ 导入诊断
def _result(**kwargs) -> ParseResult:
    base = {"ok": False, "engine": "pypdf"}
    return ParseResult(**{**base, **kwargs})


def test_page_limit_failure_tells_the_real_page_count():
    message = parse_failure_message(_result(pageCount=22), max_pages=20)
    assert "22" in message and "20" in message
    assert "页" in message
    assert "解析不出可用文本" not in message


def test_encrypted_pdf_says_remove_the_password():
    message = parse_failure_message(_result(encrypted=True, pageCount=2), max_pages=20)
    assert "密码" in message or "加密" in message


def test_scanned_pdf_points_to_pasting_the_text():
    message = parse_failure_message(
        _result(pageCount=1, needsOcr=True, warnings=["文字层稀疏，可能是扫描件"]), max_pages=20
    )
    assert "扫描件" in message or "图片" in message
    assert "粘贴" in message


def test_unknown_failure_does_not_invent_a_reason():
    message = parse_failure_message(_result(pageCount=1), max_pages=20)
    assert "扫描件" not in message and "密码" not in message
    assert "解析" in message


# ------------------------------------------------------------------ 改写空字段
def _document_with_empty_course() -> dict:
    return {
        "id": "r-empty-edu",
        "revision": 0,
        "targetJob": "产品经理",
        "modules": [
            {"id": "m-basic", "type": "basic", "order": 0, "data": {"name": "张三"}},
            {
                "id": "m-edu",
                "type": "education",
                "order": 1,
                "data": {"school": "深圳技术大学", "major": "计算机科学与技术", "degree": "本科"},
            },
        ],
    }


def test_rewriting_an_empty_field_says_it_is_empty(client, csrf):
    """目标字段没有任何内容时，不该把模型回空当成「模型不可用」。"""
    run_id = client.post(
        "/api/runs",
        json={
            "instruction": "把「深圳技术大学」这一段写得更专业，突出我负责的部分和结果",
            "document": _document_with_empty_course(),
            "targetJob": "产品经理",
        },
        headers=csrf,
    ).json()["runId"]
    wait_run(client, run_id)
    events = collect_events(client, run_id)
    failed = [e["data"] for e in events if e["type"] == "run.failed"]
    assert failed, "这一步本来就该停下来，关键是怎么停"
    error = failed[-1]["error"]
    assert error["code"] == "empty_field", error
    assert "还没有内容" in error["message"], error["message"]
    # 顺带告诉用户：学校名属于硬事实，改不了
    assert "硬事实" in error["message"], error["message"]
    assert error["code"] != "upstream_unavailable", "不能把空字段说成模型故障"


def test_rewriting_a_filled_field_still_works(client, csrf):
    """别修好空字段那条，把正常的改写路径踩坏。"""
    document = {
        "id": "r-filled-proj",
        "revision": 0,
        "targetJob": "Python 后端开发",
        "modules": [
            {"id": "m-basic", "type": "basic", "order": 0, "data": {"name": "张三"}},
            {
                "id": "m-proj-1",
                "type": "project",
                "order": 1,
                "data": {
                    "proj_name": "选课系统",
                    "role": "后端",
                    "tech": "Flask",
                    "desc": "使用 Flask 实现选课功能，服务 300 名学生",
                },
            },
        ],
    }
    run_id = client.post(
        "/api/runs",
        json={
            "instruction": "把「选课系统」这段项目描述写得更专业",
            "document": document,
            "targetJob": "Python 后端开发",
        },
        headers=csrf,
    ).json()["runId"]
    wait_run(client, run_id)
    events = collect_events(client, run_id)
    assert not [e for e in events if e["type"] == "run.failed"], [
        e["data"] for e in events if e["type"] == "run.failed"
    ]
    proposals = [e["data"] for e in events if e["type"] == "proposal.ready"]
    assert proposals, "正常的改写应该产出提案"
    assert proposals[-1]["operations"], "提案里应当有可采纳的字段改写"


# ------------------------------------------------------------------ 真实上传
def _blank_pdf(pages: int) -> bytes:
    """生成一份没有任何文字层的 PDF（等价于扫描件/空白页）。"""
    import io

    from pypdf import PdfWriter

    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=595, height=842)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def test_upload_over_page_limit_names_the_limit(client, csrf, services):
    response = client.post(
        "/api/imports",
        files={"file": ("report.pdf", _blank_pdf(services.container.settings.max_pdf_pages + 1), "application/pdf")},
        headers=csrf,
    )
    assert response.status_code == 422
    message = response.json()["error"]["message"]
    assert str(services.container.settings.max_pdf_pages + 1) in message
    assert str(services.container.settings.max_pdf_pages) in message
    assert "页" in message


def test_upload_scanned_pdf_tells_the_user_to_paste(client, csrf):
    response = client.post(
        "/api/imports",
        files={"file": ("scan.pdf", _blank_pdf(1), "application/pdf")},
        headers=csrf,
    )
    assert response.status_code == 422
    message = response.json()["error"]["message"]
    assert "粘贴" in message, message
    assert "扫描件" in message or "图片" in message, message
