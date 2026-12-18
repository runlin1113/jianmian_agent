# 简面 · 简历编辑智能体（课程 Demo）

把「自然语言 → 可编辑简历」做成一条**可控、可审计、可回退**的链路：
AI 只产出**提案**，是否写入由你确认；数字与日期这类硬事实，AI 就算想改也改不动。

- 后端：FastAPI 模块化单体 + 自研有界状态图（附 LangGraph 同构适配器）
- 前端：原生 DOM 的 14 个 ES 模块（零构建、零 npm），A4 真实分页与打印；对话是主页，工作台只管编辑
- 模型：默认接入 DeepSeek；部署端配置 `JIANMIAN_OWNER_KEY`，或在「个人设置」里临时使用**自己的 Key**接 12 家厂商；无密钥时明确提示，不会静默使用 mock
  （DeepSeek / Kimi / 智谱 / 通义千问 / 硅基流动 / 火山方舟 / 百川 / OpenAI / OpenRouter / Groq / Mistral / 本地 Ollama）
- 测试：277 个用例通过（1 跳过），`pytest` 全绿（含端到端主链路 TC-001、约束回归、多厂商接入 `test_model_providers.py`、走查回归 `test_regressions.py`、JD 对齐与面试回写、导入校对 `test_import_review.py`、自然语言工具 `test_natural_language_tools.py`、面试体验 `test_interview_experience.py`、三轮 query 闭环 `test_resume_query_acceptance.py`）；真实浏览器端到端 35 个检查点见 `_build/e2e_full.py`

> 产品展示页（含真实界面截图）：[`site/index.html`](site/index.html) · 完整产品文档：[`docs/产品介绍.md`](docs/产品介绍.md)
> 在线体验版（免下载，内置示例模型 Mock）：<https://jianmian-demo.app.workbuddy.host/?sharecode=2GHVMGEXVI>

---

## 1. 现在能做什么

| 能力 | 入口 | 你能看到的行为 |
|---|---|---|
| 对话生成初稿 | 主页对话框 | 说一段素材 → 生成 3~8 个模块提案；素材缺信息时**先问**，不编造数字 |
| 局部改写 | 「把选课系统的详情写得更专业」 | 按标题/序号定位到唯一模块；只改表达，`300 名学生` 原样保留 |
| 逐项采纳 | 提案卡片 | 每项可勾选，服务端按选中项**整批原子应用**；失败整批不写 |
| 导入旧简历 | 对话框「＋ 导入旧简历」 | PDF/DOCX → 拆成模块候选（带把握度与来源块）→ 你勾选后才合并 |
| 扫描件导入 | 导入弹窗中的手动文字入口 | 可在本机 OCR 或 PDF 阅读器复制文字后粘贴，仍经候选校对再合并；应用不把私人简历发往 OCR 服务 |
| 压到一页 | 「帮我压缩到一页」 | 浏览器真实排版后回传页数/溢出像素 → 服务端据此再压缩或让你选 |
| 岗位调研 | 左栏「调研」 | **粘贴一份 JD 逐条对照**：每条要求给三档状态、简历原文证据、所属模块/字段与补充建议；也可只对照本地课程样本 |
| 模拟面试 | 左栏「面试」 | 简历素材（当前简历或粘贴）→ 公司/岗位/JD/我的特点 → 视频通话式多轮追问（**不给作答提示**，跨轮回引你说过的话）→ 五维可解释复盘 → 把复盘里补充的经历生成**简历修改提案**（逐项确认才写入） |
| 记忆 | 左栏「档案」 | 候选 → 确认 → 可更正 → 可遗忘（三种删除语义分别解释） |
| 档案分类 | 左栏「档案」 | 基本信息、教育、项目、实习实践、校园团队、技能证书、个人成长与求职偏好；旧备份类型保持可读取 |
| 本地优先 | 始终 | 简历主数据只在浏览器 localStorage；服务端**没有**简历库，只有 run 工作副本 |

预览是**真的 A4**（794×1123px，96dpi），不是等比截图：见 `apps/web/js/preview.js` 的分页算法。

