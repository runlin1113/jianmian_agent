# 简面平台当前实现架构

> 本文按仓库当前源码描述已实现的运行结构，供阅读与维护使用。它不是未来目标架构；有关规划请另见 `docs/superpowers/specs/2026-11-15-jianmian-architecture-design.md`。源码核对基于 2026-12-14 工作区。

## 总览

平台以 FastAPI 模块化单体提供静态前端与 JSON/SSE API。浏览器用原生 ES Modules 实现编辑器和业务页面；简历主体、编辑历史及对话历史保存在浏览器端。后端处理智能体任务和业务用例，并将运行中的临时状态保存在当前 Python 进程内。依赖装配集中在 `application/container.py`，当前默认模型为确定性 mock，岗位检索由本地 SQLite 样本库提供。

```mermaid
flowchart TB
  subgraph browser[浏览器：apps/web]
    html[index.html / app.css]
    app[app.js：应用接线]
    ui[chat / editor / preview / jobs / interview / imports / profile / settings]
    state[Store：简历编辑状态、撤销重做]
    local[(localStorage：简历、对话历史、UI偏好)]
    html --> app --> ui
    ui --> state
    state <--> local
  end

  subgraph server[单个 Python / FastAPI 进程]
    entry[run.py → jianmian.main]
    http[api.app：create_app、静态资源、路由、中间件]
    routes[api.routes：/api REST + SSE]
    guards[security：签名会话、CSRF、限流、请求标识、安全头、上传/URL 校验]
    services[application：Run / Import / Job / Interview / Profile 用例]
    container[application.container：依赖装配]
    workflow[workflows：意图分类、GraphSpec、编排与工具注册]
    domain[domain：简历、字段规则、事实、提案、岗位、JD 对齐、面试量表、记忆]
    ports[ports：模型、解析器、检索、预算、Run Store 接口]
    model[adapters：Mock / OpenAI 兼容模型]
    parser[adapters：pypdf / DOCX 解析]
    memory[进程内：Run Store、预算、导入草稿、面试、档案、事件]
    sqlite[(本地 SQLite 岗位样本库)]
    entry --> http --> routes
    http --> guards
    routes --> services
    services --> workflow
    services --> domain
    container --> services
    container --> ports
    workflow --> domain
    workflow --> ports
    ports --> model
    ports --> parser
    ports --> memory
    ports --> sqlite
  end

  browser <-->|HTTP JSON / SSE| http
  browser -. 上传 PDF / DOCX .-> routes
```

## 前后端边界与页面模块

`index.html` 仅加载 `app.js`；`app.js` 装配 `api.js`、`state.js`、`preview.js`、`editor.js`、`chat.js`、`imports.js`、`jobs.js`、`interview.js`、`profile.js`、`history.js`、`settings.js`、`sample.js` 与 `util.js`。业务逻辑按页面/能力模块拆分，未使用前端框架。编辑器由服务端 `/api/meta/modules` 返回的模块规格动态驱动；模板、主题、密度配置也由该元数据提供。预览和打印在浏览器完成。

简历主体在浏览器 Store 中编辑，持久化到 `localStorage`。对话历史也由浏览器端保存。调用智能体 Run 时，前端提交简历文档快照及指令；服务端创建临时工作副本。服务端没有简历云端 CRUD 接口（没有 `POST /resumes`），因此 Run 工作副本不构成长期简历库。档案页提供 JSON 导出/恢复操作；当前已确认事实由档案 API 管理，服务端保存的是带 TTL 的会话级临时记忆。

## 后端分层

