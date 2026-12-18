"""公开在线体验版（演示）入口。

和 `run.py` 的区别只有一个：这是一份自包含的演示包，用内置的示例模型（mock）
跑通整条链路，不需要任何 API Key，也不会向真实模型厂商发请求。
部署目录（deploy/demo）由 `python scripts/build_demo_bundle.py` 生成。

环境变量约定（托管平台只需注入 PORT，其余都有安全默认值）：
    PORT                         监听端口，默认 3000
    JIANMIAN_DATA_DIR            数据目录，默认系统临时目录下的 jianmian-demo
    JIANMIAN_TRUSTED_PROXIES     反向代理网段，默认信任全部（由平台代理写入 X-Forwarded-For）
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def _prepare_env() -> Path:
    data_dir = Path(os.getenv("JIANMIAN_DATA_DIR") or Path(tempfile.gettempdir()) / "jianmian-demo")
    data_dir.mkdir(parents=True, exist_ok=True)

    # 演示档：不调用真实模型、不接收用户自带 Key、不联网检索。
    defaults = {
        "JIANMIAN_ENV": "demo",
        "JIANMIAN_DEBUG": "0",
        "JIANMIAN_RELOAD": "0",
        "JIANMIAN_MODEL_PROVIDER": "mock",
        "JIANMIAN_MODEL_NAME": "mock",
        "JIANMIAN_ALLOW_BYOK": "0",
        "JIANMIAN_ALLOW_LOCAL_MODEL": "0",
        "JIANMIAN_WEB_SEARCH": "0",
        "WEB_CONCURRENCY": "1",
        # 演示场景里访客会连续点按（导入→提案→工作台→面试），默认 40/min、burst 12 偏紧；
        # 单会话 240/min、burst 60 足够顺滑，仍能挡住脚本刷接口。
        "JIANMIAN_RATE_PER_MIN": "240",
        "JIANMIAN_RATE_BURST": "60",
        "JIANMIAN_BUDGET_DB": str(data_dir / "budget.sqlite3"),
        "JIANMIAN_JOB_DB": str(data_dir / "jobs.sqlite3"),
        # 平台反向代理的出口 IP 不固定，信任链路上的 X-Forwarded-For，
        # 否则所有访客会被算成同一个 IP，共享同一份限流额度。
        "JIANMIAN_TRUSTED_PROXIES": "0.0.0.0/0,::/0",
        # 代理会重写 Host：告诉应用它对外的公开来源，否则 POST 的 CSRF 来源校验会误拒。
        "JIANMIAN_PUBLIC_ORIGIN": "https://jianmian-demo.app.workbuddy.host",
    }
    for key, value in defaults.items():
        os.environ.setdefault(key, value)
    return data_dir


def main() -> None:
    _prepare_env()
    os.chdir(ROOT)
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))

    import uvicorn

    from jianmian.main import app

    port = int(os.getenv("PORT", "3000"))
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=port,
        log_level="info",
        access_log=False,
        proxy_headers=True,
        forwarded_allow_ips="*",
    )


if __name__ == "__main__":
    main()
