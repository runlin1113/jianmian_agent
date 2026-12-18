"""把仓库源码组装成可独立部署的在线体验包：deploy/demo/。

生成的目录是自包含的（部署平台只上传这一个目录）：
    deploy/demo/
      server.py            演示入口（源码，已入库）
      requirements.txt     运行时依赖（源码，已入库）
      jianmian/            后端包（生成，已 gitignore）
      apps/web/            前端静态文件（生成，已 gitignore；首页注入演示提示）
      knowledge/           岗位种子数据（生成，已 gitignore）

用法：
    python scripts/build_demo_bundle.py
"""

from __future__ import annotations

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUNDLE = ROOT / "deploy" / "demo"

IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", ".pytest_cache", "*.sqlite3", "*.log")

DEMO_TITLE_OLD = "<title>简面 · 简历智能体</title>"
DEMO_TITLE_NEW = "<title>简面 · 在线体验版</title>"

HERO_SUBTITLE = '<p class="hero-subtitle">从经历整理到模拟面试，陪你把求职准备做扎实。</p>'
DEMO_BANNER = (
    HERO_SUBTITLE
    + '\n        <p class="demo-banner" style="display:inline-block;margin-top:12px;padding:5px 14px;'
    'border-radius:999px;background:#fff7e6;border:1px solid #fde68a;color:#92400e;'
    'font-size:12.5px;line-height:1.6;max-width:min(92vw,560px)">在线体验版 · 使用内置示例模型（Mock），'
    "不调用真实大模型，也不需要填写 Key；数据只保存在本演示实例中，随时可能重置</p>"
)


def _copy(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst, ignore=IGNORE)


def build() -> Path:
    _copy(ROOT / "jianmian", BUNDLE / "jianmian")
    _copy(ROOT / "apps" / "web", BUNDLE / "apps" / "web")
    _copy(ROOT / "knowledge", BUNDLE / "knowledge")

    index = BUNDLE / "apps" / "web" / "index.html"
    html = index.read_text(encoding="utf-8")
    if HERO_SUBTITLE not in html:
        raise SystemExit("apps/web/index.html 结构变了：找不到 hero-subtitle，无法注入演示提示")
    html = html.replace(HERO_SUBTITLE, DEMO_BANNER, 1).replace(DEMO_TITLE_OLD, DEMO_TITLE_NEW, 1)
    index.write_text(html, encoding="utf-8")

    required = [BUNDLE / "server.py", BUNDLE / "requirements.txt", BUNDLE / "jianmian" / "main.py", index]
    missing = [str(p) for p in required if not p.is_file()]
    if missing:
        raise SystemExit("演示包不完整：缺少 " + ", ".join(missing))

    total = sum(p.stat().st_size for p in BUNDLE.rglob("*") if p.is_file())
    print(f"demo bundle ready: {BUNDLE} ({total / 1024:.0f} KB)")
    return BUNDLE


if __name__ == "__main__":
    build()
