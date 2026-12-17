"""生成 PWA 图标（192 / 512 / maskable 512 / apple-touch 180）。

用法：`python scripts/gen_pwa_icons.py`（需要 Pillow）。
配色与 `apps/web/assets/favicon.svg` 一致：深蓝底 + 白字 + 金色短线。
图标是品牌资产而非运行时依赖，生成后提交到 `apps/web/assets/icons/` 即可。
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "apps" / "web" / "assets" / "icons"

BG = (20, 54, 90)       # #14365A
INK = (255, 255, 255)
GOLD = (245, 199, 126)  # #F5C77E

FONT_CANDIDATES = [
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    "/System/Library/Fonts/PingFang.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
]


def _font(size: int) -> ImageFont.FreeTypeFont:
    for candidate in FONT_CANDIDATES:
        if Path(candidate).is_file():
            return ImageFont.truetype(candidate, size)
    raise SystemExit("找不到可用的中文字体，请在 FONT_CANDIDATES 里补一个路径")


def draw_icon(size: int, *, maskable: bool = False) -> Image.Image:
    """深蓝底 + 白色「简」+ 金色短线。maskable 把内容收进中心 80% 安全区。"""
    image = Image.new("RGB", (size, size), BG)
    draw = ImageDraw.Draw(image)
    glyph_ratio = 0.40 if maskable else 0.48
    glyph_y = 0.44 if maskable else 0.42
    font = _font(int(size * glyph_ratio))
    draw.text((size / 2, size * glyph_y), "简", font=font, fill=INK, anchor="mm")

    bar_w = size * (0.18 if maskable else 0.24)
    bar_h = max(3, round(size * 0.034))
    bar_y = size * (0.76 if maskable else 0.78)
    draw.rounded_rectangle(
        (size / 2 - bar_w / 2, bar_y - bar_h / 2, size / 2 + bar_w / 2, bar_y + bar_h / 2),
        radius=bar_h / 2,
        fill=GOLD,
    )
    return image


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    targets = [
        ("icon-192.png", 192, False),
        ("icon-512.png", 512, False),
        ("icon-maskable-512.png", 512, True),
        ("apple-touch-icon.png", 180, False),
    ]
    for name, size, maskable in targets:
        image = draw_icon(size, maskable=maskable)
        image.save(OUT / name, format="PNG", optimize=True)
        print(f"wrote {OUT / name} ({size}x{size})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
