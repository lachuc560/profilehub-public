#!/usr/bin/env python3
"""Build the Windows package: a folder you can copy to a Windows machine and run.

Same shape as the macOS .app — one directory, its own Python, the backend, the built
dashboard — because the agent runs on a person's own PC (ADR-006) and must not need an
installer or a developer toolchain:

    build/ProfileHub-windows-x64.zip
      ProfileHub.exe        small launcher (compiled with the .NET compiler on Windows,
                            see scripts/win_launcher.cs — built by this script when a
                            Windows host is available, otherwise Check.cmd still works)
      Check.cmd             prints the install diagnostics and pauses
      python\\               CPython 3.12 embeddable + every dependency wheel
      app\\profilehub       the backend
      app\\web              the built dashboard
      env.example

Why the embeddable distribution: it needs no installer and no admin rights, which is
what a staff PC looks like. Wheels are unpacked into `Lib\\site-packages` because the
embeddable build has no pip.

    python3 scripts/build_app_windows.py            # uses web/dist, rebuilds nothing
    python3 scripts/build_app_windows.py --zip-only
"""
from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
CACHE = BUILD / "cache"
STAGE_NAME = "ProfileHub"
PY_VERSION = "3.12.10"
PY_URL = f"https://www.python.org/ftp/python/{PY_VERSION}/python-{PY_VERSION}-embed-amd64.zip"
# sha256 of python-3.12.10-embed-amd64.zip, measured from the cached archive on 20/11/2026.
PY_SHA256 = "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3"

# Everything the desktop agent imports at run time. uvicorn[standard] resolves to
# uvloop only on POSIX; pip picks the Windows wheels for the rest.
DEPS = [
    # Top level only: pip resolves the closure for win_amd64 itself, so a package that
    # grows a new dependency (fastapi -> opentelemetry, pydantic -> typing-inspection)
    # cannot leave the bundle half-installed. Markers evaluate for the target platform,
    # so uvloop is skipped on Windows as it should be.
    "fastapi", "uvicorn", "psycopg[binary]", "psycopg-pool", "argon2-cffi", "pyotp",
    "cryptography", "boto3", "requests[socks]", "python-multipart",
    # the window needs pythonnet on Windows (it was silently missing, so the window fell
    # back to the default browser); tzdata for zoneinfo, psutil for the agent.
    "pythonnet", "tzdata", "psutil",
]
# pywebview's own dependency chain (proxy_tools, bottle) has no wheels at all, so a
# `--only-binary` resolve picks the ancient 2.1. These are fetched separately.
PYWEBVIEW = "pywebview==6.2.1"
SDIST_ONLY = ("proxy_tools", "bottle")
WHEEL_ARGS = ["--only-binary=:all:", "--platform", "win_amd64", "--python-version", "3.12",
              "--implementation", "cp", "--abi", "cp312", "-q"]

ENV_EXAMPLE = """\
# ProfileHub on Windows — copy to %LOCALAPPDATA%\\ProfileHub\\profilehub.env
# Never commit this file, never paste it into chat.
PROFILEHUB_ENV=dev
PROFILEHUB_DATABASE_URL=postgresql://USER:PASSWORD@127.0.0.1:55432/profilehub
PROFILEHUB_MASTER_KEY_FILE=C:\\\\Users\\\\<you>\\\\AppData\\\\Local\\\\ProfileHub\\\\master.key
PROFILEHUB_ALLOWED_ORIGINS=http://127.0.0.1
PROFILEHUB_COOKIE_SECURE=false
PROFILEHUB_S3_ENDPOINT=http://127.0.0.1:58333
PROFILEHUB_S3_ACCESS_KEY=
PROFILEHUB_S3_SECRET_KEY=
PROFILEHUB_S3_BUCKET=profilehub-dev
"""

LAUNCHER_CS = r"""// ProfileHub.exe — start the app without a console window.
// Built on a Windows machine with the .NET Framework compiler (no extra tooling):
//   %WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe /nologo /target:winexe
//       /out:ProfileHub.exe win_launcher.cs
using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

static class Launcher
{
    [STAThread]
    static void Main(string[] args)
    {
        string root = Path.GetDirectoryName(Application.ExecutablePath);
        string python = Path.Combine(root, "python", "pythonw.exe");
        string app = Path.Combine(root, "app");
        // __LOCAL__ : a one-PC install starts its own database and makes its own key.
        var psi = new ProcessStartInfo(python, "-m profilehub.desktop __LOCAL__ " + string.Join(" ", args));
        psi.WorkingDirectory = app;
        psi.UseShellExecute = false;
        psi.EnvironmentVariables["PYTHONPATH"] = app;
        psi.EnvironmentVariables["PROFILEHUB_WEB_DIR"] = Path.Combine(app, "web");
        psi.EnvironmentVariables["PYTHONDONTWRITEBYTECODE"] = "1";
        try { Process.Start(psi); }
        catch (Exception e)
        {
            MessageBox.Show("Không mở được ProfileHub.\n" + e.Message, "ProfileHub",
                            MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }
}
"""

