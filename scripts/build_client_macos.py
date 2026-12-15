#!/usr/bin/env python3
"""Build ProfileHub Desktop Client for macOS (Apple Silicon arm64 & Intel x86_64).

Two modes:
  1) On macOS (or GitHub Actions macOS runner):
       python3 scripts/build_client_macos.py --arch arm64 --dmg
     Produces `build/ProfileHub.app` (signed) and `build/ProfileHub-Client-macos-arm64.dmg`.
  2) On Windows / Linux (portable 1-click installer bundle for Mac users):
       python scripts/build_client_macos.py --portable-installer
     Produces `build/ProfileHub-Client-macOS-installer.zip` containing a self-contained
     `Install-ProfileHub-macOS.command` + payload that assembles `/Applications/ProfileHub.app`
     directly on the target Mac without needing Python, Node.js, or the git repo.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import plistlib
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
APP_NAME = "ProfileHub"
BUNDLE_ID = "vn.profilehub.client"
DEFAULT_SERVER_URL = "https://profilehub.example.com"
PBS_REPO = "astral-sh/python-build-standalone"
PY_SERIES = "cpython-3.12"
PBS_ARCH = {"arm64": "aarch64", "x86_64": "x86_64"}
PBS_PINNED: dict[str, dict[str, str]] = {
    "arm64": {
        "name": "cpython-3.12.16+20261208-aarch64-apple-darwin-install_only.tar.gz",
        "sha256": "2489be68bae32f9537f3eea1942f975db9dde5d7b75da35e94adca97657e3c90",
        "url": "https://github.com/astral-sh/python-build-standalone/releases/download/20261208/cpython-3.12.16%2B20261208-aarch64-apple-darwin-install_only.tar.gz",
    },
    "x86_64": {
        "name": "cpython-3.12.16+20261208-x86_64-apple-darwin-install_only.tar.gz",
        "sha256": "dcac14758f65167cd67741ac7e1ee0b4b280970fed327a4ee79f66e372ff90c0",
        "url": "https://github.com/astral-sh/python-build-standalone/releases/download/20261208/cpython-3.12.16%2B20261208-x86_64-apple-darwin-install_only.tar.gz",
    },
}

CLIENT_DEPS = [
    "aiohttp",
    "httpx",
    "playwright",
    "psutil",
    "cryptography",
    "requests[socks]",
    "psycopg[binary]",
    "tzdata",
    "pywebview>=6.2",
]

LAUNCHER_SH = """#!/bin/sh
# ProfileHub Desktop Client launcher (macOS)
set -eu
HERE=$(cd "$(dirname "$0")/.." && pwd)
RES="$HERE/Resources"
UPD_ROOT="$HOME/Library/Application Support/ProfileHub/client/updates"
VER=$(sed -n 's/.*"version": *"\\([^"]*\\)".*/\\1/p' "$UPD_ROOT/active.json" 2>/dev/null | head -n 1)
if [ -n "$VER" ] && [ -f "$UPD_ROOT/versions/$VER/profilehub/__init__.py" ]; then
  UPD="$UPD_ROOT/versions/$VER"
else
  UPD="$UPD_ROOT/current"
fi
if [ -f "$UPD/profilehub/__init__.py" ]; then
  export PYTHONPATH="$UPD:$RES/py"
else
  export PYTHONPATH="$RES/py"
fi
export PROFILEHUB_WEB_DIR="$RES/web"
export PYTHONDONTWRITEBYTECODE=1
export PYTHONNOUSERSITE=1
export LANG="en_US.UTF-8"
export LC_ALL="en_US.UTF-8"
export PYTHONUTF8=1
LOG="$HOME/Library/Application Support/ProfileHub/client/app.log"
mkdir -p "$(dirname "$LOG")"
if [ -t 1 ]; then
  exec "$RES/python/bin/python3" -m profilehub.desktop_client "$@"
else
  exec "$RES/python/bin/python3" -m profilehub.desktop_client "$@" >>"$LOG" 2>&1