### 三条路径怎么走（以及边界在哪）

**1. 粘贴 JD 做逐条对照。** 左栏「调研」→ 把「岗位职责 / 任职要求」按行贴进去（20–4000 字）→
选填目标岗位与城市 →「对照这份 JD」。每条要求给出：三档状态（已有证据 / 部分相关 / 未发现证据）、
简历里的原文证据（带模块、字段、模块标题）、一条可执行的补充建议。

- **只描述这份 JD 和当前简历文本**，报告里写明不代表录用概率、也不代表市场普遍要求；
- 「未发现证据」的文案统一是「简历里没有写到」，并说明这不等于你不具备；
- 模型只参与把一行要求拆成更准的术语，且每条要求都必须能在 JD 原文定位、术语必须出现在那一行里，
  否则整条丢弃并退回规则拆解；不联网、不抓招聘网站、不建职位库；
- JD 里如果只有薪资/地点/联系方式，会返回 422 并告诉你「没有可对照的具体要求」，不会硬凑几条。

**2. 面试复盘 → 简历修改提案。** 面试结束后，复盘下方出现「把面试里的细节补回简历」：
候选全部是你本场的原话，标注第几轮、对应哪个模块/字段；你可以勾选、改措辞、选目标字段，
然后**先生成提案**，再在提案里逐项采纳或放弃。

- 不选目标字段的候选只作素材，不会生成写入提案；
- 生成提案不写简历；采纳仍走 `POST /api/runs/{id}/decisions`，版本/哈希/到期/事实守卫/原子应用一个不少；
- 面试里说了简历里没有的数字或日期 → `fact_guard_failed`，提示你先改措辞或在工作台手动补充；
- 提案生成后你又改了简历 → 409，必须重新生成，不会覆盖较新的编辑。

**3. 查看评价依据。** 复盘每个维度都会给：分数（或「证据不足」）、评分标准、来自第 N 轮回答的原句、
低置信标记、下一场可试的建议。技术维度只在技术岗出现；非技术岗不会因为 JD 里写了「数据分析」
就被技术词汇指标扣分。量表完全由规则计算，模型不参与打分，因此每一分都能回查。

数据边界：JD 文本只存浏览器 localStorage（刷新不丢），随请求发给服务端做本次计算、不落库、不进日志；
只有拆词时才把 JD 文本发给模型（不含简历正文）；面试回答只存在服务端进程内（1 小时 TTL），
回写提案挂在临时 run 上（默认 30 分钟有效，进程重启即失效）。

### 界面取向：对话是主页，工作台只管编辑

界面分三层，各管一件事，不互相兼职：

| 层 | 位置 | 只负责 |
|---|---|---|
| 任务与历史 | 最左固定栏 | 面试 / 调研 / 工作台 / 档案四个入口、对话历史、个人设置 |
| 对话 | 主页 | 说一句话 → 看提案 → 逐项采纳 → 得到一份简历 |
| 工作台 | 「工作台」 | 改排版、改字段、调主题；不做面试、不做档案、不做岗位分析 |

主页以产品品牌、求职定位和有节制的入场动效建立辨识度，同时保留清楚的输入焦点。输入框右侧的发送键是一个描边圆形箭头，
不用蓝色实心块：那一点蓝留给真正需要被看见的地方（焦点环、选中态）。

一句话说完之后，助手出提案；采纳完，对话里落一张**简历卡**（段数 / 页数 / 版本号），
点它进工作台。工作台右侧面板底部是「让智能体修改」——原设计里那块 AI 润色，
现在直接把这句话带回对话，改完再回到提案里逐项确认。这条环线可以走任意多轮：

```
对话 → 提案 → 采纳 → 简历卡 → 工作台（手改 / 让智能体改）→ 回到对话 → …
```

颜色上把两套色**刻意分开**：`--brand` 是界面自己的蓝（固定），`--accent` 是简历主题色
（换主题只影响文档，不会把整个界面染成另一种颜色）。

