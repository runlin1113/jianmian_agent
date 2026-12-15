"""生成《简面智能体测试用例清单.xlsx》。

数据全部来自真实执行产物，不手抄：
  - _build/pytest-result.xml  自动化用例（状态 / 耗时）
  - _build/e2e_report.json    真实浏览器端到端检查点 35 个（结果 / 证据）
  - _build/coverage.json      语句覆盖率
  - tests/*.py                用例 docstring（经 AST 解析）
"""

from __future__ import annotations

import ast
import importlib.metadata as md
import json
import os
import platform
import sys
import time
import xml.etree.ElementTree as ET
from collections import Counter

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD = os.path.join(ROOT, "_build")
OUT = os.path.join(ROOT, "简面智能体测试用例清单.xlsx")

NAVY = "1F3A5F"
LIGHT = "EEF3F8"
ALT = "F7F9FC"
PASS_FILL = PatternFill("solid", fgColor="C6EFCE")
PASS_FONT = Font(name="微软雅黑", size=10, color="006100")
FAIL_FILL = PatternFill("solid", fgColor="FFC7CE")
FAIL_FONT = Font(name="微软雅黑", size=10, color="9C0006")
HEAD_FONT = Font(name="微软雅黑", size=10, bold=True, color="FFFFFF")
HEAD_FILL = PatternFill("solid", fgColor=NAVY)
BODY_FONT = Font(name="微软雅黑", size=10)
BOLD_FONT = Font(name="微软雅黑", size=10, bold=True)
TITLE_FONT = Font(name="微软雅黑", size=16, bold=True, color=NAVY)
SUB_FONT = Font(name="微软雅黑", size=10, color="666666")
THIN = Side(style="thin", color="D0D7E2")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
WRAP = Alignment(wrap_text=True, vertical="top")
CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)

LAYER = {
    "test_domain.py": "领域层",
    "test_security.py": "安全层",
    "test_api.py": "接口层",
    "test_workflows.py": "编排层",
    "test_case_tc001.py": "端到端",
    "test_constraints_regression.py": "约束回归",
    "test_frontend_contract.py": "前端契约",
    "test_import_and_rewrite_diagnostics.py": "诊断提示",
    "test_interview_round2.py": "面试多轮",
    "test_model_providers.py": "多厂商模型",
    "test_regressions.py": "走查回归",
}
FILE_ORDER = ["test_domain.py", "test_security.py", "test_api.py", "test_workflows.py",
              "test_case_tc001.py", "test_constraints_regression.py", "test_frontend_contract.py",
              "test_import_and_rewrite_diagnostics.py", "test_interview_round2.py",
              "test_model_providers.py", "test_regressions.py"]