| 层 | 当前职责 | 代码位置 |
| --- | --- | --- |
| 启动与 HTTP | 构建 FastAPI、挂载静态资源与 API、设置 lifespan 清理 | `run.py`、`jianmian/main.py`、`jianmian/api/app.py` |
| API | 请求/响应校验、会话归属、业务路由、SSE 流 | `jianmian/api/routes.py`、`schemas.py`、`guards.py` |
| Application | Run 生命周期及恢复、文件导入暂存、岗位匹配与 JD 对齐、面试与回写提案、档案 | `jianmian/application/` |
| Workflows | 意图分类、状态图节点、工具注册/权限、模型与工具调用编排 | `jianmian/workflows/` |
| Domain | 简历结构与校验、模块字段策略、事实保护、提案应用、岗位与 JD 对照、量表评分、领域实体 | `jianmian/domain/` |
| Ports / Adapters | 通过接口隔离模型、解析、岗位搜索、预算和运行存储 | `jianmian/ports/`、`jianmian/adapters/` |
| Security | 签名会话、限流、上传验证、外部 URL 限制等 | `jianmian/security/` |

`Services.build()` 创建用例服务；`build_container()` 是组合根，当前实际装配内存实现、本地岗位 SQLite、PDF/DOCX 解析器、工具注册表和模型提供方。更换存储或适配器的接口意图存在，但当前默认容器仍是单进程实现；不能据此推断已经具备多实例共享状态能力。

## 智能体 Run 执行与人工确认

```mermaid
sequenceDiagram
  participant U as 用户
  participant B as 浏览器 Chat / Store
  participant R as API routes
  participant S as RunService
  participant G as Orchestrator / GraphRunner
  participant T as ToolRegistry / Domain
  participant M as ModelProvider
  participant E as EventBroker + RunStore

  U->>B: 输入指令
  B->>R: POST /api/runs（指令 + 简历快照）
  R->>S: 校验会话、模型选择及请求
  S->>E: 创建 running RunRecord（临时工作副本）
  S-->>B: 202 + runId
  S->>G: 后台异步执行
  G->>G: 分类意图并运行有界状态图
  opt 需要工具或语义生成
    G->>T: 按意图调用已注册工具
    T->>M: ModelRequest（mock 或 OpenAI 兼容）
    M-->>T: 结构化结果
    T-->>G: 结果供领域校验与提案组装
  end
  G->>E: 追加有序运行事件 / awaiting_user 或 awaiting_layout
  B->>R: GET /api/runs/{id}/events（SSE）
  E-->>B: 状态、消息、证据、提案或完成事件
  U->>B: 确认/拒绝/逐项采纳/回答澄清
  B->>R: POST /api/runs/{id}/decisions
  R->>S: 校验会话、待处理项、revision/hash 后恢复
  S->>G: 从中断节点继续（若需）
  G-->>E: 后续事件与最终状态
  B->>B: 经本地 Store 应用已确认提案并重绘 A4 预览
```

当前默认执行器是 `GraphRunner`：图节点执行次数有限（每 Run 最多 40 步），并检查总时限预算；节点可返回 `PAUSE` 进入用户等待状态。`RunService` 通过后台 task 执行 Run，`EventBroker` 唤醒 SSE 消费者，事件和 RunRecord 都在进程内有界保存。用户决策提交时，服务端重新检查 Run 所属会话、挂起项以及简历 revision/hash 等条件。

图先用确定性规则分类 build、edit、compress、job、import、interview、memory 或 clarify 等意图，再依据注册表及领域规则执行。并非每个节点都调用模型；字段检查、事实保护、提案应用和校验主要由普通代码负责。LangGraph 代码是可选的同构适配器；当前 `Orchestrator.run()` 明确实例化 `GraphRunner`，所以它不是默认运行路径。

## 评价与对照的领域规则

两条新能力都把“判断依据”放在普通代码里，模型只做受约束的辅助，这样可以解释、可以复现、也可以测试：