fi
"""

INSTALL_COMMAND = """#!/bin/bash
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"

on_error() {
  echo ""
  echo "  [LOI] Cai dat chua hoan tat (ma loi: $?)."
  echo "  Kiem tra ket noi mang (GitHub/PyPI) roi thu chay lai."
  echo ""
  read -r -p "Nhan Enter de dong..." || true
}
trap on_error ERR

ARCH="$(uname -m)"
if [ "$ARCH" != "arm64" ]; then
  if [ "$(sysctl -n sysctl.proc_translated 2>/dev/null || echo 0)" = "1" ]; then
    ARCH="arm64"
  else
    ARCH="x86_64"
  fi
fi

if [ "$ARCH" = "arm64" ]; then
  PY_URL="https://github.com/astral-sh/python-build-standalone/releases/download/20261208/cpython-3.12.16%2B20261208-aarch64-apple-darwin-install_only.tar.gz"
  PY_SHA="2489be68bae32f9537f3eea1942f975db9dde5d7b75da35e94adca97657e3c90"
else
  PY_URL="https://github.com/astral-sh/python-build-standalone/releases/download/20261208/cpython-3.12.16%2B20261208-x86_64-apple-darwin-install_only.tar.gz"
  PY_SHA="dcac14758f65167cd67741ac7e1ee0b4b280970fed327a4ee79f66e372ff90c0"
fi

echo ""
echo "  ProfileHub Desktop Client - Cai dat cho macOS ($ARCH)"
echo "  ----------------------------------------------------"
echo ""

WORKDIR="$(mktemp -d /tmp/ph-macos-install.XXXXXX)"
trap 'rm -rf "$WORKDIR"' EXIT

PY_TAR="$WORKDIR/python.tar.gz"
echo "[install] Dang tai Python nhung (khong can Xcode/Homebrew)..."
curl -fL --retry 3 --connect-timeout 20 -o "$PY_TAR" "$PY_URL"
ACTUAL_SHA="$(shasum -a 256 "$PY_TAR" | awk '{print $1}')"
if [ "$ACTUAL_SHA" != "$PY_SHA" ]; then
  echo "[install] SHA-256 Python khong khop ($ACTUAL_SHA != $PY_SHA)"
  exit 1
fi

mkdir -p "$WORKDIR/bootstrap-py"
tar -xzf "$PY_TAR" -C "$WORKDIR/bootstrap-py"
BOOT_PY="$WORKDIR/bootstrap-py/python/bin/python3"

"$BOOT_PY" "$HERE/build_client_macos.py" \\
  --arch "$ARCH" \\
  --python-dir "$WORKDIR/bootstrap-py/python" \\
  --from-payload "$HERE/payload" \\
  --defaults-file "$HERE/client.defaults.json" \\
  --output-dir "$WORKDIR"

pkill -f "ProfileHub.app/Contents/Resources/python" 2>/dev/null || true
sleep 1

DEST="/Applications/ProfileHub.app"
echo "[install] Dang cai dat vao $DEST..."
if [ -w "/Applications" ]; then
  rm -rf "$DEST"
  mv "$WORKDIR/ProfileHub.app" "$DEST"
else
  DEST="$HOME/Applications/ProfileHub.app"
  mkdir -p "$HOME/Applications"
  rm -rf "$DEST"
  mv "$WORKDIR/ProfileHub.app" "$DEST"
fi

xattr -dr com.apple.quarantine "$DEST" >/dev/null 2>&1 || true
CLIENT_STATE="$HOME/Library/Application Support/ProfileHub/client"
rm -rf "$CLIENT_STATE/updates" 2>/dev/null || true
if [ -f "$CLIENT_STATE/client.json" ] && grep -qE "legacy.example.invalid" "$CLIENT_STATE/client.json" 2>/dev/null; then
  rm -f "$CLIENT_STATE/client.json" 2>/dev/null || true
