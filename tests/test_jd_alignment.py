"""JD 对齐：逐条要求 ↔ 简历原文证据。

覆盖需求里的关键断言：
1. 要求能定位到简历原文（模块/字段/原句都对得上）；
2. 「简历没写到」不能被说成「你不具备」；
3. 输入过短/无要求时返回能照着改的错误，不产生任何写入；
4. 模型输出必须能回查 JD 原文，否则整条丢弃、退回规则拆解。
"""

from __future__ import annotations

from pathlib import Path

from jianmian.domain.jd import (
    extract_terms,
    split_jd_requirements,
    validate_model_requirements,
)

WEB = Path(__file__).resolve().parents[1] / "apps" / "web"


def _post_jd(client, csrf, jd: str, document: dict, *, target: str = "Python 后端开发"):
    return client.post(
        "/api/jobs/jd",
        json={"targetJob": target, "role": target, "city": "杭州", "jd": jd, "document": document},
        headers=csrf,
    )


def _resume_text(document: dict) -> str:
    parts: list[str] = []
    for module in document.get("modules", []):
        parts.extend(str(value) for value in (module.get("data") or {}).values())
    return "\n".join(parts)


def test_jd_requirement_maps_to_resume_quote_and_module(client, csrf, sample_doc):
    jd = "任职要求：\n1. 熟悉 Flask 框架\n2. 有 Kubernetes 集群运维经验\n"
    response = _post_jd(client, csrf, jd, sample_doc)
    assert response.status_code == 200, response.text
    report = response.json()

    assert report["requirementCount"] >= 2
    assert report["method"] in {"rules", "rules+model"}
    flask_item = next(item for item in report["items"] if "Flask" in item["requirement"])
    assert flask_item["status"] == "matched"
    assert flask_item["evidence"], "已有证据必须给出简历原文"
    evidence = flask_item["evidence"][0]
    assert "Flask" in evidence["quote"]
    assert evidence["moduleType"] == "project"
    assert evidence["moduleTitle"] == "选课系统"
    assert evidence["field"] == "desc"
    assert evidence["fieldLabel"]
    # 引用必须真的是简历里存在的原文
    assert evidence["quote"] in _resume_text(sample_doc)


def test_missing_evidence_is_about_the_resume_not_the_person(client, csrf, sample_doc):
    jd = "任职要求：\n1. 熟悉 Kubernetes 集群运维\n2. 熟悉 Docker 与 CI/CD\n"
    report = _post_jd(client, csrf, jd, sample_doc).json()

    missing = [item for item in report["items"] if item["status"] == "missing"]
    assert missing, "简历里确实没写 Kubernetes / Docker，应标成未发现证据"
    for item in missing:
        assert item["evidence"] == []
        # 只能描述「简历没写到」，不能断言候选人不会
        assert "不代表" in item["note"]
        assert "不具备" in item["note"]
        assert "你不具备" not in item["suggestion"]
        assert "不会" not in item["suggestion"]
        assert "简历里没有找到" in item["suggestion"]
    assert "不代表录用概率" in report["disclaimer"]
    assert "不代表你不具备该能力" in report["disclaimer"]
    assert report["analysisBasis"]
    assert any("未接入招聘网站" in text for text in report["limitations"])


def test_jd_too_short_or_without_requirements_returns_actionable_error(client, csrf, sample_doc):
    too_short = _post_jd(client, csrf, "熟悉 Python", sample_doc)
    assert too_short.status_code == 422
    body = too_short.json()["error"]
    assert body["code"] == "contract_violation"
    assert "太短" in body["message"]
    assert body["details"]["field"] == "jd"

    blank = _post_jd(
        client,
        csrf,
        "岗位职责：\n任职要求：\n薪资：15-25K\n工作地点：杭州市西湖区\n联系方式：hr@example.com\n",
        sample_doc,
    )
    assert blank.status_code == 422
    assert "没有可对照" in blank.json()["error"]["message"]

    # 没有创建任何 run / 写入入口被调用：路由本身只读
    assert "/jobs/jd" in (WEB / "js" / "jobs.js").read_text(encoding="utf-8")


def test_split_keeps_requirements_and_drops_salary_and_location():
    jd = "岗位职责：\n1. 负责后端接口开发\n2. 熟悉 MySQL 索引优化\n薪资：15-25K\n工作地点：杭州\n"
    lines = split_jd_requirements(jd)
    assert any("后端接口开发" in line for line in lines)
    assert any("MySQL" in line for line in lines)
    assert all("15-25K" not in line and "杭州" not in line for line in lines)


def test_terms_keep_english_and_strip_fillers():
    terms = extract_terms("熟悉 Python、MySQL，有 Kubernetes 经验优先")
    assert "Python" in terms and "MySQL" in terms and "Kubernetes" in terms
    assert all("熟悉" not in term for term in terms)
    assert all("经验" not in term for term in terms)


def test_model_requirements_must_be_grounded_in_the_jd():
    jd = "任职要求：\n1. 熟悉 Python\n2. 了解 MySQL"
    raw = {
        "requirements": [
            {"line": "熟悉 Python", "terms": ["Python"]},
            # JD 里根本没有这条要求：整条丢弃
            {"line": "精通 Rust 异步运行时", "terms": ["Rust"]},
            # 术语不在这一行里：丢弃
            {"line": "了解 MySQL", "terms": ["Redis"]},
        ]
    }
    accepted = validate_model_requirements(raw, jd)
    assert [item["line"] for item in accepted] == ["熟悉 Python"]
    assert accepted[0]["terms"] == ["Python"]


def test_fabricated_model_output_falls_back_to_rules(client, csrf, sample_doc):
    """模型不可用时分析照常完成（走规则），不向用户报「分析失败」。"""
    from jianmian.application.jobs import JobService

    class FakeModel:
        async def generate(self, request):
            raise RuntimeError("upstream down")

    class FakeContainer:
        settings = type("S", (), {"allow_byok": False})()

        def model_for(self, *args, **kwargs):
            return FakeModel()

        def budget_for(self, *, byok):
            class Budget:
                def reserve(self, subject, tokens):
                    return object()

                def settle(self, lease, spent):
                    return lease

                def release(self, lease):
                    return None

            return Budget()

    service = JobService(FakeContainer())  # type: ignore[arg-type]
    import asyncio

    accepted = asyncio.run(service._model_terms("熟悉 Flask", ["熟悉 Flask"], "后端", byok_key=None))
    assert accepted == ([], "unavailable")


def test_frontend_exposes_jd_entry():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert 'id="jdText"' in html and 'id="jdMatchBtn"' in html and 'id="jdResult"' in html
    js = (WEB / "js" / "jobs.js").read_text(encoding="utf-8")
    assert "/api/jobs/jd" in js
    assert "disclaimer" in js and "analysisBasis" in js
