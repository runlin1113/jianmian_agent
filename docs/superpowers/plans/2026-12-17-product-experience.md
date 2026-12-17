# 产品体验迭代实施计划

按负责人提出的 11 项验收要求迭代现有模块，保留模块化单体、原生 ES Modules、本地优先数据和用户确认式提案流程。

## 分批任务

- [x] 模型：默认 DeepSeek 配置；服务端密钥仅由环境变量读取；预算/并发限制继续生效；无密钥时明确失败，不回退 mock。
  - 实现与测试：`config.py` 默认 `deepseek`，`JIANMIAN_MODEL_PROVIDER=mock` 仅显式启用；无 `JIANMIAN_OWNER_KEY` 返回 503 `model_unavailable`。真实供应商调用待部署方轮换新密钥后复验（见下）。
- [x] 智能体：回答语言自然，能从白名单工具中自主选择；保持结构化契约、事实校验和工具权限限制。
  - 覆盖：`tests/test_natural_language_tools.py`（11 种口语路由、工具白名单、三轮自然 query、越界/注入暂停、事实守卫拦截新增数字）。
- [x] 简历导入：用用户提供的 PDF 验证解析到候选并可人工校正、确认；扫描件明确提示手动路径。
  - 验收结论：用户提供的 PDF 为扫描件（无文本层），本机无 OCR，接口如实返回 `422 parse_failed` + `manual_text_fallback`，不假装识别成功。替代路径：手动粘贴 → 候选编辑/取消勾选 → 确认合并（浏览器验收与 `tests/test_import_review.py` 覆盖）。三轮 query 闭环素材为对该 PDF 的人工识别转录（测试内注明），不声称为 OCR 或真实模型结果。
- [x] 档案：增加面向填写者的分类和说明，兼容旧记忆类型与备份。
  - `MEMORY_KINDS` 12 类；模型返回非法 kind 或非列表结构时回落 `fact`，不 500（`tests/test_api.py::test_profile_extract_survives_malformed_model_output`）。
- [x] 历史/调研：增加会话搜索、单条删除、官方就业市场入口。
- [x] 面试：要求可用简历，基于最近轮次与简历追问；全屏面试间仅保留面试核心交互。
  - 显式选择素材（用当前简历 / 导入 / 粘贴）；提示词 `interview_question/v3`、`interview_followup/v3`；模型错误不静默降级，仅显式 mock 档走规则兜底（`tests/test_interview_experience.py`）。
- [x] 首页/引导：强化品牌识别，增加可跳过、可减少动效的新手引导。
  - 5 步引导、Esc 关闭、Tab 焦点循环、焦点恢复、`prefers-reduced-motion` 降级；390px 移动端适配已浏览器验收。
- [x] 验收（本地可完成部分）：模块回归、浏览器桌面/移动验收；使用提供的真实 PDF 的人工识别转录运行 3 轮隔离 query → 提案 → 采纳闭环（mock adapter 仅作稳定 workflow 测试替身）。
- [ ] 验收（真实 DeepSeek 供应商）：**未验收**。对话中曾暴露的密钥视为不可信，未复制、未写入任何文件或日志；需部署方在 DeepSeek 控制台轮换后，通过安全环境变量 `JIANMIAN_OWNER_KEY` 注入新密钥，再执行 `tests/test_resume_query_acceptance.py` 同款三轮闭环与面试流程复验。

## 运行说明（本次改动相关）

- 本地预览（默认真实供应商，需先在环境中安全设置 `JIANMIAN_OWNER_KEY`）：
  `python run.py`（或 `uvicorn jianmian.api.app:create_app --factory`）。
- 离线开发/测试档（显式启用 mock，不代表真实模型）：
  `JIANMIAN_MODEL_PROVIDER=mock python run.py`（Windows PowerShell：`$env:JIANMIAN_MODEL_PROVIDER="mock"; python run.py`）。
- 自动化验收：
  - `python -m pytest -q`
  - `npm test`
  - `node --check apps/web/js/*.js`
  - `python -m compileall -q jianmian`
  - `python -m ruff check <本次改动文件>`
  - PDF 接口验收：`python scripts/accept_resume_pdf.py "<用户 PDF 路径>"`
  - 浏览器验收（先以 mock 档在 8766 端口起服务）：`JIANMIAN_BASE_URL=http://127.0.0.1:8766 python scripts/browser_smoke.py`
- 密钥：`.env.example`、README、运行手册仅含占位符 `sk-...`；真实密钥只通过环境变量注入，不写入仓库。

## 安全与数据边界

用户提供的简历仅作为测试数据，正文与个人信息不进入日志和报告。对话中暴露的密钥不写入项目；部署方应轮换并通过 `JIANMIAN_OWNER_KEY` 注入新密钥。