CHECK_CMD = """@echo off
setlocal
cd /d "%~dp0"
set PYTHONPATH=%~dp0app
set PROFILEHUB_WEB_DIR=%~dp0app\\web
"%~dp0python\\python.exe" -m profilehub.desktop --check %*
echo.
pause
"""

RUN_CMD = """@echo off
setlocal
cd /d "%~dp0"
set PYTHONPATH=%~dp0app
set PROFILEHUB_WEB_DIR=%~dp0app\\web
start "" "%~dp0python\\pythonw.exe" -m profilehub.desktop %*
"""

INSTALL_CMD = r"""@echo off
setlocal EnableExtensions
title ProfileHub — cai dat
set "SRC=%~dp0"
set "DEST=%LOCALAPPDATA%\Programs\ProfileHub"

echo.
echo   ProfileHub — cai dat cho %USERNAME%
echo   -----------------------------------
echo   Dich: %DEST%
echo.

if not exist "%SRC%ProfileHub.exe" (
  echo   Thieu ProfileHub.exe trong goi. Dung lai goi cai dat.
  pause & exit /b 2
)

echo [1/4] copy files...
robocopy "%SRC%." "%DEST%" /E /NFL /NDL /NJH /NJS /NP >nul
if errorlevel 8 ( echo   Copy loi. & pause & exit /b 3 )

echo [2/4] shortcut Desktop + Start Menu...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$d='%DEST%\ProfileHub.exe';" ^
  "$ws=New-Object -ComObject WScript.Shell;" ^
  "$sm=Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs';" ^
  "New-Item -ItemType Directory -Force -Path $sm | Out-Null;" ^
  "New-Item -ItemType Directory -Force -Path ([Environment]::GetFolderPath('Desktop')) | Out-Null;" ^
  "foreach($p in @([Environment]::GetFolderPath('Desktop'), $sm)){ $s=$ws.CreateShortcut((Join-Path $p 'ProfileHub.lnk')); $s.TargetPath=$d; $s.WorkingDirectory=Split-Path $d; $s.IconLocation=$d; $s.Save() }"

echo [3/4] cau hinh...
if not exist "%LOCALAPPDATA%\ProfileHub\profilehub.env" (
  if not exist "%LOCALAPPDATA%\ProfileHub" mkdir "%LOCALAPPDATA%\ProfileHub"
  copy "%DEST%\env.example" "%LOCALAPPDATA%\ProfileHub\profilehub.env" >nul
  echo   Da tao %LOCALAPPDATA%\ProfileHub\profilehub.env - dien DATABASE_URL / master key truoc khi dung.
)

echo [4/4] dang ky go cai...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$k='HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\ProfileHub';" ^
  "New-Item -Path $k -Force | Out-Null;" ^
  "New-ItemProperty -Path $k -Name DisplayName -Value 'ProfileHub' -Force | Out-Null;" ^
  "New-ItemProperty -Path $k -Name DisplayVersion -Value '0.1.0' -Force | Out-Null;" ^
  "New-ItemProperty -Path $k -Name InstallLocation -Value '%DEST%' -Force | Out-Null;" ^
  "New-ItemProperty -Path $k -Name DisplayIcon -Value '%DEST%\ProfileHub.exe' -Force | Out-Null;" ^
  "New-ItemProperty -Path $k -Name UninstallString -Value '%DEST%\UNINSTALL.cmd' -Force | Out-Null"

echo.
echo   Xong. Mo ProfileHub bang icon ngoai Desktop.
echo   Kiem tra cai dat: chay CHECK.cmd trong %DEST%
echo.
choice /C YN /M "Mo ProfileHub ngay"
if errorlevel 2 goto :eof
start "" "%DEST%\ProfileHub.exe"
"""