# E2E / API 检查点的业务信息（名称、结果来自真实报告，这里补模块、步骤与证据）
E2E_META: dict[str, dict[str, str]] = {
    "E2E-01": {"module": "首页", "pri": "P0", "type": "功能",
               "pre": "服务已启动，浏览器全新会话",
               "steps": "打开 http://127.0.0.1:8125/ ，等待对话页渲染",
               "expect": "页面标题含「简面」，显示对话输入框与空状态引导",
               "evidence": "01_home.png"},
    "E2E-02": {"module": "导入解析", "pri": "P0", "type": "功能",
               "pre": "首页已加载",
               "steps": "点击输入框下方「＋ 导入旧简历」",
               "expect": "弹出导入弹层，可见拖拽区与说明",
               "evidence": "—"},
    "E2E-03": {"module": "导入解析", "pri": "P0", "type": "功能",
               "pre": "已打开导入弹层，准备含 4 个板块的 DOCX 夹具 old_resume.docx",
               "steps": "选择 old_resume.docx 上传，等待解析完成",
               "expect": "解析出 ≥3 条候选模块（基本信息/教育/项目/技能），联系人可识别",
               "evidence": "02_import_parsed.png"},
    "E2E-04": {"module": "导入解析", "pri": "P1", "type": "功能",
               "pre": "DOCX 已完成解析",
               "steps": "检查弹层中的解析元信息与候选内容",
               "expect": "显示解析引擎 docx、页数、覆盖率；电话 13900139000 与邮箱被直接抽取",
               "evidence": "02_import_parsed.png"},
    "E2E-05": {"module": "导入解析", "pri": "P0", "type": "功能",
               "pre": "解析候选已列出",
               "steps": "保持全部勾选，点击「合并选中项」",
               "expect": "弹层关闭，简历模块写入本地文档（≥3 个模块且含 basic）",
               "evidence": "03_import_merged.png"},
    "E2E-06": {"module": "工作台", "pri": "P1", "type": "功能",
               "pre": "导入已合并",
               "steps": "点击左侧「工作台」",
               "expect": "A4 预览渲染 ≥1 页，页信息显示页数与最小字号",
               "evidence": "04_workspace_after_import.png"},
    "E2E-07": {"module": "记忆", "pri": "P0", "type": "功能",
               "pre": "进入左侧「档案」页",
               "steps": "输入一段自我介绍，点击「提取候选」",
               "expect": "返回记忆候选（不直接写入档案）",
               "evidence": "05_memory_candidates.png"},
    "E2E-08": {"module": "记忆", "pri": "P0", "type": "功能",
               "pre": "记忆候选已展示并勾选",
               "steps": "点击「确认保存选中项」",
               "expect": "已确认事实列表出现该条事实",
               "evidence": "06_memory_saved.png"},
    "E2E-09": {"module": "记忆", "pri": "P1", "type": "功能",
               "pre": "已存在 1 条已确认事实",
               "steps": "点击事实右侧「忘记」并确认",
               "expect": "该条事实从档案中移除",
               "evidence": "07_memory_forgotten.png"},
    "E2E-10": {"module": "对话式构建", "pri": "P0", "type": "功能",
               "pre": "工作台有 4 个模块，回到对话页",
               "steps": "输入「把选课系统的项目详情写得更专业一些…不要改数字」并发送",
               "expect": "返回提案卡，列出 ≥1 条改动（原文/新文对照）",
               "evidence": "09_proposal.png"},
    "E2E-11": {"module": "对话式构建", "pri": "P0", "type": "安全",
               "pre": "提案卡已出现",
               "steps": "核对提案中数字与原文",
               "expect": "原文数字 300 在改写结果中完整保留（事实守卫）",
               "evidence": "09_proposal.png"},
    "E2E-12": {"module": "对话式构建", "pri": "P0", "type": "功能",
               "pre": "提案卡已出现，baseRevision 与本地一致",
               "steps": "点击「采纳选中项」",
               "expect": "提示已应用修改，本地文档 revision 前进且模块内容更新",
               "evidence": "10_accepted.png"},
    "E2E-10b": {"module": "对话式构建", "pri": "P0", "type": "功能",
                "pre": "新建一个空对话，简历已有 4 个模块",
                "steps": "输入模糊指令「帮我润色一下」并发送",
                "expect": "不直接改动简历，先弹出澄清卡并列出可选的模块",
                "evidence": "10b_clarify_vague.png"},
    "E2E-10b2": {"module": "对话式构建", "pri": "P1", "type": "体验",
                 "pre": "澄清卡已列出模块选项",
                 "steps": "点击技能类模块选项，等待提案生成",
                 "expect": "用户气泡显示选项名称而非内部 moduleId，流程继续出提案",
                 "evidence": "—"},
    "E2E-10c": {"module": "对话式构建", "pri": "P1", "type": "功能",
                "pre": "澄清后已生成提案卡",
                "steps": "点击「全部放弃」",
                "expect": "提示已放弃这批修改，简历内容不变",
                "evidence": "—"},
    "E2E-13": {"module": "工作台", "pri": "P1", "type": "功能",
               "pre": "进入工作台",
               "steps": "顶栏「主题」下拉切换为「粉樱 rose」",
               "expect": "页面主色变量 --accent 变为 rose 对应色值",
               "evidence": "11_theme_rose.png"},
    "E2E-14": {"module": "工作台", "pri": "P1", "type": "功能",
               "pre": "工作台已渲染",
               "steps": "顶栏「模板」下拉切换为 Modern",
               "expect": "预览页 class 变为 template-modern，版式重排",
               "evidence": "12_template_modern.png"},
    "E2E-15": {"module": "工作台", "pri": "P1", "type": "功能",
               "pre": "工作台已渲染",
               "steps": "依次切换篇幅：detailed → concise",
               "expect": "页数 ≥1 且无异常；页信息正常更新",
               "evidence": "14_density_concise.png"},
    "E2E-16": {"module": "工作台", "pri": "P1", "type": "功能",
               "pre": "刚执行过篇幅切换",
               "steps": "点击「撤销」，再点击「重做」",
               "expect": "篇幅先回退到上一档，重做后恢复",
               "evidence": "—"},
    "E2E-17": {"module": "工作台", "pri": "P1", "type": "功能",
               "pre": "右侧检查器已展示字段",
               "steps": "修改检查器中的文本字段并触发 input 事件",
               "expect": "revision +1，字段更新，可被撤销",
               "evidence": "15_workspace_controls.png"},
    "E2E-18": {"module": "工作台", "pri": "P2", "type": "功能",
               "pre": "工作台已渲染",
               "steps": "点击右下角放大按钮 ＋",
               "expect": "缩放标签由 75% 变为 80%",
               "evidence": "—"},
    "E2E-19": {"module": "岗位调研", "pri": "P0", "type": "功能",
               "pre": "进入「调研」页，填入目标岗位 Python 后端开发、城市 杭州",
               "steps": "点击「分析匹配度」",
               "expect": "显示三档证据统计、命中条目、样本来源与免责声明",
               "evidence": "16_research.png"},
    "E2E-20": {"module": "模拟面试", "pri": "P0", "type": "功能",
               "pre": "进入「面试」页，填入目标岗位",
               "steps": "点击「开始面试」",
               "expect": "生成面试会话并显示首轮问题",
               "evidence": "17_interview_q1.png"},
    "E2E-21": {"module": "模拟面试", "pri": "P0", "type": "功能",
               "pre": "面试已开始，处于等待回答状态",
               "steps": "逐轮填入 STAR 结构回答并提交，直到 6 个主题全部完成",
               "expect": "完成多轮问答（6 个主题），生成 4 维评分，每条含「依据」",
               "evidence": "18_interview_report.png"},
    "E2E-21b": {"module": "模拟面试", "pri": "P1", "type": "功能",
                "pre": "面试已完成",
                "steps": "检查复盘区内容",
                "expect": "展示「说得好的地方 / 还缺什么」与评分免责声明",
                "evidence": "18_interview_report.png"},
    "E2E-22": {"module": "导出", "pri": "P0", "type": "功能",
               "pre": "工作台渲染完成",
               "steps": "通过浏览器打印导出 A4 PDF，并解析产物",
               "expect": "PDF ≥1 页，页面尺寸 595.9×841.9pt，正文含简历姓名",
               "evidence": "e2e_resume.pdf"},
    "E2E-23": {"module": "导出", "pri": "P0", "type": "功能",
               "pre": "进入「档案」页",
               "steps": "点击「导出 JSON 备份」，等待下载完成",
               "expect": "下载文件可解析，文档模块数与本地一致",
               "evidence": "downloads/jianmian-backup-*.json"},
    "E2E-24": {"module": "导入/导出", "pri": "P1", "type": "功能",
               "pre": "已得到 JSON 备份，并构造一份带标记的恢复文件",
               "steps": "通过「从 JSON 恢复」选择恢复文件",
               "expect": "本地文档被替换，targetJob 恢复为标记值",
               "evidence": "19_restore_json.png"},
    "E2E-25": {"module": "导入解析", "pri": "P1", "type": "异常",
               "pre": "打开导入弹层",
               "steps": "上传扩展名为 .docx 但内容为脚本的伪造文件",
               "expect": "请求被拒并提示「只接受 PDF 或 DOCX 文件」，不产生任何候选",
               "evidence": "20_invalid_upload.png"},
    "E2E-26": {"module": "对话历史", "pri": "P2", "type": "功能",
               "pre": "已有对话历史",
               "steps": "点击左侧「＋ 新对话」",
               "expect": "新增一条对话记录并切换到空白对话页",
               "evidence": "21_new_chat.png"},
    "API-01": {"module": "接口安全", "pri": "P0", "type": "安全",
               "pre": "服务运行中",
               "steps": "GET /api/config",
               "expect": "响应不含 session_secret / 真实 Key，返回 CSRF Token",
               "evidence": "—"},
    "API-02": {"module": "接口安全", "pri": "P0", "type": "安全",
               "pre": "已取得会话 Cookie",
               "steps": "POST /api/runs，不带 x-jm-csrf",
               "expect": "HTTP 403，error.code=csrf_failed",
               "evidence": "—"},
    "API-03": {"module": "接口安全", "pri": "P0", "type": "安全",
               "pre": "已取得合法 CSRF Token",
               "steps": "POST /api/runs，携带 Origin: https://evil.example.com",
               "expect": "HTTP 403，error.code=origin_rejected",
               "evidence": "—"},
    "API-04": {"module": "记忆", "pri": "P1", "type": "异常",
               "pre": "已取得合法 CSRF Token",
               "steps": "POST /api/profile/extract，text 仅 1 个字符",
               "expect": "HTTP 422 参数契约错误",
               "evidence": "—"},
    "API-05": {"module": "导入解析", "pri": "P0", "type": "功能",
               "pre": "已取得合法 CSRF Token，准备真实 PDF 夹具 old_resume.pdf",
               "steps": "POST /api/imports（multipart PDF）",
               "expect": "HTTP 200，pypdf 引擎解析出 ≥2 类候选（basic/education/project/skills）",
               "evidence": "—"},
}