fi
echo ""
echo "  Hoan tat! Ung dung da duoc cai tai: $DEST"
echo "  Dang mo ProfileHub..."
open "$DEST"
"""

UNINSTALL_COMMAND = """#!/bin/bash
set -euo pipefail
pkill -f "ProfileHub.app/Contents/Resources/python" 2>/dev/null || true
REMOVED=0
for APP in "/Applications/ProfileHub.app" "$HOME/Applications/ProfileHub.app"; do
  if [ -d "$APP" ]; then
    rm -rf "$APP"
    echo "Da go: $APP"
    REMOVED=1
  fi
done
if [ "$REMOVED" -eq 0 ]; then
  echo "Khong tim thay ProfileHub.app trong /Applications hoac ~/Applications."
fi
echo "Du lieu nguoi dung & nhan trinh duyet van duoc giu lai tai:"
echo "  $HOME/Library/Application Support/ProfileHub"
read -r -p "Nhan Enter de dong..." || true
"""

README_MACOS = """ProfileHub Desktop Client cho macOS (Apple Silicon M1-M4 & Intel)
==================================================================

Cài đặt nhanh 1 chạm (không cần Python, không cần Xcode hay Homebrew):
1. Giải nén file .zip này trên máy Mac.
2. Nhấn chuột phải vào file `Install-ProfileHub-macOS.command` -> chọn `Open` (Mở).
   (Nếu macOS báo cảnh báo nhà phát triển chưa xác định: vào System Settings -> Privacy & Security -> Open Anyway).
3. Chờ ~1 phút để trình cài đặt tự tải Python nhúng và dựng `/Applications/ProfileHub.app`,
   sau đó ứng dụng ProfileHub sẽ tự mở lên!

Lưu ý:
- Lần đầu đăng nhập, ứng dụng tự tải nhân mặc định **Aliasmode Chromium 159** (và **Aliasmode Firefox 159**
  ở nền) từ GitHub Releases về `~/Library/Application Support/ProfileHub/engines`.
- Hỗ trợ cả máy Mac chip Apple Silicon (arm64) và Intel (x86_64).
- Có thể đổi địa chỉ máy chủ kết nối bất kỳ lúc nào trong mục:
  Cài đặt -> Ứng dụng máy tính (Desktop Client).