首次进入会显示可跳过的新手引导，说明经历输入、简历导入和提案确认；偏好减少动态效果的用户可正常使用。

---

## 2. 快速开始

### Windows 桌面版（免安装）

产品站提供单文件绿色版下载：[`site/assets/download/Jianmian-windows-x64.exe`](site/assets/download/Jianmian-windows-x64.exe)（约 33 MB，Windows 10/11 x64，SHA-256 见同目录 `SHA256.txt`）。
双击后启动器 `scripts/desktop.py` 会在 `127.0.0.1` 的空闲端口起本地服务，并用 Edge / Chrome 的 `--app` 模式打开无地址栏独立窗口；数据（预算库、岗位库、日志、浏览器缓存）保存在 `%LOCALAPPDATA%\Jianmian`。
自带 Key 仍在「个人设置」里填（仅存页面内存），也可接本机 Ollama。重新打包与验证步骤见 [`docs/桌面端打包说明.md`](docs/桌面端打包说明.md)。

### 从源码启动

```bash
python -m pip install --require-hashes -r requirements.lock.txt
python run.py                 # → http://127.0.0.1:8000/
```

默认模型供应商为 DeepSeek。部署者可通过环境变量 `JIANMIAN_OWNER_KEY` 配置服务端密钥（变量清单见 `.env.example`，真实密钥只放安全环境变量，不要提交到仓库；如果密钥曾出现在聊天或日志里，请先轮换再用新密钥启动）；开发者可在 PowerShell 启动前设置该变量。个人设置里的自带 Key 仅保存在当前页面内存中。模型调用沿用每会话每日 60,000 token、全站每日 200,000 token 的服务端预算。离线 mock 只用于开发和自动化测试，必须显式设置 `JIANMIAN_MODEL_PROVIDER=mock`，页面会标记为测试模式。

首次打开会出现 5 步可跳过的新手引导（经历输入、导入核对、提案确认、模拟面试、岗位对齐），支持 Esc 关闭和键盘焦点循环；偏好减少动态效果的用户可正常使用。配置真实模型密钥后，主页提供对话和简历工作区入口；没有配置密钥时，模型操作会提示设置方式，编辑器仍可手工使用。
左边四个入口分别去面试、调研、工作台、档案，下面是这次的对话历史。

侧边栏支持按标题或消息正文搜索历史，并可删除单条记录。面试使用已有简历或粘贴简历文本，开始后进入沉浸式提问界面；按 Esc 或结束面试可退出。

演示参数（都不会覆盖你已有的本地简历）：

- `?demo=1` 载入示例简历并进对话页
- `?demo=1&nav=workspace` 直接进工作台（带示例简历）
- `?demo=1&auto=1` 自动跑一次改写，直接看到提案卡片
- `?q=我是大三…&go=1` 预填一句话并自动提交

切真实模型（可选）：

```bash
# Windows PowerShell
$env:JIANMIAN_MODEL_PROVIDER="deepseek"; $env:JIANMIAN_OWNER_KEY="sk-..." ; python run.py
```

也可以完全用自己的 Key：左下「个人设置」→ 勾「用我自己的 Key」→ 选厂商、填模型与 Key。
Key 只经请求头（`x-jm-byok`）传输、只在页面内存里，不写 localStorage、不进日志、不进事件流；
厂商（`x-jm-provider`）与模型（`x-jm-model`）不是密钥，可以记住。

自带 Key 时**支持手填任意模型名**（合法字符集 `[A-Za-z0-9._:/-]`，≤80 字）：厂商上了新模型
不必等本程序发版。服务端用自己的 Key 时仍走严格白名单，避免客户端指定最贵模型烧额度。

厂商端点写死在 `jianmian/domain/model_providers.py`，浏览器**只能选 id 与模型名，不能传 URL**。
确实要接自建网关时才开：

```bash
JIANMIAN_CUSTOM_BASE_URL="https://gateway.example.com/v1" \
JIANMIAN_CUSTOM_MODEL="my-model" \
JIANMIAN_CUSTOM_HOSTS="gateway.example.com"   # 可选，额外收紧
```