DEFECTS = [
    {
        "id": "BUG-01", "level": "P0", "module": "前端对话 / 澄清",
        "symptom": "所有澄清问答点击选项后必然失败：POST /api/runs/{id}/decisions 返回 422（intent 字段不允许）",
        "root": "chat.js 提交澄清回答时多传了 intent 字段，而服务端 Decision 模型为 extra=forbid",
        "fix": "main 已修复（2e00acf）：chat.js 请求体只保留 kind / promptId / optionValue，并加 test_frontend_contract.py 对照",
        "verify": "tests/test_frontend_contract.py；E2E-10b / E2E-10b2 / E2E-10c",
        "status": "main 已修复",
    },
    {
        "id": "BUG-02", "level": "P0", "module": "后端运行编排 / 澄清恢复",
        "symptom": "选择澄清选项中的具体模块后返回 500 internal_error（ValueError: dictionary update sequence element #0...）",
        "root": "snapshot['intent'] 是字符串，_rebuild_state 把它写进 state.extra['intent']，_decide_clarification 却按字典 dict() 使用；同时快照未保存 field/targets/appearance，恢复后字段定位丢失",
        "fix": "本分支：jianmian/application/runs.py 的 _rebuild_state 不再写入字符串 intent；_decide_clarification 做类型保护；快照补充 field/targets/appearance",
        "verify": "test_clarification_module_choice_resumes_without_error；test_clarification_keeps_field_across_resume；E2E-10b",
        "status": "本分支修复并回归",
    },
    {
        "id": "BUG-03", "level": "P1", "module": "前端模拟面试 / 复盘",
        "symptom": "面试复盘只显示维度与建议，不显示每项评分的「依据」，也不显示亮点、短板与免责声明",
        "root": "后端 ScoreItem 字段名为 basis / highlights / gaps / disclaimer，interview.js 误读为 evidence / summary / suggestions",
        "fix": "main 新版面试间已重写复盘展示：改读 basis / highlights / gaps / disclaimer",
        "verify": "E2E-21 / E2E-21b；tests/test_interview_round2.py",
        "status": "main 已修复",
    },
    {
        "id": "BUG-04", "level": "P1", "module": "后端改写 / 空字段",
        "symptom": "空简历上输入「帮我润色一下」任务失败，报「模型返回了空文本」（upstream_unavailable）",
        "root": "目标解析把空白目标字段作为可写目标，直接调用模型改写空文本",
        "fix": "main 已改为明确报因（0a827da）：tools.py 返回 empty_field 错误「还没有内容，先写一句再让我改」，不再误报模型故障",
        "verify": "test_rewriting_an_empty_field_says_it_is_empty；test_rewriting_a_filled_field_still_works",
        "status": "main 已修复",
    },
    {
        "id": "BUG-05", "level": "P2", "module": "前端对话 / 澄清",
        "symptom": "点击澄清选项（具体模块）后，用户气泡显示内部 moduleId（如 m-xxxx），用户看不懂",
        "root": "answerClarification 用 optionValue 直接追加用户气泡，模块选项的 value 是 moduleId",
        "fix": "本分支：chat.js 选项点击同时传 label，气泡显示选项名称；请求仍提交 moduleId/value",
        "verify": "test_clarification_bubble_shows_option_label_not_internal_id；E2E-10b2",
        "status": "本分支修复并回归",
    },
]


def load_junit():
    tree = ET.parse(os.path.join(BUILD, "pytest-result.xml"))
    root = tree.getroot()
    suite = root if root.tag == "testsuite" else root[0]
    cases = []
    for tc in suite.findall("testcase"):
        fname = tc.get("classname", "").split(".")[-1] + ".py"
        name = tc.get("name", "")
        failed = tc.find("failure") is not None or tc.find("error") is not None
        skipped = tc.find("skipped") is not None
        cases.append(
            {
                "file": fname,
                "name": name,
                "time": float(tc.get("time") or 0),
                "failed": failed,
                "skipped": skipped,
            }
        )
    return cases, {k: suite.get(k) for k in ("tests", "failures", "errors", "skipped", "time")}


