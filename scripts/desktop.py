"""桌面端启动器：`python scripts/desktop.py`，也是 PyInstaller 打包入口。

做的事只有四件：
1. 把运行数据（预算库、岗位库、日志、浏览器缓存）放到用户目录，不写进安装目录；
2. 选一个空闲端口，只监听 127.0.0.1，在后台线程起 uvicorn；
3. 等 /readyz 就绪后，用 Edge/Chrome 的 --app 模式打开无地址栏的独立窗口
   （没有可用浏览器时退回 pywebview 或系统默认浏览器）；
4. 单实例：重复双击时直接连到已经运行的那个实例。

用法：
    python scripts/desktop.py                 # 正常启动（窗口）
    python scripts/desktop.py --browser       # 强制用系统浏览器打开
    python scripts/desktop.py --serve-only    # 只起服务、不开窗口（自动化验证用）
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

APP_NAME = "Jianmian"
WINDOW_TITLE = "简面 · 简历智能体"


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def resource_dir() -> Path:
    """打包后资源在 _MEIPASS（onefile）或 _internal（onedir）；源码运行时是仓库根。"""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent.parent


def data_dir() -> Path:
    override = os.getenv("JIANMIAN_DATA_DIR", "").strip()
    if override:
        path = Path(override)
    elif sys.platform == "win32":
        root = os.getenv("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        path = Path(root) / APP_NAME
    elif sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / APP_NAME
    else:
        root = os.getenv("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
        path = Path(root) / APP_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def _log(message: str, log_path: Path | None = None) -> None:
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{stamp}] {message}"
    if log_path is not None:
        try:
            with open(log_path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass
    if not is_frozen():
        print(line, file=sys.stderr)


def _fatal(message: str, log_path: Path | None = None) -> None:
    _log("FATAL " + message, log_path)
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, message, WINDOW_TITLE, 0x10)
        except Exception:
            pass
    else:
        print(message, file=sys.stderr)


def _ensure_std_streams(data_path: Path) -> None:
    """窗口模式（PyInstaller console=False）下 sys.stdout/stderr 可能是 None。

    uvicorn 默认日志格式化器初始化时会调用 ``sys.stdout.isatty()``，对 None 调用会抛
    AttributeError，被 logging.config 包装成
    ``ValueError: Unable to configure formatter 'default'``。
    这里把缺失的标准流重定向到数据目录下的 service.log：既不崩溃，也保留排障线索。
    """
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        stream = open(data_path / "service.log", "a", encoding="utf-8", buffering=1)
    except OSError:
        stream = open(os.devnull, "w", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = stream
    if sys.stderr is None:
        sys.stderr = stream
    if sys.stdin is None:
        try:
            sys.stdin = open(os.devnull, "r", encoding="utf-8")
        except OSError:
            pass


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class _InstanceLock:
    """进程级单实例锁：持有文件句柄直到退出，进程崩溃时由系统自动释放。"""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._fh = None
        self.acquired = False

    def acquire(self) -> bool:
        fh = open(self.path, "a+b")
        try:
            if sys.platform == "win32":
                import msvcrt

                fh.seek(0)
                if fh.tell() == 0:
                    fh.write(b"\0")
                    fh.flush()
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return False
        self._fh = fh
        self.acquired = True
        return True

    def release(self) -> None:
        if self._fh is None:
            return
        try:
            if sys.platform == "win32":
                import msvcrt

                self._fh.seek(0)
                msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        try:
            self._fh.close()
        except OSError:
            pass
        self._fh = None
        self.acquired = False


def _read_runtime(runtime_path: Path) -> dict:
    try:
        return json.loads(runtime_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _wait_ready(base_url: str, timeout: float = 40.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(base_url + "/readyz", timeout=1.5) as resp:
                if resp.status == 200:
                    return True
        except (OSError, urllib.error.URLError):
            pass
        time.sleep(0.2)
    return False


def _open_external(url: str) -> None:
    try:
        webbrowser.open(url)
    except Exception:
        pass


def _find_app_browser() -> Path | None:
    """找一个 Chromium 内核浏览器，用 --app 模式开无地址栏的独立窗口。

    Windows 10/11 自带 Edge；没有 Edge 时退到 Chrome。这是桌面端的首选外壳：
    渲染、打印/导出 PDF 与浏览器完全一致，也不用额外安装 WebView2 运行时。
    """
    candidates: list[Path] = []
    if sys.platform == "win32":
        pf86 = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
        pf = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        local = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
        candidates = [
            pf86 / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            pf / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            pf / "Google" / "Chrome" / "Application" / "chrome.exe",
            pf86 / "Google" / "Chrome" / "Application" / "chrome.exe",
            local / "Google" / "Chrome" / "Application" / "chrome.exe",
        ]
    elif sys.platform == "darwin":
        candidates = [
            Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
        ]
    else:
        for name in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge"):
            found = shutil.which(name)
            if found:
                candidates.append(Path(found))
    for path in candidates:
        if path.is_file():
            return path
    return None


def _run_app_window(url: str, data_path: Path, log_path: Path) -> bool:
    exe = _find_app_browser()
    if exe is None:
        return False
    profile = data_path / "browser"
    profile.mkdir(parents=True, exist_ok=True)
    cmd = [
        str(exe),
        f"--app={url}",
        f"--user-data-dir={profile}",
        "--window-size=1380,920",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-features=Translate,msEdgeOnRamp",
    ]
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as exc:
        _log(f"应用窗口启动失败（{exc!r}），改用其他方式", log_path)
        return False
    _log(f"应用窗口已启动：{exe.name}", log_path)
    try:
        proc.wait()
    except KeyboardInterrupt:
        pass
    return True


def _run_webview_window(url: str, data_path: Path, log_path: Path) -> bool:
    """没有可用 Chromium 时的备选外壳：pywebview 原生窗口。"""
    try:
        import webview  # type: ignore
    except Exception as exc:
        _log(f"pywebview 不可用：{exc!r}", log_path)
        return False

    class _Api:
        def open_in_browser(self) -> bool:
            _open_external(url)
            return True

        def open_data_dir(self) -> bool:
            _open_path(data_path)
            return True

    try:
        webview.create_window(
            WINDOW_TITLE,
            url,
            width=1380,
            height=920,
            min_size=(1024, 660),
            js_api=_Api(),
            text_select=True,
        )
        storage = data_path / "webview"
        storage.mkdir(parents=True, exist_ok=True)
        webview.start(private_mode=False, storage_path=str(storage))
        return True
    except Exception as exc:
        _log(f"pywebview 窗口启动失败：{exc!r}", log_path)
        return False


def _show_window(url: str, data_path: Path, log_path: Path, *, force_browser: bool) -> None:
    if force_browser:
        _open_external(url)
        _block_until_interrupt()
        return
    if _run_app_window(url, data_path, log_path):
        return
    if _run_webview_window(url, data_path, log_path):
        return
    _log("没有可用的独立窗口外壳，退回系统默认浏览器", log_path)
    _open_external(url)
    _block_until_interrupt()


def _block_until_interrupt() -> None:
    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        pass


def _open_path(path: Path) -> None:
    try:
        if sys.platform == "win32":
            os.startfile(str(path))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            os.system(f'open "{path}"')
        else:
            os.system(f'xdg-open "{path}"')
    except Exception:
        pass


def main(argv: list[str] | None = None) -> int:
    data_path = data_dir()
    log_path = data_path / "desktop.log"
    runtime_path = data_path / "runtime.json"

    # 窗口模式下标准流为 None：必须在 argparse 和 uvicorn 配置日志之前接管。
    _ensure_std_streams(data_path)

    parser = argparse.ArgumentParser(description="简面智能体桌面端")
    parser.add_argument("--browser", action="store_true", help="用系统浏览器代替内置窗口")
    parser.add_argument("--serve-only", action="store_true", help="只启动本地服务，不开窗口")
    parser.add_argument("--port", type=int, default=0, help="固定端口（默认自动挑选空闲端口）")
    args = parser.parse_args(argv)

    lock = _InstanceLock(data_path / "instance.lock")
    if not lock.acquire():
        # 已有实例在跑：直接打开它的地址。
        existing = _read_runtime(runtime_path)
        port = int(existing.get("port") or 0)
        if port:
            url = f"http://127.0.0.1:{port}/"
            _log(f"已有实例在运行，打开 {url}", log_path)
            if args.serve_only:
                print(url)
                return 0
            _show_window(url, data_path, log_path, force_browser=args.browser)
            return 0
        _fatal("简面已经在运行，但找不到它的本地地址。请先在任务栏切换回已打开的窗口。", log_path)
        return 2

    port = args.port or _free_port()
    base_url = f"http://127.0.0.1:{port}"

    # 必须在导入 jianmian 之前设置：Settings 的默认值在实例化时读取环境变量。
    os.environ["HOST"] = "127.0.0.1"
    os.environ["PORT"] = str(port)
    os.environ.setdefault("JIANMIAN_ENV", "local")
    os.environ.setdefault("JIANMIAN_DEBUG", "0")
    os.environ.setdefault("JIANMIAN_RELOAD", "0")
    os.environ.setdefault("WEB_CONCURRENCY", "1")
    os.environ.setdefault("JIANMIAN_ALLOW_LOCAL_MODEL", "1")
    os.environ["JIANMIAN_JOB_DB"] = str(data_path / "jobs.sqlite3")
    os.environ["JIANMIAN_BUDGET_DB"] = str(data_path / "budget.sqlite3")

    # 让 `python scripts/desktop.py` 从任意目录启动都能找到 jianmian 包。
    root = resource_dir()
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

    try:
        import uvicorn

        from jianmian.main import app
    except Exception as exc:
        _fatal(f"启动失败：无法加载应用（{exc}）。详情见 {log_path}", log_path)
        return 1

    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
    )
    thread = threading.Thread(target=server.run, name="jianmian-server", daemon=True)
    thread.start()

    if not _wait_ready(base_url):
        _fatal(f"启动超时：本地服务没有就绪。详情见 {log_path}", log_path)
        server.should_exit = True
        lock.release()
        return 1

    runtime_path.write_text(
        json.dumps({"port": port, "pid": os.getpid()}, ensure_ascii=False), encoding="utf-8"
    )
    _log(f"服务已就绪：{base_url}/  数据目录：{data_path}", log_path)

    try:
        if args.serve_only:
            print(base_url, flush=True)
            try:
                while thread.is_alive():
                    thread.join(timeout=0.5)
            except KeyboardInterrupt:
                pass
        else:
            _show_window(base_url, data_path, log_path, force_browser=args.browser)
    finally:
        server.should_exit = True
        thread.join(timeout=8)
        try:
            runtime_path.unlink(missing_ok=True)
        except OSError:
            pass
        lock.release()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