- Hướng dẫn test chi tiết theo 3 tài khoản & proxy có sẵn: xem file `HUONG_DAN_TEST_MACOS.md`.
- Log chạy ứng dụng nằm tại: `~/Library/Application Support/ProfileHub/client/app.log`.
"""


def say(msg: str) -> None:
    print(f"[build-mac-client] {msg}", flush=True)


def _compute_code_version(pkg_root: Path) -> str:
    backend_dir = ROOT / "backend"
    if backend_dir.is_dir() and str(backend_dir) not in sys.path:
        sys.path.insert(0, str(backend_dir))
    try:
        from profilehub.services.client_update import build_bundle

        return build_bundle(pkg_root).version
    except Exception:  # noqa: BLE001
        return ""


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, text=True, capture_output=True, **kw)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-10:]
        raise SystemExit(f"{' '.join(cmd)} -> {proc.returncode}\n" + "\n".join(tail))
    return proc


def pbs_asset(arch: str) -> tuple[str, str, str]:
    pinned = PBS_PINNED.get(arch)
    if pinned is not None:
        return pinned["url"], pinned["name"], pinned["sha256"]
    pbs_arch = PBS_ARCH.get(arch, arch)
    headers = {"User-Agent": "ProfileHub-Builder", "Accept": "application/vnd.github+json"}
    gh_token = os.environ.get("GITHUB_TOKEN", "").strip()
    if gh_token:
        headers["Authorization"] = f"Bearer {gh_token}"
    req = urllib.request.Request(f"https://api.github.com/repos/{PBS_REPO}/releases/latest", headers=headers)
    with urllib.request.urlopen(req, timeout=30) as r:
        release = json.load(r)
    wanted = f"{PY_SERIES}.16"
    pick = next(
        (
            a
            for a in release["assets"]
            if a["name"].startswith(wanted) and f"-{pbs_arch}-apple-darwin-install_only.tar.gz" in a["name"]
        ),
        None,
    )
    if pick is None:
        pick = next(
            (
                a
                for a in release["assets"]
                if a["name"].startswith(PY_SERIES) and f"-{pbs_arch}-apple-darwin-install_only.tar.gz" in a["name"]
            ),
            None,
        )
    if pick is None:
        raise SystemExit(f"no {PY_SERIES} {pbs_arch} build in {PBS_REPO} release {release['tag_name']}")
    digest = (pick.get("digest") or "").removeprefix("sha256:")
    if len(digest) != 64:
        raise SystemExit(f"{pick['name']}: release thiếu sha256 digest")
    return pick["browser_download_url"], pick["name"], digest


def verify_sha256(path: Path, expected: str, label: str) -> None:
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != expected:
        raise SystemExit(f"{label}: sha256 sai\n  có: {digest}\n  mong đợi: {expected}\n  file: {path}")
    say(f"{label}: sha256 ok")


def ensure_python(resources: Path, arch: str, cache_dir: Path, *, python_dir: Path | None = None) -> Path:
    target = resources / "python"
    if (target / "bin" / "python3").exists():
        return target
    if python_dir is not None and (python_dir / "bin" / "python3").exists():
        shutil.copytree(python_dir, target, symlinks=True)
        return target
    url, name, digest = pbs_asset(arch)
    cache_dir.mkdir(parents=True, exist_ok=True)
    tar = cache_dir / name
    if not tar.exists():
        say(f"tải {name}")
        urllib.request.urlretrieve(url, tar)
    verify_sha256(tar, digest, name)
    tmp = cache_dir / "pbs-extract"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    with tarfile.open(tar) as t:
        t.extractall(tmp)
    inner = next(tmp.iterdir())
    shutil.move(str(inner), str(target))
    shutil.rmtree(tmp, ignore_errors=True)
    return target


def install_deps(python: Path) -> None:
    say("cài thư viện client vào bundle")
    run(
        [
            str(python / "bin" / "python3"),
            "-m",
            "pip",
            "install",
            "-q",
            "--no-warn-script-location",
            "--disable-pip-version-check",
            *CLIENT_DEPS,
        ]
    )


def write_plist(contents: Path, version: str) -> None:
    plist = {
        "CFBundleName": APP_NAME,
        "CFBundleDisplayName": APP_NAME,
        "CFBundleIdentifier": BUNDLE_ID,
        "CFBundleExecutable": APP_NAME,
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": version,
        "CFBundleVersion": version,
        "LSMinimumSystemVersion": "12.0",
        "NSHighResolutionCapable": True,
        "LSApplicationCategoryType": "public.app-category.business",
        "NSHumanReadableCopyright": "ProfileHub",
        "CFBundleIconFile": "AppIcon",
        "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
    }
    with open(contents / "Info.plist", "wb") as f:
        plistlib.dump(plist, f)


def assemble(
    *,
    version: str,
    arch: str,
    identity: str | None,
    stage: Path,
    payload_dir: Path | None,
    defaults_file: Path | None,
    server_url: str,
    cache_dir: Path,
    python_dir: Path | None = None,
) -> Path:
    app = stage / f"{APP_NAME}.app"
    shutil.rmtree(app, ignore_errors=True)
    contents = app / "Contents"
    (contents / "MacOS").mkdir(parents=True)
    resources = contents / "Resources"
    resources.mkdir()

    python = ensure_python(resources, arch, cache_dir, python_dir=python_dir)
    install_deps(python)

    say("chép backend + dashboard + persona library")
    if payload_dir is not None:
        shutil.copytree(payload_dir / "profilehub", resources / "py" / "profilehub")
        shutil.copytree(payload_dir / "web", resources / "web")
        if (payload_dir / "vendor" / "shardx").is_dir():
            shutil.copytree(payload_dir / "vendor" / "shardx", resources / "vendor" / "shardx")
        icon = payload_dir / "AppIcon.icns"
    else:
        shutil.copytree(
            ROOT / "backend" / "profilehub",
            resources / "py" / "profilehub",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        dist = ROOT / "web" / "dist"
        if not (dist / "index.html").is_file():
            raise SystemExit("thiếu web/dist — chạy `npm run build` trong profilehub/web trước")
        shutil.copytree(dist, resources / "web")
        vendor = ROOT / "vendor" / "shardx"
        if vendor.is_dir():
            shutil.copytree(
                vendor,
                resources / "vendor" / "shardx",
                ignore=shutil.ignore_patterns("engine", "downloads"),
            )
        icon = ROOT / "assets" / "AppIcon.icns"

    if defaults_file and defaults_file.is_file():
        shutil.copy2(defaults_file, resources / "client.defaults.json")
    else:
        pkg_src = payload_dir / "profilehub" if payload_dir is not None else ROOT / "backend" / "profilehub"
        code_ver = _compute_code_version(pkg_src)
        (resources / "client.defaults.json").write_text(
            json.dumps({"server_url": server_url.rstrip("/"), "code_version": code_ver}, indent=2) + "\n",
            encoding="utf-8",
        )

    if icon.is_file():
        shutil.copy2(icon, resources / "AppIcon.icns")

    launcher = contents / "MacOS" / APP_NAME
    launcher.write_text(LAUNCHER_SH, encoding="utf-8", newline="\n")
    launcher.chmod(0o755)
    write_plist(contents, version)

    run(["xattr", "-cr", str(app)])
    say("ký ứng dụng (ad-hoc nếu không có --identity)")
    sign_cmd = (
        ["codesign", "--force", "--deep", "--options", "runtime", "--sign", identity, str(app)]
        if identity
        else ["codesign", "--force", "--deep", "--sign", "-", str(app)]
    )
    try:
        run(sign_cmd)
        run(["codesign", "--verify", "--deep", "--strict", str(app)])
    except SystemExit as exc:
        if identity:
            raise
        say(f"cảnh báo codesign ad-hoc (tiếp tục cài đặt): {exc}")
    return app


def build_portable_installer(server_url: str) -> Path:
    BUILD.mkdir(parents=True, exist_ok=True)
    stage = BUILD / "ProfileHub-Client-macOS-installer"
    shutil.rmtree(stage, ignore_errors=True)
    pkg_root = stage / "ProfileHub-macOS"
    payload = pkg_root / "payload"
    payload.mkdir(parents=True)

    shutil.copytree(
        ROOT / "backend" / "profilehub",
        payload / "profilehub",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    dist = ROOT / "web" / "dist"
    if not (dist / "index.html").is_file():
        raise SystemExit("thiếu web/dist — chạy `npm run build` trong profilehub/web trước")
    shutil.copytree(dist, payload / "web")

    vendor = ROOT / "vendor" / "shardx"
    if vendor.is_dir():
        shutil.copytree(
            vendor,
            payload / "vendor" / "shardx",
            ignore=shutil.ignore_patterns("engine", "downloads"),
        )
    icon = ROOT / "assets" / "AppIcon.icns"
    if icon.is_file():
        shutil.copy2(icon, payload / "AppIcon.icns")

    (pkg_root / "client.defaults.json").write_text(
        json.dumps(
            {
                "server_url": server_url.rstrip("/"),
                "code_version": _compute_code_version(ROOT / "backend" / "profilehub"),
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (pkg_root / "README-MACOS.txt").write_text(README_MACOS, encoding="utf-8", newline="\n")
    (pkg_root / "build_client_macos.py").write_text(
        Path(__file__).read_text(encoding="utf-8"),
        encoding="utf-8",
        newline="\n",
    )
    cmd_file = pkg_root / "Install-ProfileHub-macOS.command"
    cmd_file.write_text(INSTALL_COMMAND, encoding="utf-8", newline="\n")
    uninst_file = pkg_root / "Uninstall-ProfileHub-macOS.command"
    uninst_file.write_text(UNINSTALL_COMMAND, encoding="utf-8", newline="\n")
    mac_guide = ROOT / "docs" / "HUONG_DAN_TEST_MACOS.md"
    if mac_guide.is_file():
        (pkg_root / "HUONG_DAN_TEST_MACOS.md").write_text(mac_guide.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")

    out_zip = BUILD / "ProfileHub-Client-macOS-installer.zip"
    if out_zip.exists():
        out_zip.unlink()

    say(f"đang nén {out_zip.name}...")
    with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for path in sorted(pkg_root.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(stage).as_posix()
            info = zipfile.ZipInfo(rel)
            info.create_system = 3
            if path.name.endswith((".command", ".sh", ".py")):
                info.external_attr = (0o100755 & 0xFFFF) << 16
            else:
                info.external_attr = (0o100644 & 0xFFFF) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, path.read_bytes())

    size_mb = out_zip.stat().st_size / (1024 * 1024)
    say(f"hoàn tất {out_zip} ({size_mb:.1f} MB)")
    return out_zip


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build ProfileHub Desktop Client for macOS")
    parser.add_argument(
        "--arch",
        default="arm64" if platform.machine() == "arm64" else "x86_64",
        choices=("arm64", "x86_64"),
    )
    parser.add_argument("--version", default="0.1.0")
    parser.add_argument("--server-url", default=DEFAULT_SERVER_URL)
    parser.add_argument("--identity", default=None)
    parser.add_argument("--zip", action="store_true")
    parser.add_argument("--dmg", action="store_true")
    parser.add_argument("--portable-installer", action="store_true")
    parser.add_argument("--from-payload", type=Path, default=None)
    parser.add_argument("--defaults-file", type=Path, default=None)
    parser.add_argument("--python-dir", type=Path, default=None)
    parser.add_argument("--output-dir", type=Path, default=None)
    args = parser.parse_args(argv)

    if args.portable_installer:
        build_portable_installer(args.server_url)
        return 0

    if sys.platform != "darwin":
        raise SystemExit(
            "build .app/.dmg trực tiếp chỉ chạy trên macOS; trên Windows dùng --portable-installer"
        )

    out_dir = (args.output_dir or BUILD).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    cache_dir = out_dir / "cache"
    stage = Path(tempfile.mkdtemp(prefix="ph-mac-client-"))
    try:
        app_staged = assemble(
            version=args.version,
            arch=args.arch,
            identity=args.identity,
            stage=stage,
            payload_dir=args.from_payload,
            defaults_file=args.defaults_file,
            server_url=args.server_url,
            cache_dir=cache_dir,
            python_dir=args.python_dir,
        )
        final_app = out_dir / f"{APP_NAME}.app"
        shutil.rmtree(final_app, ignore_errors=True)
        shutil.move(str(app_staged), str(final_app))
    finally:
        shutil.rmtree(stage, ignore_errors=True)

    say(f"xong {final_app}")
    if args.zip:
        archive = shutil.make_archive(
            str(out_dir / f"{APP_NAME}-Client-macos-{args.arch}"),
            "zip",
            root_dir=final_app.parent,
            base_dir=final_app.name,
        )
        say(f"zip: {archive}")
    if args.dmg:
        dmg_path = out_dir / f"{APP_NAME}-Client-macos-{args.arch}.dmg"
        if dmg_path.exists():
            dmg_path.unlink()
        dmg_stage = Path(tempfile.mkdtemp(prefix="ph-dmg-"))
        try:
            shutil.copytree(final_app, dmg_stage / final_app.name, symlinks=True)
            os.symlink("/Applications", dmg_stage / "Applications")
            run(
                [
                    "hdiutil",
                    "create",
                    "-volname",
                    APP_NAME,
                    "-srcfolder",
                    str(dmg_stage),
                    "-ov",
                    "-format",
                    "UDZO",
                    str(dmg_path),
                ]
            )
            say(f"dmg: {dmg_path}")
        finally:
            shutil.rmtree(dmg_stage, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
