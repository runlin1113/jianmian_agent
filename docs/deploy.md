# 部署与演示

> 更新：生产部署步骤、环境变量与验收清单以 [`docs/上线运行手册.md`](上线运行手册.md) 的「部署到公网」为准；
> 仓库已提供 `render.yaml`、`railway.json`、`docker-compose.yml` 与 `deploy/Caddyfile`。本文保留本地演示与历史说明。

三种跑法，**同一份代码**，只改环境变量。本文只描述怎么把这份工程跑起来；
架构取舍见 `docs/decisions/`，安全边界见 README 第 6 节。

---

## 1. 本机演示（默认，答辩现场用这个）

```bash
python -m pip install -r requirements.txt
python run.py                 # → http://127.0.0.1:8000/
```

默认 `JIANMIAN_MODEL_PROVIDER=mock`：离线确定性适配器，不需要 Key、不联网，
但完整链路（提案 → 采纳 → 改写 → 导出）都能走通。适合断网答辩。

要切真实模型：

```powershell
# Windows PowerShell
$env:JIANMIAN_MODEL_PROVIDER="deepseek"; $env:JIANMIAN_OWNER_KEY="sk-..."; python run.py
```

```bash
# bash / zsh
JIANMIAN_MODEL_PROVIDER=deepseek JIANMIAN_OWNER_KEY=sk-... python run.py
```

已验证（2026-12-03，本机 Python 3.13）：

| 检查项 | 结果 |
|---|---|
| `GET /` | 200，返回 `apps/web/index.html` |
| `GET /api/config` | 200，返回 csrfToken 与能力开关 |
| `POST /api/runs` | 202，6ms 返回 runId（异步执行，不阻塞请求） |
| 提案 → 采纳 | 200，`applied=true`，revision 0→1，模块 2→4 |

---

## 2. 容器（可选，需要能跑 Docker 的机器）

```bash
docker build -t jianmian .
docker run --rm -p 8000:8000 jianmian
```

镜像内 `HOST=0.0.0.0`、`PORT=8000`，并带一个 `/api/config` 的 HEALTHCHECK。
前端由 FastAPI 直接挂载，**不需要 nginx**，也**不需要构建步骤**（原生 ES 模块，零 npm）。

> 本机没有 Docker 环境，`docker build` 未实际执行过。`Dockerfile` 只做静态校验，
> 第一次在目标机器上构建时请留意依赖编译（`pypdf`、`python-docx` 均为纯 Python，
> 一般无需 gcc）。

---

## 3. PaaS 托管（Render / Railway / Fly 一类）

仓库根目录已有 `Procfile`（`web: python run.py`），平台按此启动即可。
需要配置的环境变量：

| 变量 | 建议值 | 说明 |
|---|---|---|
| `HOST` | `0.0.0.0` | 平台通常要求监听全网卡 |
| `PORT` | 由平台注入 | `run.py` 会读 `PORT` |
| `JIANMIAN_ENV` | `prod` | 关闭调试行为 |
| `JIANMIAN_DEBUG` | `0` | 不向客户端暴露异常细节 |
| `JIANMIAN_OWNER_KEY` | 站点自己的 Key | 不填则只能走 mock 或 BYOK |
| `JIANMIAN_DAILY_TOKENS` | 例如 `200000` | 每日 token 预算上限 |

**上线前必须知道的两件事**（都写在 README 的「未实现」清单里，不是疏漏）：

1. **单实例内存存储**。活动 run 存在进程内存，重启即失效，且无法多 worker 共享。
   单实例托管没问题；要多实例，先按 `docs/decisions/0003` 换掉 RunStore 并补租约。
2. **简历正文不在服务端**。路由表里没有 `POST /resumes`，只保存 run 的工作副本（TTL 30 分钟）。
   所以「云端备份简历」这件事在当前设计下不存在，别按有账号体系的思路去演示。

---

## 演示参数（都不覆盖用户本地简历）

| 参数 | 效果 |
|---|---|
| `?demo=1` | 载入示例简历并进对话页 |
| `?demo=1&nav=workspace` | 直接进工作台 |
| `?demo=1&auto=1` | 自动跑一次改写，直接看到提案卡片 |
| `?q=我是大三…&go=1` | 预填一句话并自动提交 |

答辩建议走 `?demo=1&go=1`：一句话进、提案出、勾选采纳、进工作台调排版、Ctrl+P 导出，
全程不需要打字，也不依赖网络。
