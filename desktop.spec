# PyInstaller 打包配置：生成 Windows 单文件桌面端 dist/Jianmian.exe
# 用法（在仓库根目录）：
#   python -m PyInstaller desktop.spec --noconfirm --clean
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).resolve()

uvicorn_hidden = collect_submodules("uvicorn")
webview_hidden = [
    name
    for name in collect_submodules("webview")
    if not any(part in name for part in ("gtk", "qt", "cocoa", "cef", "mshtml"))
]
webview_datas = collect_data_files("webview")

a = Analysis(
    [str(ROOT / "scripts" / "desktop.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[
        (str(ROOT / "apps" / "web"), "apps/web"),
        (str(ROOT / "knowledge" / "jobs"), "knowledge/jobs"),
        *webview_datas,
    ],
    hiddenimports=[
        *uvicorn_hidden,
        *webview_hidden,
        "webview.platforms.edgechromium",
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "pytest", "ruff", "PyInstaller", "IPython", "matplotlib", "numpy"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="Jianmian",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=str(ROOT / "apps" / "desktop" / "icon.ico"),
    version=str(ROOT / "apps" / "desktop" / "version_info.txt"),
)