UNINSTALL_CMD = r"""@echo off
setlocal
title ProfileHub — go cai dat
set "DEST=%LOCALAPPDATA%\Programs\ProfileHub"
echo Go ProfileHub khoi may nay?
echo   Chuong trinh: %DEST%
echo   Du lieu (env, master key, log): %LOCALAPPDATA%\ProfileHub  -- KHONG bi xoa
choice /C YN /M "Xac nhan go"
if errorlevel 2 goto :eof
del "%USERPROFILE%\Desktop\ProfileHub.lnk" 2>nul
del "%APPDATA%\Microsoft\Windows\Start Menu\Programs\ProfileHub.lnk" 2>nul
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\ProfileHub" /f >nul 2>&1
timeout /t 1 >nul
rmdir /S /Q "%DEST%"
echo Da go. Du lieu nguoi dung van con o %LOCALAPPDATA%\ProfileHub
pause
"""

README = """ProfileHub for Windows
======================

1. Copy this folder somewhere permanent, e.g. C:\\ProfileHub.
2. Copy env.example to %LOCALAPPDATA%\\ProfileHub\\profilehub.env and fill it in
   (database, master key, S3). Put master.key next to it. Never commit that file.
3. Double-click INSTALL.cmd once — it copies the app to
   %LOCALAPPDATA%\Programs\ProfileHub, makes a Desktop shortcut and registers
   an entry under "Apps & features". After that, start it from the shortcut.
4. Trouble: run Check.cmd, it prints what is missing and stays open.

Notes
-----
- Needs Microsoft Edge WebView2 (installed on Windows 10/11 by default).
- The agent must run inside the signed-in user's session, not as a service:
  a service has no desktop, so the browser window cannot open.
- Logs: %LOCALAPPDATA%\\ProfileHub\\app.log
"""


def say(msg: str) -> None:
    print(f"[build] {msg}", flush=True)


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, text=True, capture_output=True, **kw)
    if proc.returncode:
        raise SystemExit(f"command failed: {' '.join(cmd)}\n{proc.stdout[-2000:]}\n{proc.stderr[-2000:]}")
    return proc


def download(url: str, dest: Path) -> Path:
    if dest.exists() and dest.stat().st_size > 1_000_000:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    say(f"tải {url.rsplit('/', 1)[-1]}")
    with urllib.request.urlopen(url, timeout=180) as r, dest.open("wb") as f:
        shutil.copyfileobj(r, f)
    return dest


LOCK = ROOT / "scripts" / "windows-wheels.lock"


def _project(spec: str) -> str:
    """`psycopg[binary]` -> `psycopg`: extras are not part of a wheel filename, and using
    the raw string in a glob made `[binary]` a character class (review 20/11, item 3)."""
    import re

    return re.split(r"[\[<>=!~ ]", spec.strip(), maxsplit=1)[0].lower().replace("-", "_")


def verify_sha256(path: Path, expected: str, label: str) -> None:
    import hashlib

    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != expected:
        raise SystemExit(f"{label}: sha256 sai\n  có:    {digest}\n  mong đợi: {expected}\n"
                         f"  file: {path}\nxoá file đó rồi chạy lại nếu đây là bản tải hỏng.")
    say(f"{label}: sha256 ok")


def read_lock() -> dict[str, str]:
    """name==version -> sha256, from scripts/windows-wheels.lock (one line per wheel)."""
    pins: dict[str, str] = {}
    if not LOCK.exists():
        return pins
    for line in LOCK.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        spec, _, digest = line.partition(" ")
        pins[spec.strip()] = digest.strip().split("=")[-1]
    return pins


def _wheel_spec(wheel: Path) -> str:
    name, version = wheel.name.split("-")[:2]
    return f"{name}=={version}".replace("_", "-").lower()


def wheelhouse(*, refresh: bool = False, verify: bool = True) -> Path:
    """Resolve the Windows wheel set from scratch, then check it against the lock.

    A stale house is what produced two psycopg versions in one bundle; the resolve now
    always starts empty, and every wheel must match its pinned sha256 before it is used."""
    house = CACHE / "wheels-win64"
    if refresh or not house.is_dir() or not any(house.glob("*.whl")):
        shutil.rmtree(house, ignore_errors=True)
        house.mkdir(parents=True, exist_ok=True)
        say(f"resolve {len(DEPS)} wheel cho win_amd64 (xoá wheelhouse cũ trước)")
        run([sys.executable, "-m", "pip", "download", *WHEEL_ARGS, "-d", str(house), *DEPS])
        say(f"thêm {PYWEBVIEW} (không kéo phụ thuộc) và wheel dựng tại chỗ: {', '.join(SDIST_ONLY)}")
        run([sys.executable, "-m", "pip", "download", *WHEEL_ARGS, "--no-deps", "-d", str(house), PYWEBVIEW])
        run([sys.executable, "-m", "pip", "wheel", "--no-deps", "-q", "-w", str(house), *SDIST_ONLY])
    if not verify:
        return house
    pins = read_lock()
    if not pins:
        say("CẢNH BÁO: chưa có windows-wheels.lock — chạy `--lock-wheels` để ghim sha256")
        return house
    for wheel in sorted(house.glob("*.whl")):
        spec = _wheel_spec(wheel)
        if spec not in pins:
            raise SystemExit(f"wheel không có trong lock: {spec} ({wheel.name})")
        verify_sha256(wheel, pins[spec], f"wheel {spec}")
    return house