该地址会被要求是 https + 公网主机；它来自运维的环境变量而不是用户输入，所以不引入 SSRF 面。
本地 Ollama 默认开放，可用 `JIANMIAN_ALLOW_LOCAL_MODEL=0` 关掉；厂商清单本身可用
`JIANMIAN_BYOK_PROVIDERS=deepseek,openai` 收窄。

### 三种部署档，同一份代码

| 档位 | 关键环境变量 | 说明 |
|---|---|---|
| 离线开发/测试档（显式启用） | `JIANMIAN_MODEL_PROVIDER=mock` | 不联网、零成本；只用于自动化测试与离线演示，页面标记为测试模式 |
| 课程演示档（默认 DeepSeek） | `JIANMIAN_OWNER_KEY=sk-...`（安全注入） | 站长 Key + 有界内存 + 种子岗位库；带每日 token 预算，无 Key 时明确提示 |
| 公开多人档 | `JIANMIAN_REQUIRE_BUDGET=1` + 共享 TTL 存储 | **需要**换掉内存实现并补 run 所有权/租约/CAS，见 `docs/decisions/0003` |

常用变量：`JIANMIAN_RATE_PER_MIN`、`JIANMIAN_DAILY_TOKENS`、`JIANMIAN_RUN_TTL`、
`JIANMIAN_MAX_TOOL_CALLS`、`JIANMIAN_WEB_SEARCH`。全部集中在 `jianmian/config.py`。

### 部署到公网

- 产品展示页（GitHub Pages）：<https://runlin1113.github.io/jianmian_agent/>
- 在线体验版（mock 演示实例，免下载）：<https://jianmian-demo.app.workbuddy.host/?sharecode=2GHVMGEXVI>；部署包在 `deploy/demo/`，由 `scripts/build_demo_bundle.py` 生成，说明见 `docs/上线运行手册.md`「在线体验版」
- 产品本体是单容器 FastAPI，四条路线共用同一份 `Dockerfile`：
  - **Render**：根目录 `render.yaml`（Blueprint，Docker + `/readyz` 健康检查）
  - **Railway**：`railway.json` + `Dockerfile`，控制台加 Volume 挂 `/var/lib/jianmian`
  - **Zeabur**：自动识别 `Dockerfile`，控制台加变量与 Volume
  - **国内云服务器**：`docker-compose.yml` + `deploy/Caddyfile`（Caddy 自动 HTTPS）
- 环境变量模板：`deploy/.env.production.example`；逐步操作、验收清单与已知边界见 [`docs/上线运行手册.md`](docs/上线运行手册.md)。

---

## 3. 目录与分层

```
jianmian/
  domain/        规则只有一份：模块注册表、文档与命令、事实守卫、提案、迁移、岗位、面试、记忆
  ports/         端口：ModelProvider / ParserAdapter / SearchProvider / BudgetStore / RunStore
  adapters/      DeepSeek、离线 mock、pdf/docx 解析、本地岗位库、有界内存存储、预算
  workflows/     意图、工具注册表、有界状态图、编排入口、LangGraph 适配器
  application/   用例：run 生命周期、导入暂存、岗位匹配、面试、记忆、依赖装配
  api/           路由、会话、CSRF、限流、错误契约、安全头
  security/      会话签名、上传边界、SSRF 校验、限流桶、脱敏
  prompts/       版本化提示词与输出 Schema
apps/web/        index.html + css/app.css + js/{app,history,chat,editor,preview,state,imports,jobs,interview,profile,…}.js
knowledge/jobs/  带来源与日期的岗位种子样本
scripts/         desktop.py（桌面端启动器）、capture_product_shots.py（真实截图）、browser_smoke.py 等
apps/desktop/    桌面端图标与版本资源；desktop.spec 为 PyInstaller 打包配置
site/            产品展示页（静态站点）与桌面版下载文件
tests/           领域 / 安全 / API / 编排 四组测试
docs/decisions/  架构决策记录（ADR）
```

