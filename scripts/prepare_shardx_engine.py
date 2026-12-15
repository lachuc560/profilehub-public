#!/usr/bin/env python3
"""Unpack and slim an engine archive into build/cache so the Windows installer can carry it.

Two delivery shapes exist (owner question 20/11/2026 — "why not just put it in the file?"):

  * **online**: installer 56 MB, the agent downloads the pinned archive on first use;
  * **offline**: installer ~250 MB with the engine inside, nothing to download, works on an
    isolated LAN and does not depend on the vendor's bucket staying up.

This script builds the cache the offline installer copies:

    python3 scripts/prepare_shardx_engine.py --zip ~/Downloads/ShardX-Windows.zip
    python3 scripts/build_app_windows.py --local --with-engine
"""
from __future__ import annotations

import argparse
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from profilehub.engines.provision import _slim  # noqa: E402  (the same rules the agent applies)
from profilehub.engines.shardx_chromium import VERSION_BY_ARCH  # noqa: E402

CACHE = ROOT / "build" / "cache" / "shardx-engine"


def say(msg: str) -> None:
    print(f"[engine] {msg}", flush=True)


def mb(path: Path) -> float:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) / 1024 / 1024


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--zip", required=True, help="ShardX-Windows.zip (or the macOS archive)")
    parser.add_argument("--arch", default="amd64", choices=("amd64", "arm64"))
    parser.add_argument("--keep-slim-off", action="store_true", help="giữ nguyên mọi locale")
    args = parser.parse_args(argv)

    source = Path(args.zip).expanduser()
    if not source.is_file():
        raise SystemExit(f"không thấy archive: {source}")
    version = VERSION_BY_ARCH[args.arch]
    target = CACHE / version
    if target.exists():
        say(f"đã có {target.relative_to(ROOT)} ({mb(target):.0f} MB), dùng lại")
        return 0
    staging = target.with_suffix(".tmp")
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    say(f"giải nén {source.name} → {staging.relative_to(ROOT)}")
    with zipfile.ZipFile(source) as z:
        z.extractall(staging)
    if not args.keep_slim_off:
        saved = _slim(staging)
        say(f"tỉ lọc {saved // (1024 * 1024)} MB (locale không dùng + SwiftShader)")
    staging.rename(target)
    exe = next((p for p in target.rglob("chrome.exe")), None) or next((p for p in target.rglob("ShardX")), None)
    if exe is None:
        raise SystemExit("archive không có binary engine")
    say(f"xong: {target.relative_to(ROOT)} ({mb(target):.0f} MB) · binary {exe.relative_to(target)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
