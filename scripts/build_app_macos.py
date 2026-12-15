#!/usr/bin/env python3
"""Build `ProfileHub.app` for macOS (D4): one double-clickable bundle that runs the
control plane and the dashboard, with Python inside — the colleague needs no
terminal, no venv and no Node.

What goes in:

  Contents/MacOS/ProfileHub            launcher (shell -> bundled python -m profilehub.desktop)
  Contents/Resources/python/           python-build-standalone 3.12 (arm64 or x86_64)
  Contents/Resources/py/profilehub/    this backend
  Contents/Resources/web/              web/dist (the dashboard the API serves)
  Contents/Resources/env.example       the variables to copy into the env file
  Contents/Info.plist                  bundle identity, icon, minimum macOS

Not in the bundle, ever: `~/.secrets/profilehub.env`, `.dev/`, DATABASE_URL with a
password, cookies, the master key. The app reads them from
`~/Library/Application Support/ProfileHub/profilehub.env` (mode 0600) at start.

    python3 scripts/build_app_macos.py                 # arm64, ad-hoc signed
    python3 scripts/build_app_macos.py --arch x86_64   # Intel Mac
    python3 scripts/build_app_macos.py --skip-web      # reuse web/dist

Codesign: an ad-hoc signature (`codesign -s -`) is enough for this Mac and for
Gatekeeper on another Mac after the user allows it once; a distribute-to-the-company
build wants a Developer ID certificate and notarisation (`--identity "Developer ID
Application: ..."`), which needs Sabo's Apple account.
"""

from __future__ import annotations

import argparse
import json
import platform
import plistlib
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
APP_NAME = "ProfileHub"
BUNDLE_ID = "vn.profilehub.app"
PBS_REPO = "astral-sh/python-build-standalone"
PY_SERIES = "cpython-3.12"
APP_DEPS = ["fastapi", "uvicorn[standard]", "pydantic", "psycopg[binary]", "psycopg-pool", "argon2-cffi",
            "pyotp", "cryptography", "boto3", "requests[socks]", "python-multipart",
            # the native window (WKWebView on macOS): the dashboard is not a browser tab
            "pywebview>=6.2"]

ENV_EXAMPLE = """\
# ProfileHub — copy to ~/Library/Application Support/ProfileHub/profilehub.env, chmod 600.
# Never commit this file, never paste it into chat.
PROFILEHUB_ENV=dev
PROFILEHUB_DATABASE_URL=postgresql://USER:PASSWORD@127.0.0.1:55432/profilehub
PROFILEHUB_MASTER_KEY_FILE=/absolute/path/to/master.key
PROFILEHUB_ALLOWED_ORIGINS=http://127.0.0.1
PROFILEHUB_COOKIE_SECURE=false
PROFILEHUB_S3_ENDPOINT=http://127.0.0.1:58333
PROFILEHUB_S3_ACCESS_KEY=
PROFILEHUB_S3_SECRET_KEY=
PROFILEHUB_S3_BUCKET=profilehub-dev
"""


def say(msg: str) -> None:
    print(f"[build] {msg}", flush=True)


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, text=True, capture_output=True, **kw)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-8:]
        raise SystemExit(f"{' '.join(cmd)} -> {proc.returncode}\n" + "\n".join(tail))
    return proc


# The bundle names follow the Mac's own: python-build-standalone says aarch64 where
# `platform.machine()` says arm64.
PBS_ARCH = {"arm64": "aarch64", "x86_64": "x86_64"}


def pbs_asset(arch: str) -> tuple[str, str, str]:
    """(url, filename, sha256) of the interpreter for this arch.

    The digest comes from the release asset metadata and is verified after the download:
    a truncated or swapped tarball must never end up inside the .app (review 20/11)."""
    arch = PBS_ARCH.get(arch, arch)
    with urllib.request.urlopen(f"https://api.github.com/repos/{PBS_REPO}/releases/latest", timeout=30) as r:
        release = json.load(r)
    wanted = f"{PY_SERIES}.16"  # the series the code targets; any 3.12.x works
    pick = next((a for a in release["assets"]
                 if a["name"].startswith(wanted) and f"-{arch}-apple-darwin-install_only.tar.gz" in a["name"]), None)
    if pick is None:  # tolerate a newer patch release
        pick = next((a for a in release["assets"]
                     if a["name"].startswith(PY_SERIES) and f"-{arch}-apple-darwin-install_only.tar.gz" in a["name"]), None)
    if pick is None:
        raise SystemExit(f"no {PY_SERIES} {arch} build in {PBS_REPO} release {release['tag_name']}")
    digest = (pick.get("digest") or "").removeprefix("sha256:")
    if len(digest) != 64:
        raise SystemExit(f"{pick['name']}: the release publishes no sha256 digest; refusing an unverifiable build")
    return pick["browser_download_url"], pick["name"], digest


def verify_sha256(path: Path, expected: str, label: str) -> None:
    import hashlib

    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != expected:
        raise SystemExit(f"{label}: sha256 sai\n  có: {digest}\n  mong đợi: {expected}\n  file: {path}")
    say(f"{label}: sha256 ok")