def write_lock(house: Path) -> None:
    import hashlib

    lines = ["# Generated by scripts/build_app_windows.py --lock-wheels. Every wheel the",
             "# Windows bundle installs, pinned by sha256; the build refuses anything else."]
    for wheel in sorted(house.glob("*.whl")):
        digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
        lines.append(f"{_wheel_spec(wheel)} sha256={digest}")
    LOCK.write_text("\n".join(lines) + "\n", encoding="utf-8")
    say(f"lock: {LOCK.relative_to(ROOT)} ({len(lines) - 2} wheel)")


def patch_pth(python_dir: Path) -> None:
    """The embeddable build ships a `._pth` that disables site and ignores PYTHONPATH."""
    pth = next(python_dir.glob("python*._pth"), None)
    if pth is None:
        raise SystemExit("không thấy python*._pth trong bản embeddable")
    # Keep what the distribution ships on the path (the stdlib zip), then add ours:
    # dropping python312.zip makes Python die with "No module named 'encodings'".
    lines = ["python312.zip", ".", "Lib\\site-packages", "..\\app", "import site"]
    pth.write_text("\n".join(lines) + "\n", encoding="utf-8")


def build(stage: Path, *, local: bool = False, with_engine: bool = False,
          refresh_wheels: bool = False) -> None:
    embed = download(PY_URL, CACHE / f"python-{PY_VERSION}-embed-amd64.zip")
    verify_sha256(embed, PY_SHA256, f"Python {PY_VERSION} embeddable")
    say("giải nén Python embeddable")
    python_dir = stage / "python"
    with zipfile.ZipFile(embed) as z:
        z.extractall(python_dir)

    say("giải nén wheel vào Lib\\site-packages")
    site = python_dir / "Lib" / "site-packages"
    site.mkdir(parents=True, exist_ok=True)
    for wheel in sorted(wheelhouse(refresh=refresh_wheels).glob("*.whl")):
        with zipfile.ZipFile(wheel) as z:
            z.extractall(site)
    patch_pth(python_dir)

    say("copy backend + dashboard")
    app = stage / "app"
    shutil.copytree(ROOT / "backend" / "profilehub", app / "profilehub",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    dist = ROOT / "web" / "dist"
    if not dist.is_dir():
        raise SystemExit("thiếu web/dist — chạy `pnpm build` trong web/ trước")
    shutil.copytree(dist, app / "web")
    # The captured-device library the ShardX engine paints (220 personas + the audit
    # allow-list). 3 MB, MIT; the engine binary itself is provisioned on first use.
    vendor = ROOT / "vendor" / "shardx"
    if vendor.is_dir():
        shutil.copytree(vendor, app / "vendor" / "shardx",
                        ignore=shutil.ignore_patterns("engine", "downloads"))
        say(f"kèm thư viện persona ({len(list((app / 'vendor/shardx/fingerprints').glob('*.json')))} file)")
    else:
        say("CẢNH BÁO: thiếu vendor/shardx — engine ShardX sẽ không có persona")

    (stage / "env.example").write_text(ENV_EXAMPLE, encoding="utf-8")
    (stage / "README-WINDOWS.txt").write_text(README, encoding="utf-8")
    (stage / "CHECK.cmd").write_text(CHECK_CMD, encoding="utf-8")
    (stage / "RUN.cmd").write_text(RUN_CMD, encoding="utf-8")
    (stage / "win_launcher.cs").write_text(
        LAUNCHER_CS.replace("__LOCAL__", "--local" if local else "").replace("  --local  ", " "),
        encoding="utf-8", newline="\n")
    (stage / "CHECK.cmd").write_text(CHECK_CMD.replace("-m profilehub.desktop --check",
                                                       "-m profilehub.desktop --check" + (" --local" if local else "")),
                                     encoding="utf-8")
    if with_engine:
        import re

        source = (ROOT / "backend" / "profilehub" / "engines" / "shardx_chromium.py").read_text(encoding="utf-8")
        match = re.search(r'"amd64":\s*"([0-9.]+)"', source)
        if match is None:
            raise SystemExit("không đọc được phiên bản engine amd64 trong shardx_chromium.py")
        version = match.group(1)
        engine = BUILD / "cache" / "shardx-engine" / version
        if not engine.is_dir():
            raise SystemExit(f"thiếu {engine} — chạy scripts/prepare_shardx_engine.py --zip <archive> trước")
        shutil.copytree(engine, stage / "engine" / version)
        say(f"kèm engine ShardX {version} (offline, "
            f"{sum(f.stat().st_size for f in (stage / 'engine').rglob('*') if f.is_file()) // 1024 // 1024} MB)")
    if local:
        pg = BUILD / "cache" / "pgsql"
        if not pg.is_dir():
            raise SystemExit("thiếu build/cache/pgsql — chép PostgreSQL đã lược bớt vào đó trước")
        say(f"kèm PostgreSQL ({sum(f.stat().st_size for f in pg.rglob('*') if f.is_file()) // 1024 // 1024} MB)")
        shutil.copytree(pg, stage / "pgsql")
    (stage / "INSTALL.cmd").write_text(INSTALL_CMD, encoding="utf-8")
    (stage / "UNINSTALL.cmd").write_text(UNINSTALL_CMD, encoding="utf-8")
    icon = ROOT / "assets" / "AppIcon.ico"
    if icon.exists():
        shutil.copy2(icon, stage / "AppIcon.ico")
    # A launcher built once on Windows is shipped, so the person never needs csc.
    prebuilt = ROOT / "build" / "ProfileHub.exe"
    if prebuilt.exists():
        shutil.copy2(prebuilt, stage / "ProfileHub.exe")
        say("kèm ProfileHub.exe đã build sẵn")
    else:
        say("chưa có build/ProfileHub.exe — gói vẫn cài được nhưng phải biên dịch bằng csc")


def make_zip(stage: Path, out: Path) -> None:
    if out.exists():
        out.unlink()
    say(f"nén {out.name}")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for path in sorted(stage.rglob("*")):
            if path.is_file():
                z.write(path, Path(STAGE_NAME) / path.relative_to(stage))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--zip-only", action="store_true", help="dùng thư mục stage đã có")
    parser.add_argument("--refresh-wheels", action="store_true",
                        help="xoá wheelhouse rồi resolve lại (dùng khi lock thay đổi)")
    parser.add_argument("--lock-wheels", action="store_true",
                        help="resolve lại wheel rồi ghi scripts/windows-wheels.lock")
    parser.add_argument("--with-engine", action="store_true",
                        help="nhét engine ShardX đã tỉ lọc vào gói (offline, ~+385 MB)")
    parser.add_argument("--local", action="store_true",
                        help="bản một máy: kèm PostgreSQL, không cần env, không cần key")
    args = parser.parse_args(argv)
    BUILD.mkdir(exist_ok=True)
    if args.lock_wheels:
        write_lock(wheelhouse(refresh=True, verify=False))
        return 0
    stage = BUILD / f"{STAGE_NAME}-windows-x64"
    if not args.zip_only:
        shutil.rmtree(stage, ignore_errors=True)
        stage.mkdir(parents=True)
    build(stage, local=args.local, with_engine=args.with_engine, refresh_wheels=args.refresh_wheels)
    out = BUILD / f"{STAGE_NAME}-windows-x64.zip"
    make_zip(stage, out)
    size = out.stat().st_size / 1024 / 1024
    say(f"xong {out} ({size:.0f} MB)")
    print("\nTrên máy Windows:")
    print(f"  1. giải nén {out.name} → C:\\ProfileHub")
    print("  2. copy env.example → %LOCALAPPDATA%\\ProfileHub\\profilehub.env, điền DB + master key")
    print("  3. chạy INSTALL.cmd (một lần) để cài + tạo shortcut; ProfileHub.exe đã có trong gói")
    print("     (nếu muốn tự biên dịch lại:")
    print("     %WINDIR%\\Microsoft.NET\\Framework64\\v4.0.30319\\csc.exe /nologo /target:winexe "
          "/out:ProfileHub.exe win_launcher.cs")
    print("  4. chạy CHECK.cmd để xem chẩn đoán, rồi RUN.cmd hoặc ProfileHub.exe")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