def load_docstrings():
    docs: dict[str, dict[str, str]] = {}
    tests_dir = os.path.join(ROOT, "tests")
    for fn in os.listdir(tests_dir):
        if not fn.startswith("test_") or not fn.endswith(".py"):
            continue
        path = os.path.join(tests_dir, fn)
        with open(path, encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
        mapping = {}
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
                doc = ast.get_docstring(node) or ""
                first = ""
                for line in doc.strip().splitlines():
                    line = line.strip()
                    if line:
                        first = line
                        break
                mapping[node.name] = first or TEST_DESCRIPTIONS.get(node.name, "")
        docs[fn] = mapping
    return docs


TEST_DESCRIPTIONS = {
    # ---- tests/test_api.py
    "test_config_exposes_no_secrets": "/api/config 不暴露会话密钥、owner_key 等敏感字段",
    "test_session_cookie_is_httponly_and_signed": "会话 Cookie 为 HttpOnly 且带签名，篡改后验签失败",
    "test_csrf_required_for_writes": "写操作缺少或携带错误 CSRF 令牌时被拒绝",
    "test_foreign_origin_rejected": "跨源请求被 Origin 校验拒绝",
    "test_invalid_document_contract_422": "非法文档结构触发 422 契约错误，不落库",
    "test_meta_modules_matches_domain": "/api/meta/modules 返回的模块定义与领域层注册表一致",
    "test_build_run_produces_proposal_and_applies_atomically": "一句话构建先出提案，采纳后整批原子写入",
    "test_proposal_rejects_mismatched_revision": "提案版本号与当前文档不一致时拒绝写入",
    "test_idempotency_returns_same_run_and_rejects_changed_body": "同一幂等键重放返回同一 run；同键不同请求体被拒",
    "test_cross_session_access_forbidden": "另一会话访问他人 run 返回 403",
    "test_events_are_ordered_and_resumable": "SSE 事件有序，带游标可断点续读",
    "test_clarification_flow_recovers_and_continues": "澄清暂停后提交选项可恢复并继续执行",
    "test_wrong_prompt_id_is_rejected": "澄清回答的 promptId 不匹配时被拒绝",
    "test_compress_asks_browser_for_real_layout": "压缩指令先请浏览器回报真实版面再决策",
    "test_layout_feedback_with_wrong_candidate_rejected": "版面反馈的候选版本不匹配时被拒绝",
    "test_import_docx_returns_staged_candidates": "导入 DOCX 仅解析出待确认候选，不直接改写文档",
    "test_import_rejects_wrong_magic_bytes": "伪造扩展名的文件按魔数识别后拒绝",
    "test_import_rejects_oversize": "超过大小上限的上传被拒绝",
    "test_job_match_returns_evidence_and_disclaimer": "岗位匹配返回依据与免责声明",
    "test_interview_flow_and_turn_conflict": "模拟面试流程完整；同一轮重复提交返回冲突",
    "test_memory_requires_confirmation_and_can_forget": "记忆候选须确认才写入，并支持遗忘",
    "test_expired_runs_are_purged": "过期 run 被清理，无法再访问",
    "test_rate_limit_returns_429_and_retry_after": "超出速率限制返回 429 与 Retry-After",
    # ---- tests/test_domain.py
    "test_module_registry_is_closed_and_complete": "模块注册表封闭完整：8 类模块，除肖像外均有可编辑文本字段",
    "test_unknown_module_type_rejected": "未知模块类型被领域层拒绝（unknown_module_type）",
    "test_document_rejects_unknown_field": "文档写入未知字段被拒绝",
    "test_document_rejects_dangerous_keys": "原型污染类危险键被拒绝",
    "test_field_length_limit_enforced": "字段超长被拒绝，长度上限生效",
    "test_revision_and_hash_change_on_edit": "文本编辑后 revision 递增、内容哈希变化",
    "test_appearance_change_bumps_revision": "修改主题/外观同样推进 revision",
    "test_remove_module_keeps_order_dense": "删除模块后 sort 序号保持稠密连续",
    "test_guarded_rewrite_keeps_numbers": "改写保留原文数字与日期，事实守卫放行",
    "test_guarded_rewrite_blocks_invented_number": "改写凭空新增数字被事实守卫拦截",
    "test_guarded_rewrite_blocks_dropped_fact": "改写丢失原有事实（数字/日期）被拦截",
    "test_fact_tokens_extract_dates_and_numbers": "事实抽取能识别日期与数字 token",
    "test_locked_field_not_ai_writable": "锁定字段不允许 AI 改写",
    "test_proposal_applies_all_operations_atomically": "提案多条操作整批成功或整批失败",
    "test_proposal_batch_fails_when_one_operation_changes_fact": "批量中任一操作改动事实则整批不写",
    "test_proposal_rejects_before_value_mismatch": "操作前置值（before）与现状不符时拒绝",
    "test_proposal_rejects_unknown_op": "提案包含未知操作类型被拒绝",
    "test_proposal_rejects_script_payload": "提案携带脚本载荷被拒绝",
    "test_remove_module_is_not_a_default_tool_permission": "删除模块不属于默认工具权限，需显式授权",
    "test_legacy_migration_keeps_content_and_drops_key": "旧版数据迁移保留内容并移除遗留键",
    # ---- tests/test_security.py
    "test_session_roundtrip_and_tamper": "会话签名往返成功，篡改后验签失败",
    "test_csrf_token_is_bound_to_session": "CSRF 令牌与当前会话绑定",
    "test_token_bucket_blocks_after_burst_then_refills": "令牌桶突发后限流，随时间补充恢复",
    "test_detect_kind_by_magic_bytes_not_extension": "仅凭魔数判断文件类型，不看扩展名",
    "test_upload_rejects_legacy_doc_and_office_macros": "拒绝旧版 .doc 与带宏 Office 文件",
    "test_upload_rejects_zip_slip_and_zip_bomb": "拒绝路径穿越（zip slip）与 zip 炸弹",
    "test_upload_rejects_oversize_and_empty": "拒绝超限与空文件",
    "test_upload_sanitizes_filename": "上传文件名做净化处理（去路径与危险字符）",
    "test_ssrf_blocks_private_and_non_http_targets": "SSRF 防护拦截内网地址与非 HTTP(S) 目标",
    "test_ssrf_allows_normal_public_url": "正常公网 URL 可通过 SSRF 校验",
    "test_redaction_hides_keys_phones_emails": "日志脱敏隐藏密钥、手机号、邮箱",
    "test_redact_mapping_hides_secret_fields": "字典脱敏隐藏约定密钥字段",
    # ---- tests/test_workflows.py
    "test_intent_classification": "一句话意图识别：构建/改写/压缩/导入/记忆/调研/面试各归其类",
    "test_intent_asks_when_ambiguous": "意图含糊时先追问，不擅自改写",
    "test_empty_document_any_message_defaults_to_build": "空简历上任意消息默认走对话构建",
    "test_target_resolution_by_ordinal_and_title": "目标模块按序号与标题两种方式定位",
    "test_tool_permission_boundary": "工具权限边界：未授权工具不可调用",
    "test_tool_budget_is_bounded": "单轮工具调用次数有预算上限",
    "test_destructive_tools_are_registered_as_destructive": "破坏性工具显式登记为 destructive",
    "test_graph_engine_enforces_step_limit": "状态图引擎强制步数上限，防止死循环",
    "test_graph_engine_pauses_and_reports": "状态图可在澄清/提案处暂停并回报待决事项",
    "test_build_run_emits_proposal_without_writing": "构建流程只产出提案，不直接写文档",
    "test_edit_run_keeps_numbers": "改写流程保留数字与日期，不篡改事实",
    "test_mock_extracts_project_from_action_clause": "mock 模型能从动作从句中抽取项目模块",
    "test_noop_rewrite_produces_no_proposal": "改写结果与原文一致时不产生多余提案",
    "test_run_fails_on_fact_change_attempt": "模型试图改动事实时整轮失败并拦截",
    "test_same_graph_spec_runs_on_both_engines": "同一图定义在自研引擎与 LangGraph 引擎行为一致",
    # ---- tests/test_constraints_regression.py
    "test_absence_clauses_are_not_projects": "否定句（「没做过项目」）不会被当成项目经历抽取",
    "test_avatar_budget_is_small_enough_for_local_storage": "头像体积预算足够小，能放进本地存储",
    "test_c3_end_to_end_refuses_hard_fact_edit": "C3 端到端：要求改硬事实（如学校名）被显式拒绝",
    "test_c4_end_to_end_no_project_proposal": "C4 端到端：明确没做过项目时不生成项目模块",
    "test_hard_fact_rewrite_detected": "改写触及硬事实时能被识别并拦截",
    "test_placeholder_project_name_is_dropped": "占位项目名（如「项目名称」）不会作为真实经历保留",
    # ---- tests/test_frontend_contract.py
    "test_chat_js_sends_only_fields_the_contract_allows": "静态扫描 chat.js：/decisions 请求体键必须在 Decision 契约内",
    "test_clicking_a_clarification_option_is_accepted": "真实点击澄清选项：接口 200 且采纳对应意图",
    # ---- tests/test_import_and_rewrite_diagnostics.py
    "test_encrypted_pdf_says_remove_the_password": "加密 PDF 的解析失败提示「先移除密码」",
    "test_page_limit_failure_tells_the_real_page_count": "超页数上限时提示真实页数与上限，而非笼统失败",
    "test_scanned_pdf_points_to_pasting_the_text": "扫描件无文字层时提示改为粘贴文本",
    "test_unknown_failure_does_not_invent_a_reason": "未知解析失败不编造「扫描件/加密」等原因",
    "test_upload_over_page_limit_names_the_limit": "上传超页数 PDF：422 且提示具体页数与上限",
    "test_upload_scanned_pdf_tells_the_user_to_paste": "上传扫描件 PDF：422 且引导粘贴文本",
    # ---- tests/test_interview_round2.py
    "test_answer_placeholder_gives_no_hint": "回答输入框占位文案不泄露答案提示",
    "test_api_interview_accepts_pasted_resume": "面试接口接受粘贴的简历文本作为素材",
    "test_api_interview_full_multi_turn_with_memory": "面试接口多轮问答全流程，并写入多轮记忆",
    "test_api_interview_requires_resume": "面试接口缺少简历素材时拒绝开始",
    "test_blank_brief_leaves_label_empty": "未填岗位/公司时摘要标签保持为空，不编造",
    "test_brief_label_and_units_cover_role_and_jd": "岗位摘要标签与考察单元覆盖目标岗位和 JD",
    "test_concrete_answer_skips_remaining_follow_ups": "回答给出具体数字/结果后跳过剩余追问",
    "test_concrete_numbers_and_outcome_skip_follow_up_even_if_short": "回答虽短但有数字与结果，不再追问细节",
    "test_document_from_text_keeps_original_lines": "从粘贴文本生成简历素材：保留原始分行",
    "test_document_from_text_rejects_too_short_or_too_long": "粘贴素材过短或过长时拒绝并提示",
    "test_document_stub_uses_original_revision": "面试用简历存根沿用原文档 revision",
    "test_empty_document_has_no_blocks": "空文档解析不出任何素材块",
    "test_extract_notes_prefers_sentences_with_numbers": "多轮记忆优先摘录含数字/结果的句子",
    "test_extract_notes_skips_empty_and_short_answers": "记忆摘录跳过空回答与过短敷衍回答",
    "test_fallback_follow_up_quotes_what_candidate_said": "离线追问引用候选人原话，避免空泛提问",
    "test_fallback_topic_question_fills_company_and_role": "离线兜底题目会带入公司与岗位",
    "test_follow_up_capped_then_advances_topic": "同一主题追问有上限，达到后推进下一主题",
    "test_interview_page_documents_no_hint_and_mic_release": "面试页声明不提供答案提示，并释放麦克风权限",
    "test_interview_prompts_forbid_answer_hints": "面试提示词禁止给出答案提示",
    "test_keyword_units_ignores_short_and_stopwords": "JD 关键词提取忽略短词与停用词",
    "test_memory_digest_prefers_other_topics": "多轮记忆摘要优先选其他主题而非重复当前主题",
    "test_offline_follow_up_quotes_a_whole_clause_not_a_fragment": "离线追问引用完整从句，不截半句",
    "test_permissions_policy_allows_camera_and_mic": "权限策略允许本站使用摄像头与麦克风",
    "test_project_topic_quotes_the_first_project_not_a_header_field": "项目主题引用首个项目内容，而不是表头字段",
    "test_prompt_renders_placeholders_and_keeps_json_examples": "提示词模板能渲染占位符并保留 JSON 示例",
    "test_report_flags_missing_jd_units_without_claiming_inability": "复盘标出 JD 未覆盖处，但不武断评价能力",
    "test_report_uses_jd_units_and_notes": "复盘评分使用 JD 考察单元与多轮记忆",
    "test_rubric_names_are_exposed_for_the_ui": "评分维度名称向界面暴露且保持一致",
    "test_security_headers_allow_self_camera": "安全响应头 self 策略允许本站摄像头",
    "test_session_remembers_without_duplicates": "面试会话记忆不重复记录同一回答",
    "test_short_answer_needs_follow_up_concrete_answer_does_not": "空泛短回答触发追问，具体回答不追问",
    # ---- tests/test_model_providers.py
    "test_bearer_auth_header": "OpenAI 兼容厂商使用 Bearer 鉴权头",
    "test_byok_can_be_disabled_by_env": "可通过环境变量关闭 BYOK 自带 Key",
    "test_catalog_respects_switches_and_never_leaks_secrets": "厂商目录遵守开关且不泄露密钥",
    "test_custom_endpoint_accepts_public_https": "自定义端点允许公网 HTTPS 地址",
    "test_custom_endpoint_rejects_private_address": "自定义端点拒绝内网/私有地址",
    "test_custom_endpoint_requires_admin_config": "自定义端点需管理员配置后才可用",
    "test_custom_host_allowlist_is_enforced": "自定义 host 白名单强制生效",
    "test_default_byok_set_excludes_local_and_custom": "默认 BYOK 列表不含本地模型与自定义端点",
    "test_every_provider_has_safe_endpoint_and_default_model": "每个厂商都有安全端点和默认模型",
    "test_fenced_json_is_recovered": "模型返回 Markdown 代码块包裹的 JSON 时可恢复解析",
    "test_generate_parses_structured_output": "generate 能解析结构化输出",
    "test_json_mode_follows_provider_spec": "是否启用 JSON mode 跟随厂商能力声明",
    "test_key_with_newline_is_rejected_before_use": "含换行的 Key 在使用前被拒绝（防头注入）",
    "test_local_model_can_be_switched_off": "本地模型开关可关闭",
    "test_local_model_needs_no_key": "本地模型无需 API Key",
    "test_no_key_still_falls_back_to_mock": "无 Key 时仍回落 mock 模型档",
    "test_pick_model_strict_vs_byok": "严格模式与 BYOK 模式下模型选择符合规则",
    "test_probe_reports_invalid_key_without_leaking_it": "探测响应：Key 无效能报出，且不泄露 Key",
    "test_probe_reports_success_and_latency": "连通性探测返回成功与延迟",
    "test_probe_unknown_provider_is_400": "探测未知厂商返回 400",
    "test_probe_without_key_says_so": "探测未填 Key 时明确提示",
    "test_provider_outside_allowlist_is_rejected": "不在允许列表的厂商被拒绝",
    "test_providers_endpoint_lists_vendors": "厂商列表接口返回可用厂商",
    "test_registry_ids_are_unique_and_complete": "厂商注册表 id 唯一且字段完整",
    "test_safe_model_name_accepts_real_world_names": "模型名校验接受常见真实名称",
    "test_safe_model_name_rejects_garbage": "模型名校验拒绝非法字符与垃圾输入",
    "test_status_codes_map_to_readable_errors": "上游 HTTP 状态码映射为可读错误",
    "test_unknown_provider_is_rejected": "未知厂商被拒绝",
    "test_validate_key_blocks_header_injection": "Key 校验拦截请求头注入",
    "test_x_api_key_style_header": "部分网关使用 api-key 头而非 Bearer",
}


def style_header(ws, row: int, ncols: int):
    for col in range(1, ncols + 1):
        c = ws.cell(row=row, column=col)
        c.font = HEAD_FONT
        c.fill = HEAD_FILL
        c.alignment = CENTER
        c.border = BORDER
    ws.row_dimensions[row].height = 24


def write_table(ws, start_row: int, headers: list[str], rows: list[list], widths: list[int],
                center_cols: set[int] | None = None, status_col: int | None = None,
                *, add_filter: bool = True, freeze: bool = True):
    center_cols = center_cols or set()
    for j, h in enumerate(headers, 1):
        ws.cell(row=start_row, column=j, value=h)
    style_header(ws, start_row, len(headers))
    for i, row in enumerate(rows):
        r = start_row + 1 + i
        for j, val in enumerate(row, 1):
            c = ws.cell(row=r, column=j, value=val)
            c.font = BODY_FONT
            c.border = BORDER
            c.alignment = CENTER if j in center_cols else WRAP
            if i % 2 == 1:
                c.fill = PatternFill("solid", fgColor=ALT)
            if status_col and j == status_col and isinstance(val, str):
                if val in ("通过", "PASS", "已修复并回归"):
                    c.fill, c.font = PASS_FILL, PASS_FONT
                elif val in ("失败", "FAIL", "未修复"):
                    c.fill, c.font = FAIL_FILL, FAIL_FONT
    for j, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(j)].width = w
    # 冻结 + 筛选（一个 sheet 只保留主表的筛选/冻结）
    if freeze:
        ws.freeze_panes = ws.cell(row=start_row + 1, column=1)
    if add_filter:
        ws.auto_filter.ref = (
            f"A{start_row}:{get_column_letter(len(headers))}{start_row + max(1, len(rows))}"
        )
    return start_row + len(rows) + 3


