r"""The desktop launcher: one process that serves the API and the dashboard, then
shows it in a native window (D4: the packaged application).

The window is a real app window (WKWebView through pywebview), not a browser tab:
the dashboard is local, there is no address bar, and closing the window shuts the
server down. `--browser` keeps the old behaviour for a machine without a display,
and `--headless` runs the server alone (a server install, a CI check).

Why it exists: on a colleague's Mac there is no Vite, no terminal and no venv to
activate. The `.app` starts this module with the bundled Python; it picks a free
port, serves `web/dist` from the same origin as `/api/v1` (so the session and
CSRF cookies are first-party), and opens the default browser.

    ProfileHub --env-file ~/Library/Application\ Support/ProfileHub/profilehub.env
    python -m profilehub.desktop --port 0 --no-browser --check

The environment file is the same one the server uses (`config.load_settings`):
one file per install, mode 0600, never shipped in the bundle and never printed.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

APP_NAME = "ProfileHub"
MAC_ENV = Path.home() / "Library" / "Application Support" / APP_NAME / "profilehub.env"
LINUX_ENV = Path.home() / ".config" / "profilehub" / "profilehub.env"
# Windows keeps per-user data in %LOCALAPPDATA%; the packaged app's README sends the
# person there, so the launcher must look there too (measured 04/11: it looked in
# C:\Windows\system32\config\systemprofile and reported the env file missing).
WINDOWS_ENV = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / APP_NAME / "profilehub.env"


def default_env_file() -> Path:
    if sys.platform == "darwin":
        return MAC_ENV
    if sys.platform == "win32":
        return WINDOWS_ENV
    return LINUX_ENV


def free_port(host: str = "127.0.0.1") -> int:
    with contextlib.closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as s:
        s.bind((host, 0))
        return int(s.getsockname()[1])


def _http_ok(url: str, timeout: float = 1.0) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


def wait_ready(port: int, timeout: float = 30.0) -> bool:
    end = time.time() + timeout
    url = f"http://127.0.0.1:{port}/api/v1/health"
    while time.time() < end:
        if _http_ok(url):
            return True
        time.sleep(0.2)
    return False


def _alert(message: str) -> None:
    """Best effort: a dialog on macOS, stderr elsewhere. A packaged app has no
    terminal, so a silent exit would look like nothing happened."""
    print(message, file=sys.stderr, flush=True)
    if sys.platform == "darwin":
        import subprocess

        subprocess.run(
            [
                "osascript",
                "-e",
                "on run argv\ndisplay alert (item 1 of argv) message (item 2 of argv) as critical\nend run",
                APP_NAME,
                message,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )


def _state_file(name: str) -> Path:
    base = default_env_file().parent
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    return base / name


def running_instance() -> int | None:
    """The port of an app that is already running on this account, if any.

    Double-clicking the icon twice must bring the dashboard forward, not start a
    second server that fails to bind. The port is written at start and checked
    against the API before it is trusted (a stale file is ignored and replaced).
    """
    path = _state_file("port")
    try:
        port = int(path.read_text().strip())
    except (OSError, ValueError):
        return None
    return port if _http_ok(f"http://127.0.0.1:{port}/api/v1/health") else None


def check(env_file: Path) -> int:
    """What a support call needs: does this install have what it takes?"""
    ok = True
    print(f"{APP_NAME} {sys.version.split()[0]} · {sys.platform}")
    if not env_file.exists():
        print(f"env file: MISSING {env_file}")
        ok = False
    else:
        mode = env_file.stat().st_mode & 0o777
        print(f"env file: {env_file}" + ("" if sys.platform == "win32" else f" (mode {mode:o})"))
        # Windows has no POSIX modes (every file reads as 0666); its access control is
        # the folder's ACL, which the installer sets. Checking the bits there is noise.
        if sys.platform != "win32" and mode & 0o077:
            print("  the file must be mode 0600 (chmod 600)")
            ok = False
        try:
            from .config import load_settings

            if env_file is not None:
                os.environ["PROFILEHUB_ENV_FILE"] = str(env_file)
            s = load_settings()
            print(f"database: {s.database_url.split('@')[-1]}")
            if s.master_key_file:
                # Read it, not just check the setting: macOS may block the read (TCC) when the
                # key sits in ~/Documents, and that hangs the server instead of failing.
                s.master_key()
                print(f"master key: readable ({s.master_key_file})")
            else:
                print("master key: missing")
                ok = False
            print(f"s3: {s.s3_endpoint or 'missing'}")
            import psycopg

            with psycopg.connect(s.database_url, connect_timeout=5) as c:
                c.execute("SELECT 1")
            print("postgres: reachable")
        except Exception as exc:  # noqa: BLE001 - this mode exists to report failures
            print(f"config/database: {type(exc).__name__}: {exc}")
            ok = False
    return 0 if ok else 3


def main(argv: list[str]) -> int:
    # A Windows console may be cp1252; a log line in Vietnamese must never kill startup.
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(Exception):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog=APP_NAME)
    parser.add_argument("--port", type=int, default=0, help="0: pick a free port")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--env-file", type=Path, default=None)
    parser.add_argument("--browser", action="store_true", help="open in the default browser instead of a window")
    parser.add_argument("--headless", action="store_true", help="serve only (no window, no browser)")
    parser.add_argument("--no-browser", action="store_true", help="with --browser: do not open anything")
    parser.add_argument("--width", type=int, default=1440)
    parser.add_argument("--height", type=int, default=900)
    parser.add_argument("--check", action="store_true", help="report the install and exit")
    parser.add_argument("--local", action="store_true",
                        help="một máy: tự tạo master key, tự chạy PostgreSQL đi kèm, không cần file env")
    args = parser.parse_args(argv)

    if args.local:
        # A one-PC install: the app makes its own secrets and starts its own database,
        # so there is no env file and no key to paste (local_mode.py).
        from .local_mode import ensure as ensure_local

        ensure_local()
        args.env_file = None
    env_file = (args.env_file or Path(os.environ.get("PROFILEHUB_ENV_FILE") or default_env_file())).expanduser()
    if args.check and not args.local:
        return check(env_file)
    if not args.local and not env_file.exists():
        _alert(f"Thiếu file cấu hình:\n{env_file}\n\nChạy ProfileHub --check sau khi tạo file này (mode 600).")
        return 2

    already = running_instance()
    if already is not None:
        url = f"http://127.0.0.1:{already}/"
        print(f"{APP_NAME} đang chạy ở {url}", flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        return 0

    os.environ["PROFILEHUB_ENV_FILE"] = str(env_file)
    web_dir = os.environ.get("PROFILEHUB_WEB_DIR")
    if web_dir and not Path(web_dir).is_dir():
        _alert(f"Thiếu giao diện đã build: {web_dir}")
        return 2

    port = args.port or free_port(args.host)
    allow_local_origins(port)
    with contextlib.suppress(OSError):
        _state_file("port").write_text(str(port))
    url = f"http://{args.host}:{port}/"

    import uvicorn

    from . import db

    config = uvicorn.Config("profilehub.api.app:create_app", factory=True, host=args.host, port=port,
                            log_level="warning", access_log=False)
    server = uvicorn.Server(config)
    serving = threading.Thread(target=server.run, name="server", daemon=True)
    serving.start()
    if not wait_ready(port):
        _alert(f"Máy chủ không lên sau 30 giây. Xem log:\n{_state_file('app.log')}")
        server.should_exit = True
        return 3

    print(f"{APP_NAME} {url}", flush=True)
    try:
        if args.headless:
            serving.join()
        elif args.browser or not _can_show_window():
            if not args.no_browser:
                webbrowser.open(url)
            serving.join()
        else:
            _run_window(url, args.width, args.height)
    except KeyboardInterrupt:
        pass
    finally:
        server.should_exit = True
        serving.join(timeout=10)
        with contextlib.suppress(Exception):
            db.close_pool()
        if args.local:
            # The bundled PostgreSQL must not outlive the app: a stray server keeps the
            # data directory busy and the next install cannot replace its binaries.
            from .local_mode import stop as stop_local

            with contextlib.suppress(Exception):
                stop_local()
        with contextlib.suppress(OSError):
            state = _state_file("port")
            if state.read_text().strip() == str(port):
                state.unlink()
    return 0


def local_origins(port: int) -> list[str]:
    """The origins this app is served from.

    The window loads `http://127.0.0.1:<port>`, and every mutation carries that
    Origin header. Without adding it to the allowed list, a packaged app inherits
    whatever the env file names (dev defaults for another port) and every login is
    refused with `bad_origin` — measured on 04/11/2026 the first time the window
    was used.
    """
    return [f"http://127.0.0.1:{port}", f"http://localhost:{port}", f"http://[::1]:{port}"]


def allow_local_origins(port: int) -> None:
    named = [o.strip() for o in os.environ.get("PROFILEHUB_ALLOWED_ORIGINS", "").split(",") if o.strip()]
    merged = list(dict.fromkeys([*named, *local_origins(port)]))
    os.environ["PROFILEHUB_ALLOWED_ORIGINS"] = ",".join(merged)


def _can_show_window() -> bool:
    """A display, a macOS session, and pywebview installed. A server has none."""
    if sys.platform not in ("darwin", "win32"):
        return False
    try:
        import webview  # noqa: F401
    except Exception:  # noqa: BLE001 - missing GUI stack is a reason to fall back
        return False
    return True


def _run_window(url: str, width: int, height: int) -> None:
    """The native window; returns when the person closes it."""
    import webview

    webview.create_window(APP_NAME, url, width=width, height=height, min_size=(1024, 700), text_select=True)
    webview.start()


if __name__ == "__main__":  # pragma: no cover - process entry point
    raise SystemExit(main(sys.argv[1:]))