def ensure_python(resources: Path, arch: str) -> Path:
    target = resources / "python"
    if (target / "bin" / "python3").exists():
        say("dùng lại Resources/python")
        return target
    url, name, digest = pbs_asset(arch)
    tar = BUILD / name
    if not tar.exists():
        say(f"tải {name}")
        urllib.request.urlretrieve(url, tar)
    verify_sha256(tar, digest, name)
    tmp = BUILD / "pbs"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    with tarfile.open(tar) as t:
        t.extractall(tmp)
    inner = next(tmp.iterdir())  # cpython-3.12.16+…-install_only/
    shutil.move(str(inner), str(target))
    shutil.rmtree(tmp, ignore_errors=True)
    return target


def install_deps(python: Path) -> None:
    say("cài thư viện vào bundle")
    run([str(python / "bin" / "python3"), "-m", "pip", "install", "-q", "--no-warn-script-location",
         "--disable-pip-version-check", *APP_DEPS])


def build_web() -> Path:
    dist = ROOT / "web" / "dist"
    if not (dist / "index.html").exists():
        raise SystemExit("web/dist thiếu; chạy: cd web && pnpm install && pnpm build")
    return dist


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
        # The dashboard is served over http on loopback; WKWebView applies App
        # Transport Security to loads and shows a blank window without this.
        "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
    }
    with open(contents / "Info.plist", "wb") as f:
        plistlib.dump(plist, f)


LAUNCHER = """#!/bin/sh
# ProfileHub launcher: bundled Python, bundled dashboard, no terminal needed.
set -eu
HERE=$(cd "$(dirname "$0")/.." && pwd)
RES="$HERE/Resources"
export PYTHONPATH="$RES/py"
export PROFILEHUB_WEB_DIR="$RES/web"
export PYTHONDONTWRITEBYTECODE=1
export PYTHONNOUSERSITE=1
# Launched from Finder there is no terminal: keep a log the user can send in a
# support message. A terminal run keeps printing where the person can see it.
LOG="$HOME/Library/Application Support/ProfileHub/app.log"
if [ -t 1 ]; then
  exec "$RES/python/bin/python3" -m profilehub.desktop "$@"
else
  mkdir -p "$(dirname "$LOG")"
  exec "$RES/python/bin/python3" -m profilehub.desktop "$@" >>"$LOG" 2>&1
fi
"""


def assemble(version: str, arch: str, identity: str | None, stage: Path) -> Path:
    # Build off iCloud Drive: a bundle inside ~/Documents picks up
    # com.apple.fileprovider / FinderInfo attributes and codesign refuses those.
    app = stage / f"{APP_NAME}.app"
    shutil.rmtree(app, ignore_errors=True)
    contents = app / "Contents"
    (contents / "MacOS").mkdir(parents=True)
    resources = contents / "Resources"
    resources.mkdir()

    python = ensure_python(resources, arch)
    install_deps(python)

    say("copy backend + dashboard")
    shutil.copytree(ROOT / "backend" / "profilehub", resources / "py" / "profilehub",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copytree(build_web(), resources / "web")
    (resources / "env.example").write_text(ENV_EXAMPLE)
    icon = ROOT / "assets" / "AppIcon.icns"
    if icon.exists():
        shutil.copy2(icon, resources / "AppIcon.icns")
    else:
        say("chưa có assets/AppIcon.icns (chạy scripts/make_icon.py)")

    launcher = contents / "MacOS" / APP_NAME
    launcher.write_text(LAUNCHER)
    launcher.chmod(0o755)
    write_plist(contents, version)

    # Finder copies resource forks / FinderInfo onto the bundle; codesign refuses those.
    run(["xattr", "-cr", str(app)])
    say("ký (ad-hoc nếu không có --identity)")
    if identity:
        run(["codesign", "--force", "--deep", "--options", "runtime", "--sign", identity, str(app)])
    else:
        run(["codesign", "--force", "--deep", "--sign", "-", str(app)])
    run(["codesign", "--verify", "--deep", "--strict", str(app)])
    return app


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--arch", default="arm64" if platform.machine() == "arm64" else "x86_64",
                        choices=("arm64", "x86_64"))
    parser.add_argument("--version", default="0.1.0")
    parser.add_argument("--identity", default=None,
                        help='Developer ID cho bản phát cho công ty: "Developer ID Application: ..."')
    parser.add_argument("--zip", action="store_true", help="nén .app thành .zip để gửi nội bộ")
    args = parser.parse_args(argv)

    if sys.platform != "darwin":
        raise SystemExit("script này chỉ dựng .app trên macOS; bản Windows xem docs/plan/PACKAGING.md")
    BUILD.mkdir(exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix="ph-build-"))
    try:
        app_staged = assemble(args.version, args.arch, args.identity, stage)
        final = BUILD / f"{APP_NAME}.app"
        shutil.rmtree(final, ignore_errors=True)
        shutil.move(str(app_staged), str(final))
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    app = final
    # Displayed in decimal MB (what Finder shows for the bundle on disk).
    size = int(run(["du", "-sk", str(app)]).stdout.split()[0]) / 1000
    say(f"xong {app} ({size:.0f} MB)")
    if args.zip:
        archive = shutil.make_archive(str(BUILD / f"{APP_NAME}-{args.version}-{args.arch}"), "zip",
                                      root_dir=app.parent, base_dir=app.name)
        say(f"zip: {archive}")
    print("\nChạy thử:")
    print(f'  "{app}/Contents/MacOS/{APP_NAME}" --check')
    print(f'  open "{app}"')
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
