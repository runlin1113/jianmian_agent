"""便捷启动：`python run.py`。

等价于 `uvicorn jianmian.main:app`，但会打印出可点的地址与当前模型模式。
"""

from __future__ import annotations

import os
import sys


def main() -> int:
    try:
        import uvicorn  # noqa: F401
    except ImportError:
        print("缺少依赖。请先执行：python -m pip install -r requirements.txt", file=sys.stderr)
        return 1

    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "8000"))
    provider = os.getenv("JIANMIAN_MODEL_PROVIDER", "deepseek")
    print(f"简面智能体 → http://{host}:{port}/  模型模式：{provider}")
    if provider == "mock":
        print("  （显式启用的离线测试模式：不代表真实模型回答质量）")
    elif not os.getenv("JIANMIAN_OWNER_KEY"):
        print("  （尚未配置服务端模型密钥：请在个人设置填入自带 Key，或设置 JIANMIAN_OWNER_KEY）")
    import uvicorn

    uvicorn.run("jianmian.main:app", host=host, port=port, reload=bool(os.getenv("JIANMIAN_RELOAD")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