依赖方向是单向的：`api → application → workflows → domain`，`adapters` 只实现 `ports`。
换模型、换存储、换岗位源，只动 `adapters` 与 `config`。

---

## 4. 与架构书的对应关系

### M1—M14

| 规格模块 | 本工程落点 | 关键接口 / 扩展点 |
|---|---|---|
| M1 编辑引擎 | `domain/resume.py`、`domain/modules.py` | `ResumeDocument`、`ModuleSpec`、命令函数（copy-on-write + revision） |
| M2 主题 | `domain/modules.py: THEMES`、`preview.js` | 主题令牌只改 `--accent` 一族，加主题不改组件 |
| M3 A4 导出 | `apps/web/js/preview.js`、`css/app.css@print` | `render()/measure()`；打印用同一份 DOM/CSS |
| M4 本地存储 | `apps/web/js/state.js` | `Store.commit/undo/redo/exportJson`；迁移 `jianmian_studio_v1` |
| M5 对话 UI | `apps/web/js/chat.js` | SSE 事件、步骤时间线、提案逐项采纳、错误可重试提示 |
| 外壳 | `apps/web/js/app.js`、`js/history.js` | 四个入口的视图切换、本地对话历史、`guessTargetJob` |
| 工作台 | `apps/web/js/editor.js` | 模块库（注册表驱动）、已编辑列表、右侧字段编辑、让智能体修改 |
| M6 编排 | `workflows/{intents,tools,graph,engine}.py` | `AgentState`、`ToolRegistry`、五类入口 + build/edit/clarify 子意图 |
| M7 润色填充 | `workflows/tools.py: rewrite_field/build_draft` | 事实驱动；缺信息先追问 |
| M8 一页压缩 | `graph.compress_*`、`request_layout`、`resume_after_layout` | 三档字符预算、事实保护、真实页数反馈、有界重试 |
| M9 解析导入 | `application/imports.py`、`adapters/parser_*.py` | `ParseResult`/`DocumentBlock`；扫描件标 `needsOcr` |
| M10 岗位检索 | `application/jobs.py`、`domain/jd.py`、`adapters/search_local.py` | `SearchProvider` 管样本路径；`POST /api/jobs/jd` 管用户粘贴的 JD（要求拆解、原文证据、免责声明） |
| M11 模拟面试 | `application/interviews.py`、`domain/interview.py` | `InterviewSession`/`InterviewReport`/`ResumeCandidate`；turnId 防重复推进；rubric-v2 可解释量表；回写复用 `ChangeProposal` |
| M12 记忆 | `application/profile.py`、`domain/memory.py` | `MemoryCandidate`→`ConfirmedFact`；三种遗忘语义 |
| M13 服务代理 | `api/{middleware,guards,errors}.py`、`adapters/budget_memory.py` | 匿名签名会话、CSRF、限流、预算租约、BYOK 分账 |
| M14 模型 | `ports/model.py`、`adapters/model_*.py` | 能力表、超时、有限重试、`finish_reason=length` 截断标记 |

### R1—R7（原始说明书要求）

| 编号 | 要求 | 本 Demo 的可演示行为 |
|---|---|---|
| R1 | 延续八类模块、六主题、PDF 预览与导出 | 8 类模块 + 2 模板 + 6 主题；编辑即时预览；Ctrl+P 导出 |
| R2 | 自然语言生成 + 多轮迭代 | 对话产出模块；「第二个项目」只改那一个；刷新不丢（localStorage） |
| R3 | 记忆岗位/项目/偏好 | 候选需确认；可查看、更正、遗忘、导出 JSON |
| R4 | 岗位知识库与联网 | 带来源与获取时间的种子样本；联网开关默认关；失败自动回退本地 |
| R5 | 导入 PDF 拆解模块 | PDF/DOCX → 暂存区 → 逐条合并；扫描件明确提示校对 |
| R6 | 基于简历模拟面试 | 明确公司与岗位后多轮问答（答得空就追问，答得实就换主题）+ 跨轮记忆 + 复盘（原文引用与规则评分，结束后才出现） |
| R7 | 类似扣子的工作流体验 | 步骤可见、等待确认、失败原因；图定义可被 LangGraph 执行（有对照测试） |

