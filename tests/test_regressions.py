"""回归测试：完整走查中发现并修复的缺陷。

每个用例都对应一个真实故障场景，修复前会失败（422 / 500 / 错误改写 / 误报失败）。
"""

from __future__ import annotations

from conftest import wait_run


def _clarification_with_modules(client, csrf, doc, instruction="帮我润色一下"):
    response = client.post("/api/runs", json={"instruction": instruction, "document": doc}, headers=csrf)
    assert response.status_code == 202
    run_id = response.json()["runId"]
    snapshot = wait_run(client, run_id)
    pending = snapshot.get("pending") or {}
    assert pending.get("kind") == "clarification", snapshot
    options = [o for o in pending.get("options") or [] if o.get("moduleId")]
    assert options, "应当给出可选的模块列表"
    return run_id, pending, options


def test_clarification_module_choice_resumes_without_error(client, csrf, sample_doc):
    """选择澄清选项里的具体模块后，应从 edit_dispatch 继续并出针对该模块的提案。"""
    run_id, pending, options = _clarification_with_modules(client, csrf, sample_doc)
    target = next(o for o in options if o["moduleId"] == "m-proj-1")
    resumed = client.post(
        f"/api/runs/{run_id}/decisions",
        json={"kind": "clarification", "promptId": pending["promptId"], "optionValue": target["moduleId"]},
        headers=csrf,
    )
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["status"] == "running"
    snapshot = wait_run(client, run_id)
    assert snapshot["status"] in {"awaiting_user", "ready"}, snapshot
    assert snapshot["error"] is None
    ops = (snapshot.get("proposal") or {}).get("operations") or []
    assert all(op.get("moduleId") == "m-proj-1" for op in ops)


def test_clarification_keeps_field_across_resume(client, csrf, sample_doc):
    """澄清前的字段定位不能丢：选项目名称后应走硬事实保护，而不是误改项目详情。"""
    run_id, pending, options = _clarification_with_modules(client, csrf, sample_doc, "把项目名称改一下")
    target = next(o for o in options if o["moduleId"] == "m-proj-1")
    resumed = client.post(
        f"/api/runs/{run_id}/decisions",
        json={"kind": "clarification", "promptId": pending["promptId"], "optionValue": target["moduleId"]},
        headers=csrf,
    )
    assert resumed.status_code == 200, resumed.text
    snapshot = wait_run(client, run_id)
    assert snapshot["status"] == "awaiting_user", snapshot
    pending2 = snapshot.get("pending") or {}
    assert pending2.get("kind") == "clarification"
    assert "硬事实" in pending2.get("question", "")
    assert not (snapshot.get("proposal") or {}).get("operations")


def test_reject_proposal_without_document_marks_not_applied(client, csrf, sample_doc):
    """放弃提案只需 action=reject，不要求前端回传整份文档。"""
    response = client.post(
        "/api/runs",
        json={"instruction": "把选课系统的项目详情写得更专业", "document": sample_doc},
        headers=csrf,
    )
    run_id = response.json()["runId"]
    snapshot = wait_run(client, run_id)
    assert snapshot["status"] == "awaiting_user", snapshot
    assert (snapshot.get("proposal") or {}).get("operations")
    result = client.post(
        f"/api/runs/{run_id}/decisions",
        json={"kind": "proposal", "action": "reject"},
        headers=csrf,
    )
    assert result.status_code == 200, result.text
    assert result.json()["applied"] is False


def test_blank_field_rewrite_returns_message_not_failure(client, csrf, empty_doc):
    """空简历上说「帮我润色一下」：没有可改写的原文时应如实说明，而不是报模型错误。"""
    response = client.post(
        "/api/runs", json={"instruction": "帮我润色一下", "document": empty_doc}, headers=csrf
    )
    run_id = response.json()["runId"]
    snapshot = wait_run(client, run_id)
    assert snapshot["status"] == "ready", snapshot
    assert snapshot["error"] is None
    assert "空" in snapshot["message"]
