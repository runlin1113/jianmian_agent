"""Small versioned JD evidence corpus; live mode requires an explicit supplier key."""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from jianmian.application.container import build_container
from jianmian.application.jobs import JobService
from jianmian.config import Settings
from jianmian.domain.resume import ResumeDocument

CASES = [
    {"id":"positive-and-negative", "jd":"岗位要求：熟悉 Python 开发；熟悉 MySQL 数据库。",
     "resume":"我使用 Python 开发后端服务，没有使用过 MySQL。", "expected":{"Python":"matched","MySQL":"missing"}},
    {"id":"future-is-not-experience", "jd":"岗位要求：有 JavaScript 开发经验，并能独立完成相关开发工作。",
     "resume":"我计划学习 JavaScript，目前还没有相关项目经验。", "expected":{"JavaScript":"missing"}},
    {"id":"token-boundary", "jd":"岗位要求：熟悉 Java 开发，并能独立完成相关开发工作。",
     "resume":"我使用 JavaScript 构建网页交互。", "expected":{"Java":"missing"}},
]


def document(text: str) -> ResumeDocument:
    return ResumeDocument.model_validate({"id":"evaluation-fixture","modules":[
        {"id":"project","type":"project","order":1,"data":{"proj_name":"固定评测样例","desc":text}}]})


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--real-model", action="store_true", help="明确调用环境配置的真实模型供应商")
    parser.add_argument("--output", type=Path, help="写入 JSON 报告路径")
    args = parser.parse_args()
    settings = Settings()
    if args.real_model and (settings.model_provider == "mock" or not settings.owner_key):
        parser.error("--real-model 需要 JIANMIAN_MODEL_PROVIDER 设为真实供应商并配置 JIANMIAN_OWNER_KEY")
    container = build_container(settings)
    jobs = JobService(container)
    rows = []
    passed = 0
    for case in CASES:
        report = await jobs.match_jd(target_job="固定评测岗位", jd=case["jd"], document=document(case["resume"]))
        actual = {term: next((item.status for item in report.items if term in item.terms), "not_found")
                  for term in case["expected"]}
        ok = actual == case["expected"]
        passed += int(ok)
        rows.append({"id":case["id"],"pass":ok,"expected":case["expected"],"actual":actual,
                     "method":report.method,"requirementCount":report.requirementCount})
    result = {"mode":"real-model" if args.real_model else "offline-rules",
              "cases":len(rows),"passed":passed,"results":rows,
              "warning":"固定小样本仅检查回归，不代表模型质量、招聘公平性或统计显著性。"}
    encoded = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(encoded + "\n", encoding="utf-8")
    print(encoded)
    return 0 if passed == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