---

## 5. 关键设计取舍（为什么这么做）

**提案而不是直接改。** 模型输出永远是 `ChangeProposal`：`baseRevision + baseHash + operations`。
采纳时服务端重查版本、哈希、到期时间和 run 所有权，然后在一份副本上**整批**应用，任何一步失败整批不写。

**字段级事实策略。** 每个字段声明 `locked / guarded / open / asset`：
`locked` 的姓名、学校、公司、时间，AI 连写入权限都没有；`guarded` 的长文本允许改写，
但新增或删除数字/日期/金额/百分比会直接失败（`domain/facts.py`）。

**版面测量在浏览器，判断在服务端。** 页数和溢出不靠模型猜：浏览器真实排版后回传
`{pageCount, overflowPx, blockHeights, minFontPt, candidateHash}`，服务端据此决定再压缩还是让用户选。
字号低于 10.5pt 不会被当作「已压成一页」。

**本地优先不是口号。** 路由表里**没有** `POST /resumes`；简历正文只在浏览器。
服务端只保存 run 的工作副本，30 分钟过期后由后台清理任务真正删除。

**三处确定性优先于模型。** 意图识别、目标定位、字段守卫全是规则；规则拿不准就澄清，不让模型自由发挥。

---

## 6. 安全边界（做了什么 / 没做什么）

已实现：

- 匿名**签名会话**（HMAC，HttpOnly + SameSite=Lax），会话 ID 不可伪造
- CSRF 双提交 + Origin/Referer 同源校验；错误码 `csrf_failed` / `origin_rejected`
- 令牌桶限流（会话维度 + IP 维度），429 带 `retryAfter`
- 上传边界：magic bytes 校验、拒绝宏/旧版 doc、zip slip、zip bomb、10MB/20 页上限
- SSRF 防护：`assert_public_http_url` 拦截内网/云元数据/非 http 协议
- CSP（`script-src 'self'`、`connect-src 'self'`）、`nosniff`、`DENY` 框架嵌入、COOP
- 密钥隔离：模型 Key 只从环境或请求头进入，永不回传、不入库、不入事件；`security/redaction.py` 负责日志脱敏
- 统一错误体 `{code, message, requestId, retryable}`；堆栈与上游响应不出网
- JD 只做本次计算：不持久化、不入事件、不抓取招聘网站；模型输出必须能回查 JD 原文才采用
- 面试回写没有独立的写简历接口：提案经既有 `/runs/{id}/decisions` 应用，事实守卫与版本检查不绕开

未实现（**有意**，写在这里避免误解）：

- 账号体系与云端简历同步（与本地优先冲突，需要单独设计）
- 多 worker 的 run 所有权/执行租约/确认 CAS（首版单实例内存实现，已留端口）
- 持久任务队列与隔离 OCR worker（扫描件走「提示 + 手动校对」路径）
- 任意 Base URL 的模型代理（只接受服务端白名单）
- 招聘网站爬虫、实时职位库、录用概率预测（JD 对齐只分析用户粘贴的文本）
- 覆盖率统计与真实市场数据（岗位结论只针对本次检索到的样本）

---

## 7. 扩展点

| 想加什么 | 改哪里 | 不用改什么 |
|---|---|---|
| 新模块类型（如「论文发表」） | `domain/modules.py: MODULE_SPECS` 加一条 | 编排、提案校验、迁移、前端编辑器、预览都自动支持 |
| 新模型厂商 | 实现 `ports/model.py: ModelProvider` | 业务逻辑（能力表 + 契约测试通过即可） |
| 新解析器（如 Docling / OCR） | 实现 `ports/parser.py: ParserAdapter` | 导入服务只认 `ParseResult` |
| 新岗位来源 | 实现 `ports/search.py: SearchProvider` | 匹配与引用逻辑不变 |
| 新工具 | `workflows/tools.py` 注册 `ToolSpec` + 在 `ALLOWED_BY_INTENT` 声明权限 | 默认拒绝未注册/未授权的工具调用 |
| 换编排框架 | `workflows/langgraph_runner.py` 已给出同构示例 | 图定义与领域规则不动（有对照测试） |