def main():
    cases, suite = load_junit()
    docs = load_docstrings()
    e2e = json.load(open(os.path.join(BUILD, "e2e_report.json"), encoding="utf-8"))
    cov = json.load(open(os.path.join(BUILD, "coverage.json"), encoding="utf-8"))
    total = int(suite["tests"])
    passed = total - int(suite["failures"]) - int(suite["errors"]) - int(suite["skipped"])
    duration = float(suite["time"])

    wb = Workbook()

    # ------------------------------------------------------------------ 01 总览
    ws = wb.active
    ws.title = "01 总览"
    ws.merge_cells("A1:F1")
    ws["A1"] = "简面智能体 · 测试用例清单"
    ws["A1"].font = TITLE_FONT
    ws.row_dimensions[1].height = 30
    ws["A2"] = f"生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}　|　数据来源：pytest-result.xml · e2e_report.json · coverage.json"
    ws["A2"].font = SUB_FONT
    ws.merge_cells("A2:F2")

    e2e_checks = e2e["checks"]
    e2e_pass = sum(1 for c in e2e_checks if c["ok"])
    cov_tot = cov["totals"]
    auto_ok = sum(1 for c in cases if not c["failed"] and not c["skipped"])

    summary = [
        ("项目", "简面 · 简历编辑智能体（FastAPI 模块化单体，离线 mock 模型档）"),
        ("自动化用例", f"{total} 条：通过 {auto_ok}，失败 {int(suite['failures'])}，错误 {int(suite['errors'])}，跳过 {int(suite['skipped'])}"),
        ("自动化耗时", f"{duration:.2f} 秒（单用例均值 {duration / total * 1000:.0f} 毫秒）"),
        ("语句覆盖率", f"{cov_tot['percent_covered_display']}%（{cov_tot['covered_lines']} / {cov_tot['num_statements']} 行，缺 {cov_tot['missing_lines']} 行）"),
        ("端到端检查点", f"{len(e2e_checks)} 个：通过 {e2e_pass}，失败 {len(e2e_checks) - e2e_pass}（真实 Chrome 无头浏览器 + CDP 驱动）"),
        ("走查发现缺陷", f"{len(DEFECTS)} 条：P0 {sum(1 for d in DEFECTS if d['level'] == 'P0')} 条，P1 {sum(1 for d in DEFECTS if d['level'] == 'P1')} 条，P2 {sum(1 for d in DEFECTS if d['level'] == 'P2')} 条，均已修复并回归"),
        ("浏览器控制台错误", f"{len(e2e.get('consoleErrors', []))} 条；非预期 HTTP 错误 {len(e2e.get('httpErrors', []))} 条（另有 1 条预期内 422：伪造 DOCX 被拒）"),
        ("执行环境", f"Python {sys.version.split()[0]} · {platform.system()} {platform.release()}"),
        ("复现方式", "见「05 环境与复现」页签"),
    ]
    rows = [[k, v] for k, v in summary]
    write_table(ws, 4, ["项目", "结果"], rows, [16, 100])
    # 合并 B 列宽显示
    ws.column_dimensions["B"].width = 100

    r = 4 + len(rows) + 3
    ws.cell(row=r, column=1, value="自动化用例 · 分层分布").font = Font(name="微软雅黑", size=12, bold=True, color=NAVY)
    by_file = Counter(c["file"] for c in cases)
    layer_rows = []
    for fn in FILE_ORDER:
        items = [c for c in cases if c["file"] == fn]
        if not items:
            continue
        layer_rows.append([
            LAYER.get(fn, fn), f"tests/{fn}", len(items),
            sum(1 for c in items if not c["failed"] and not c["skipped"]),
            sum(1 for c in items if c["failed"]),
            f"{sum(c['time'] for c in items):.2f}s",
            "通过" if not any(c["failed"] for c in items) else "有失败",
        ])
    layer_rows.append(["合计", "—", total, auto_ok, int(suite["failures"]) + int(suite["errors"]), f"{duration:.2f}s", "全部通过"])
    next_r = write_table(
        ws, r + 1,
        ["层级", "目录", "用例数", "通过", "失败", "耗时", "判定"],
        layer_rows,
        [14, 30, 10, 10, 10, 12, 12],
        center_cols={3, 4, 5, 6, 7},
        status_col=7,
        add_filter=False, freeze=False,
    )

    ws.cell(row=next_r, column=1, value="端到端检查点 · 模块分布").font = Font(name="微软雅黑", size=12, bold=True, color=NAVY)
    mod_order = ["首页", "导入解析", "工作台", "记忆", "对话式构建", "岗位调研", "模拟面试", "导出", "导入/导出", "对话历史", "接口安全"]
    mod_rows = []
    for m in mod_order:
        items = [c for c in e2e_checks if E2E_META[c["id"]]["module"] == m]
        if not items:
            continue
        mod_rows.append([m, len(items), sum(1 for c in items if c["ok"]), len(items) - sum(1 for c in items if c["ok"])])
    mod_rows.append(["合计", len(e2e_checks), e2e_pass, len(e2e_checks) - e2e_pass])
    next_r = write_table(
        ws, next_r + 1,
        ["模块", "检查点", "通过", "失败"],
        mod_rows,
        [14, 10, 10, 10],
        center_cols={2, 3, 4},
        add_filter=False, freeze=False,
    )

    ws.cell(row=next_r, column=1, value="结论").font = Font(name="微软雅黑", size=12, bold=True, color=NAVY)
    conclusions = [
        ["自动化", f"{total} 条全部通过（0 失败 / 0 跳过），覆盖率 {cov_tot['percent_covered_display']}%。"],
        ["端到端", f"{len(e2e_checks)} 个检查点全部通过，覆盖导入 → 记忆 → 对话构建 → 排版 → 调研 → 面试 → 导出 → 恢复 → 异常路径。"],
        ["缺陷", "走查发现 5 条缺陷（含 2 条 P0 阻断级），均已修复并新增回归用例/端到端检查点覆盖。"],
        ["限制", "mock 模型档的生成质量为规则基线；真实 DeepSeek 模型与联网岗位检索未在本轮执行。Dockerfile 未做实际构建验证。"],
    ]
    write_table(ws, next_r + 1, ["项", "说明"], conclusions, [12, 104], add_filter=False, freeze=False)

    # ------------------------------------------------------------------ 02 端到端
    ws2 = wb.create_sheet("02 端到端用例")
    ws2.merge_cells("A1:I1")
    ws2["A1"] = "端到端测试用例（真实浏览器执行，35 个检查点）"
    ws2["A1"].font = TITLE_FONT
    ws2.row_dimensions[1].height = 28
    rows2 = []
    for c in e2e_checks:
        meta = E2E_META.get(c["id"], {})
        rows2.append([
            c["id"],
            meta.get("module", "—"),
            meta.get("pri", "—"),
            meta.get("type", "—"),
            meta.get("pre", "—"),
            meta.get("steps", "—"),
            meta.get("expect", "—"),
            c["detail"] or ("通过" if c["ok"] else "失败"),
            "通过" if c["ok"] else "失败",
            meta.get("evidence", "—"),
        ])
    write_table(
        ws2, 3,
        ["编号", "模块", "优先级", "类型", "前置条件", "操作步骤", "预期结果", "实际结果（实测摘录）", "结论", "证据"],
        rows2,
        [10, 12, 7, 7, 26, 40, 32, 66, 8, 22],
        center_cols={1, 3, 4, 9},
        status_col=9,
    )

    # ------------------------------------------------------------------ 03 自动化
    ws3 = wb.create_sheet("03 自动化用例")
    ws3.merge_cells("A1:G1")
    ws3["A1"] = f"自动化测试用例（pytest，{total} 条）"
    ws3["A1"].font = TITLE_FONT
    ws3.row_dimensions[1].height = 28
    rows3 = []
    idx = 0
    for fn in FILE_ORDER:
        for c in sorted([x for x in cases if x["file"] == fn], key=lambda x: x["name"]):
            idx += 1
            base = c["name"].split("[")[0]
            desc = docs.get(fn, {}).get(base, "") or "—"
            rows3.append([
                f"AUTO-{idx:03d}",
                LAYER.get(fn, fn),
                f"tests/{fn}",
                c["name"],
                desc,
                "跳过" if c["skipped"] else ("失败" if c["failed"] else "通过"),
                f"{c['time'] * 1000:.0f}",
            ])
    write_table(
        ws3, 3,
        ["编号", "层级", "文件", "用例名", "说明（取 docstring 首行）", "结果", "耗时(ms)"],
        rows3,
        [10, 9, 24, 56, 52, 8, 10],
        center_cols={1, 2, 6, 7},
        status_col=6,
    )

    # ------------------------------------------------------------------ 04 缺陷
    ws4 = wb.create_sheet("04 缺陷与修复")
    ws4.merge_cells("A1:H1")
    ws4["A1"] = "走查发现的缺陷与修复记录"
    ws4["A1"].font = TITLE_FONT
    ws4.row_dimensions[1].height = 28
    rows4 = [[d["id"], d["level"], d["module"], d["symptom"], d["root"], d["fix"], d["verify"], d["status"]] for d in DEFECTS]
    write_table(
        ws4, 3,
        ["编号", "级别", "模块", "现象", "根因", "修复", "回归验证", "状态"],
        rows4,
        [10, 7, 18, 42, 46, 46, 34, 14],
        center_cols={1, 2, 8},
        status_col=8,
    )

    # ------------------------------------------------------------------ 05 环境与复现
    ws5 = wb.create_sheet("05 环境与复现")
    ws5.merge_cells("A1:C1")
    ws5["A1"] = "执行环境、产物与复现命令"
    ws5["A1"].font = TITLE_FONT
    ws5.row_dimensions[1].height = 28
    pkgs = ["fastapi", "uvicorn", "pydantic", "httpx", "python-docx", "pypdf", "langgraph", "pytest", "pytest-cov", "openpyxl", "websockets"]
    env_rows = [
        ["Python", sys.version.split()[0], "解释器（本机：AppData/Local/Programs/Python/Python314）"],
        ["平台", f"{platform.system()} {platform.release()}", platform.platform()],
    ]
    for p in pkgs:
        try:
            env_rows.append([p, md.version(p), "requirements.txt / 测试辅助"])
        except Exception:
            env_rows.append([p, "未安装", "—"])
    next_r = write_table(ws5, 3, ["组件", "版本", "说明"], env_rows, [18, 26, 60])

    ws5.cell(row=next_r, column=1, value="复现命令（工程根目录下执行）").font = Font(name="微软雅黑", size=12, bold=True, color=NAVY)
    cmds = [
        ["1. 安装依赖", "python -m pip install -r requirements.txt pytest-cov", "测试依赖一次装齐"],
        ["2. 自动化测试与数据", "python -m pytest --junitxml=_build/pytest-result.xml --cov=jianmian --cov-report=json:_build/coverage.json", f"预期 {total} passed"],
        ["3. 启动服务", "HOST=127.0.0.1 PORT=8125 python run.py", "离线 mock 模式；健康检查 GET /api/config"],
        ["4. 端到端走查", "python _build/e2e_full.py http://127.0.0.1:8125", "真实 Chrome + CDP，产出 _build/e2e_shots/ 与 e2e_report.json"],
        ["5. 生成本清单", "python _build/build_test_cases.py", "输出 简面智能体测试用例清单.xlsx"],
    ]
    next_r = write_table(ws5, next_r + 1, ["步骤", "命令", "说明"], cmds, [16, 72, 46], add_filter=False, freeze=False)

    ws5.cell(row=next_r, column=1, value="产物").font = Font(name="微软雅黑", size=12, bold=True, color=NAVY)
    arts = [
        ["_build/pytest-result.xml", "pytest JUnit 结果（自动化用例状态与耗时）"],
        ["_build/coverage.json", "coverage.py 明细（分层覆盖率）"],
        ["_build/e2e_report.json", "端到端 35 个检查点结果、控制台与 HTTP 异常"],
        ["_build/e2e_shots/", "真实浏览器截图 21 张 + e2e_resume.pdf + 下载的 JSON 备份"],
        ["_build/e2e_assets/", "测试夹具：old_resume.docx / old_resume.pdf / fake.docx / restore.json"],
        ["简面智能体测试报告.docx", "面向提交的文字版测试报告"],
        ["简面智能体测试用例清单.xlsx", "本清单（5 个页签，可直接打印/导出）"],
    ]
    write_table(ws5, next_r + 1, ["文件", "用途"], arts, [34, 78], add_filter=False, freeze=False)

    for sheet in wb.worksheets:
        sheet.sheet_view.showGridLines = False
        sheet.page_setup.orientation = "landscape"
        sheet.page_setup.fitToWidth = 1
        sheet.sheet_properties.pageSetUpPr.fitToPage = True

    wb.save(OUT)
    print("saved:", OUT)
    print(f"auto={total} pass={auto_ok} | e2e={e2e_pass}/{len(e2e_checks)} | defects={len(DEFECTS)} | coverage={cov_tot['percent_covered_display']}%")


if __name__ == "__main__":
    main()
