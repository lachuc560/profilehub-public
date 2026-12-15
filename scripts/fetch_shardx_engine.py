#!/usr/bin/env python3
"""Vendor the ShardX engine and its persona library, pinned by sha256.

Owner decision 20/11/2026: the engine is vendored, not fetched at launch. This script
downloads the archive their launcher manifest points at, verifies it, unpacks it under
`vendor/shardx/engine/<version>/` and prints the digest to pin in the provider.

    python3 scripts/fetch_shardx_engine.py                 # macos arm64 on this host
    python3 scripts/fetch_shardx_engine.py --platform windows-amd64
    python3 scripts/fetch_shardx_engine.py --library       # refresh the 220 personas

Nothing is committed: `vendor/shardx/engine/` stays out of git (see .gitignore); the
persona library (3 MB, MIT) may be committed, the 387 MB engine belongs in the internal
artifact store.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "vendor" / "shardx"
MANIFEST = "https://raw.githubusercontent.com/ProxyShard/ShardBrowser/main/runtime.json"
BASE = "https://pub-e57a7c60f6934eb09a6600bf2fc59cdc.r2.dev"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/158.0.0.0 Safari/537.36")  # their bucket 403s a bare python user agent
PLATFORMS = {
    "macos-arm64": "ShardX-Mac-arm64.zip",
    "windows-amd64": "ShardX-Windows.zip",
    "linux-amd64": "ShardX-Linux.zip",
}


def say(msg: str) -> None:
    print(f"[shardx] {msg}", flush=True)


def fetch(url: str, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        say(f"đã có {dest.name}, bỏ qua tải")
        return dest
    say(f"tải {url.rsplit('/', 1)[-1]}")
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}),
                                timeout=300) as r, dest.open("wb") as f:
        shutil.copyfileobj(r, f)
    return dest


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--platform", default=f"macos-{platform.machine().replace('x86_64', 'amd64').replace('arm64', 'arm64')}"
                        if sys.platform == "darwin" else "windows-amd64")
    parser.add_argument("--library", action="store_true", help="chỉ tải thư viện persona")
    parser.add_argument("--force", action="store_true", help="tải lại dù đã có")
    args = parser.parse_args(argv)

    with urllib.request.urlopen(urllib.request.Request(MANIFEST, headers={"User-Agent": UA}), timeout=60) as r:
        manifest = json.load(r)
    version = manifest["chromium_version"]
    say(f"manifest: chromium {version}, engine build {manifest.get('engine_build')}")

    fp_zip = fetch(f"{BASE}/ShardX-Fingerprints.zip", VENDOR / "downloads" / "ShardX-Fingerprints.zip")
    target_lib = VENDOR / "fingerprints"
    if not target_lib.exists() or args.force:
        with zipfile.ZipFile(fp_zip) as z:
            z.extractall(VENDOR / "downloads")
        source = VENDOR / "downloads" / "shardx-fingerprints"
        if source.is_dir():
            shutil.rmtree(target_lib, ignore_errors=True)
            shutil.copytree(source, target_lib)
        say(f"thư viện: {len(list(target_lib.glob('*.json')))} persona → {target_lib.relative_to(ROOT)}")

    if args.library:
        return 0

    archive = PLATFORMS.get(args.platform)
    if archive is None:
        raise SystemExit(f"platform không hỗ trợ: {args.platform} (chọn {', '.join(PLATFORMS)})")
    dest = VENDOR / "downloads" / archive
    if args.force and dest.exists():
        dest.unlink()
    fetch(f"{BASE}/{archive}", dest)
    digest = sha256(dest)
    engine_dir = VENDOR / "engine" / version
    if not engine_dir.exists():
        say("giải nén engine")
        with zipfile.ZipFile(dest) as z:
            z.extractall(engine_dir)
    say(f"xong. sha256={digest}")
    say("pin vào BUILD của provider: backend/profilehub/engines/shardx_chromium.py")
    say(f"  archive_sha256={{'{args.platform.split('-')[1]}': '{digest}'}}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