---

## 8. 测试

```bash
python -m pytest            # 220 passed, 1 skipped（skip 的是需要 langgraph 的对照用例）
python -m pytest tests/test_case_tc001.py -v -s   # 单跑主链路，打印逐步过程
python -m pytest tests/test_security.py -v
```

| 文件 | 覆盖 |
|---|---|
| `tests/test_domain.py` | 模块闭集、字段白名单、危险键、哈希稳定、事实守卫（新增/删除数字都拦住）、提案原子性、迁移丢 Key |
| `tests/test_security.py` | 会话伪造、CSRF 绑定、限流恢复、magic bytes、宏/zip slip/zip bomb、SSRF、脱敏 |
| `tests/test_api.py` | 契约 422、CSRF 403、越权 403、幂等重放与冲突、版本冲突 409、SSE 顺序与续传、澄清恢复、版面闭环、导入、岗位、面试轮次冲突、记忆确认与遗忘、过期清理、429 |
| `tests/test_model_providers.py` | **多厂商接入**：注册表完整性、目录开关、模型名安全字符集、Key 换行注入、鉴权头三风格、JSON 模式开关、状态码→错误码、`ProxyError` 归类、Key 不外泄、接口层校验 |
| `tests/test_workflows.py` | 意图分类表、标题/序号定位、工具权限边界、工具预算、步数上限、暂停、空提案拦截、LangGraph 对照 |
| `tests/test_case_tc001.py` | **TC-001 端到端主链路**：一句话 → 提案（不落地）→ 整批采纳（只 +1）→ 重复采纳幂等 → 第二轮改写 → 篡改文档 409 → 硬事实守恒 |
| `tests/test_constraints_regression.py` | **约束回归**：否定/缺席句不得被当成经历；「把电话改成…」必须显式拒绝且不产生提案；头像 base64 上限不得撑爆 localStorage |

测试全程不打网络、不用真 Key、不写用户目录（岗位库落 `tmp_path`）。

---

## 9. 已知限制

- 首次加载字体未就绪时，版面测量可能偏 1–3px；打印前建议再看一眼预览。
- PDF 只读文本层；扫描件会提示「需要 OCR」，不强装成功。
- 面试评分是规则基线（`rubric-v2`，可解释、可复现），不是「AI 打分」；证据不足的维度会直接标「证据不足」而不是给低分，因此分数不能当成能力或录用判断。
- JD 对齐只对照你粘贴的那一份 JD 与当前简历文本，不抓招聘网站、不建实时职位库，也不预测录用概率；「未发现证据」只说明简历没写到。
- 单实例内存存储：进程重启后活动 run 失效，前端草稿仍在本地，需要重建任务。
- 岗位样本是课程种子数据，只描述这批样本，不代表市场统计或薪资水平。

---

## 10. 文档索引

- `docs/桌面端打包说明.md`
- `docs/上线运行手册.md`
- `docs/superpowers/plans/2026-12-16-production-readiness.md`

- `docs/decisions/0001-模块化单体而非微服务.md`
- `docs/decisions/0002-提案与本地优先.md`
- `docs/decisions/0003-内存运行态与多实例前置条件.md`
- `docs/decisions/0004-事实守卫的分层与边界.md`
- `docs/decisions/0005-自研有界图与-LangGraph-同构.md`
- `docs/decisions/0006-模型适配与密钥隔离.md`
- `docs/decisions/0007-第三方依赖与许可证台账.md`
- `docs/decisions/0008-界面-对话做主页-工作台只做编辑.md`

许可证：本项目为课程作业演示，第三方依赖见 `docs/decisions/0007-第三方依赖与许可证台账.md`。