- **JD 对齐**（`jianmian/domain/jd.py`）：`split_jd_requirements()` 按行与句切分、去掉项目符号与“岗位职责/任职要求”这类栏目名、丢弃薪资地点投递行；`extract_terms()` 去掉“熟悉/掌握/精通”等修饰词与“优先/经验”尾缀；`validate_model_requirements()` 要求模型给出的每条要求必须能在 JD 原文定位、每个术语必须出现在它所归属的那一行，否则整条丢弃。状态只有三档：`matched`（简历有原文证据）、`partial`（命中相关词但证据弱）、`missing`（未发现证据）。证据定位按模块类型与字段加权，正文命中优先于标签命中。`missing` 的措辞固定声明“这份简历没有写到，不代表你不具备这项能力”，报告另带 `disclaimer` 与 `limitations`，说明结论只针对这份 JD 与当前简历文本，不代表录用概率或市场普遍要求。
- **面试量表**（`jianmian/domain/interview.py`，`RUBRIC_VERSION = "rubric-v2"`）：五个维度为表达结构与清晰度、具体行动和个人贡献、结果与可验证证据、技术理解或决策理由、与目标岗位的相关性。每维输出分数（1–5 或空）、`criterion` 评分标准、`basis` 依据、来自用户回答的 `evidence`（`turnId` + 原句）、`advice` 与 `confidence`。少于 2 轮回答或该类证据缺失时标 `insufficient`，不补分也不推断能力。技术维度只在 `is_technical_role()` 判定为技术岗时展示，判定优先看岗位名中的非技术标记，再看技术标记，最后回退 JD 与亮点词。`_verify_quotes()` 会丢弃无法在原始回答中定位的引文并把置信度降为 `low`，避免任何虚构引用。
- **回写候选**（`build_resume_candidates()`）：只从本场回答里带动作/结果标记的句子提取，附 `turnId`、问题、原话与建议文本；未在回答中点名项目或公司时 `needsTarget=True`，由用户选择目标，不自动猜。目标字段限定在 `desc/eval/skills/course/level`，写入前用 `check_guarded_rewrite()` 预演，新数字/日期/金额会被事实守卫拦下。

## 独立业务路径与数据流

| 能力 | 当前入口 | 当前实现及状态边界 |
| --- | --- | --- |
| 模型 | `/api/model/providers`、`/api/model/probe`，Run 请求头可选择 BYOK | 默认 `mock`；配置真实服务端模型或用户 Key 时用 OpenAI 兼容适配器。BYOK Key 通过 `x-jm-byok` 请求头进入单次调用，不作为普通 Run 数据或事件返回。 |
| 简历导入 | `/api/imports`、`/api/imports/{id}` | PDF/DOCX 解析出文本块和候选，服务端暂存；用户逐项确认后前端合并。PDF 用 `pypdf` 读取文本层；扫描件仅提示需要 OCR/手工粘贴，不包含 OCR 实现。DOCX 读取段落/表格。 |
| 岗位匹配（样本） | `/api/jobs/match` | 本地 SQLite 样本岗位搜索及匹配报告；接口读取当前简历快照与用户输入岗位，不代表已接入实时招聘网站。 |
| 岗位匹配（JD 对齐） | `/api/jobs/jd` | 用户粘贴的具体 JD 被拆成逐条要求，再与当前简历文本对照。规则负责拆分与证据定位，模型只在 `jd_extract` 任务里补术语且输出必须能在 JD 原文回查，不合格整条丢弃；`method` 字段如实标注 `rules` / `rules+model`。不抓取招聘网站、不建实时职位库。 |
| 模拟面试 | `/api/interviews`、`/turns`、`/report`、`/candidates`、`/proposals` | 面试会话和简历临时快照保存在服务进程内；答案用于追问与 `rubric-v2` 五维报告，过期清理。模型失败时有规则化问题回退。复盘后可拉取简历回写候选并生成提案，提案以 `awaiting_user` 的 RunRecord 承载，采纳走既有 `/api/runs/{id}/decisions`。 |
| 个人档案 | `/api/profile`、`/extract`、`/facts`、删除与 forget plan | 抽取结果先是候选，用户确认后才进入服务端会话级临时记忆；前端提供 JSON 导出/恢复。 |
| 编辑与打印 | 浏览器本地 | `Store` 管理改动、撤销/重做和本地持久化；`Preview` 根据模块元数据渲染 A4 页面，浏览器打印对话框输出纸张/PDF。 |

## API 面

API 路由按用途包含：健康/会话/配置与元数据；模型目录和连通性测试；Run 创建、读取、SSE 事件、决策和取消；导入暂存；岗位样本匹配与 JD 对齐；面试会话/问答/报告/回写候选/提案；档案事实和遗忘计划；只读调试限额。对话 SSE 支持 `Last-Event-ID` 或 `after` 参数续读。浏览器与 API 同源服务，静态页面由 FastAPI 一并挂载。

补充两条新增路径的调用顺序：

- JD 对齐：`POST /api/jobs/jd`（`targetJob`/`role`/`city` 可选，`jd` 长度 20–4000 字符，`document` 为当前简历快照）→ `JobsService.match_jd()` 校验输入、按行/句拆条、可选模型补术语、逐条定位简历证据 → 返回 `JdMatchReport`。整个链路是单次请求应答，不创建 Run，也不写任何服务端存储。
- 面试回写：`POST /api/interviews/{id}/candidates` 只读地返回候选 → 用户在页面上勾选目标与文本 → `POST /api/interviews/{id}/proposals` 组装 `ChangeProposal` 并登记为 `awaiting_user` 的 RunRecord → 用户在提案卡上逐项采纳 → `POST /api/runs/{id}/decisions` 走既有原子应用。中间没有新增写简历的入口，版本/哈希/到期/所有权/事实守卫都在原路径上生效。


## 安全与运行边界

- 会话由签名 Cookie 标识；Run、导入和面试读取时校验所属会话。写请求经 CSRF 保护，并由中间件/守卫应用限流、安全响应头与请求 ID。
- 上传入口先按字节上限读取，再依据扩展名、内容和压缩包边界验证；PDF 页数及解析能力也受限。解析内容作为不可信文本进入候选，不直接改写简历。
- BYOK Key 不进入 JSON 请求体、Run 事件或响应；前端只在页面内存保存，模型 endpoint 由服务端注册表/运维配置决定，避免把浏览器提供的 URL 当代理目标。
- Run、SSE 事件、导入草稿、面试和档案都属于进程内短期状态；进程重启会丢失，多个服务实例之间不会自动共享。公开多用户部署若需要横向扩展，需提供共享存储/预算等适配器实现；这是接口可替换方向，不是当前落地状态。
- 岗位 SQLite 文件是本地数据源；当前搜索适配器声明为非远程服务。
- JD 文本只由前端保存在浏览器 `localStorage`（键 `jianmian_jd_text_v1`）；发到服务端后仅用于本次对照计算，不落库、不进日志、不写入 Run 事件。只有走模型拆词时才把 JD 文本（不含简历正文）发给模型；模型返回的每条要求都要能在 JD 原文回查，否则丢弃并退回规则模式。
- 面试回写没有独立的“写简历”接口：提案必须挂在 `awaiting_user` 的临时 RunRecord 上，采纳只能通过既有 decisions 路径，字段白名单（`desc/eval/skills/course/level` 且策略为 `guarded`/`open`）、事实守卫、版本冲突与到期检查全部复用原有实现。候选本身不改动任何文档，用户不勾选就不会产生提案。

## 代码入口索引

- 启动：`run.py` → `jianmian/main.py` → `jianmian/api/app.py`
- API：`jianmian/api/routes.py`
- 装配与用例：`jianmian/application/container.py`、`services.py`、`runs.py`
- 工作流：`jianmian/workflows/graph.py`、`engine.py`、`orchestrator.py`、`tools.py`
- 领域规则：`jianmian/domain/`
- JD 对齐：`jianmian/domain/jd.py`（拆条、术语、证据、报告）+ `jianmian/application/jobs.py`（`match_jd`）+ 提示词 `jd_extract`（`jianmian/prompts/registry.py`）
- 面试量表与回写：`jianmian/domain/interview.py`（`RUBRIC_VERSION`、`build_report`、`build_resume_candidates`）+ `jianmian/application/interviews.py`（`candidates`、`propose`）+ `jianmian/application/runs.py`（`open_proposal`）
- 前端入口：`apps/web/index.html` → `apps/web/js/app.js`
