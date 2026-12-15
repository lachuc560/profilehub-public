#!/usr/bin/env python3
"""Bring up the local DEV environment on a fresh Mac/Linux box (D5-1).

Idempotent: every step checks first and reuses what is already there, so it can
be re-run after a reboot or a partial install. It never prints a secret — only
paths and the state of each piece.

What it does, in order:
  1. Postgres 16 in Docker `ph-pg-dev`   -> 127.0.0.1:55432
  2. SeaweedFS S3 in Docker `ph-s3-dev`  -> 127.0.0.1:58333 (bucket `profilehub-dev`)
  3. `.dev/` (mode 0700): `profilehub.env`, `master.key`, `s3.json`, dev logins
  4. `backend/.venv` with the `engines,store,dev` extras
  5. `web/node_modules` via pnpm
  6. migrations + the first admin (password written to a 0600 file, never shown)

    python3.12 scripts/dev_setup.py
    python3.12 scripts/dev_setup.py --skip-install     # only the containers + .dev
    python3.12 scripts/dev_setup.py --reset-env        # regenerate .dev/profilehub.env

The fingerprint-chromium build (fpc 148) is not downloaded here: its URL and
sha256 live in docs/HANDOFF.md §4 and runtime/engines.lock. Pass --fetch-engine
to download and verify it into `.dev/engines/` (macOS arm64 only).
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import platform
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEV = ROOT / ".dev"
PG_NAME, S3_NAME = "ph-pg-dev", "ph-s3-dev"
PG_PORT, S3_PORT = 55432, 58333
PG_IMAGE = "postgres:16-alpine"
S3_IMAGE = "chrislusf/seaweedfs:latest"
DEV_DB = "profilehub"
TEST_DB = "profilehub_test"
BUCKET = "profilehub-dev"
S3_ACTIONS = ["Admin", "Read", "Write", "List", "Tagging"]
FPC_URL = ("https://github.com/adryfish/fingerprint-chromium/releases/download/148.0.7778.215/"
           "ungoogled-chromium_148.0.7778.215-1.1_macos.dmg")
FPC_SHA256 = "b72f091e2e1a7583eed389c4b8e3534ed355e568af8c8bbf8fc30a25e23ca679"

VENV = ROOT / "backend" / ".venv"


def say(msg: str) -> None:
    print(f"[dev_setup] {msg}", flush=True)


def fail(msg: str, code: int = 1) -> int:
    print(f"[dev_setup] LỖI: {msg}", file=sys.stderr, flush=True)
    return code


def run(cmd: list[str], *, cwd: Path | None = None, check: bool = True, env: dict | None = None,
        quiet: bool = False) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, cwd=str(cwd) if cwd else None, env=env, text=True,
                          capture_output=True)
    if check and proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-6:]
        raise RuntimeError(f"{' '.join(cmd)} -> exit {proc.returncode}\n" + "\n".join(tail))
    if not quiet and proc.stdout.strip():
        for line in proc.stdout.strip().splitlines()[-3:]:
            say(f"  {line}")
    return proc


def docker(*args: str, check: bool = True, quiet: bool = False) -> subprocess.CompletedProcess:
    if shutil.which("docker") is None:
        raise RuntimeError("không thấy docker trong PATH (cần Docker Desktop)")
    return run(["docker", *args], check=check, quiet=quiet)


def docker_ok() -> bool:
    return docker("info", "--format", "{{.ServerVersion}}", check=False, quiet=True).returncode == 0


def container_status(name: str) -> str | None:
    """running | exited | created | paused | None (absent)."""
    proc = docker("inspect", "-f", "{{.State.Status}}", name, check=False, quiet=True)
    return proc.stdout.strip() if proc.returncode == 0 else None


def container_env(name: str) -> dict[str, str]:
    # quiet: this output holds the DEV password; it must never reach the log.
    proc = docker("inspect", "-f", "{{json .Config.Env}}", name, quiet=True)
    return dict(item.split("=", 1) for item in json.loads(proc.stdout.strip()) if "=" in item)


def container_binds(name: str) -> list[str]:
    proc = docker("inspect", "-f", "{{json .HostConfig.Binds}}", name, quiet=True)
    raw = proc.stdout.strip()
    return json.loads(raw) if raw and raw != "null" else []


def http_answers(url: str) -> bool:
    """True when something HTTP answers, whatever the status code (S3 answers 403
    before a bucket exists; that still means the store is up)."""
    import urllib.error
    import urllib.request

    try:
        urllib.request.urlopen(url, timeout=3).close()
        return True
    except urllib.error.HTTPError:
        return True
    except Exception:  # noqa: BLE001 - connection refused / DNS / reset all mean "not yet"
        return False


def start_or_create(name: str, create: list[str], ready) -> None:
    status = container_status(name)
    if status is None:
        say(f"tạo container {name}")
        docker("run", "-d", "--name", name, *create)
        status = "running"
    elif status != "running":
        say(f"khởi động lại container {name} (đang {status})")
        docker("start", name)
    else:
        say(f"container {name} đã chạy")
    end = time.time() + 90
    while time.time() < end:
        if ready():
            return
        time.sleep(1)
    raise RuntimeError(f"{name} không sẵn sàng sau 90 giây (xem: docker logs {name})")


# --------------------------------------------------------------------------- Postgres

def ensure_postgres() -> dict[str, str]:
    need_create = container_status(PG_NAME) is None
    if need_create:
        pw = secrets.token_urlsafe(24)
        start_or_create(
            PG_NAME,
            ["-e", "POSTGRES_USER=ph", "-e", f"POSTGRES_PASSWORD={pw}", "-e", f"POSTGRES_DB={DEV_DB}",
             "-p", f"127.0.0.1:{PG_PORT}:5432", "-v", f"{PG_NAME}-data:/var/lib/postgresql/data",
             "--restart", "unless-stopped", PG_IMAGE],
            lambda: docker("exec", PG_NAME, "pg_isready", "-U", "ph", "-d", DEV_DB, check=False).returncode == 0,
        )
    else:
        start_or_create(PG_NAME, [], lambda: docker("exec", PG_NAME, "pg_isready", "-U", "ph", "-d", DEV_DB,
                                                    check=False).returncode == 0)
    env = container_env(PG_NAME)
    user = env.get("POSTGRES_USER", "ph")
    password = env.get("POSTGRES_PASSWORD")
    if not password:
        raise RuntimeError(f"{PG_NAME} không có POSTGRES_PASSWORD trong env; tạo lại container")
    for db in (DEV_DB, TEST_DB):
        exists = docker("exec", PG_NAME, "psql", "-U", user, "-d", "postgres", "-tAc",
                        f"SELECT 1 FROM pg_database WHERE datname = '{db}'", check=False).stdout.strip()
        if exists != "1":
            say(f"tạo database {db}")
            docker("exec", PG_NAME, "psql", "-U", user, "-d", "postgres", "-c", f'CREATE DATABASE "{db}"')
    return {"user": user, "password": password}


# --------------------------------------------------------------------------- S3

def ensure_s3() -> dict[str, str]:
    s3_config = DEV / "s3.json"
    # Credentials only rotate together with the container: the bucket and the objects
    # in it belong to the previous key, so a missing container means a new key.
    if s3_config.exists() and container_status(S3_NAME) is None:
        s3_config.unlink()
    if not s3_config.exists():
        creds = {"accessKey": "ph" + secrets.token_hex(8), "secretKey": secrets.token_urlsafe(30)}
        write_private(s3_config, json.dumps(
            {"identities": [{"name": "profilehub", "credentials": [creds], "actions": S3_ACTIONS}]}, indent=2) + "\n")
        say("ghi .dev/s3.json (0600)")
    else:
        creds = json.loads(s3_config.read_text())["identities"][0]["credentials"][0]

    want_bind = f"{s3_config}:/etc/s3.json:ro"
    status = container_status(S3_NAME)
    if status is not None and want_bind not in container_binds(S3_NAME):
        # A container cannot change its bind mounts; keep the old one for its data
        # instead of deleting it, and put the documented name on the new one.
        legacy = f"{S3_NAME}-legacy-{time.strftime('%Y%m%d%H%M%S')}"
        say(f"container {S3_NAME} đang mount file khác; đổi tên thành {legacy} rồi tạo mới")
        docker("rename", S3_NAME, legacy)
        docker("stop", legacy, check=False)
        status = None
    if status is None:
        start_or_create(
            S3_NAME,
            ["-p", f"127.0.0.1:{S3_PORT}:8333", "-v", want_bind, "--restart", "unless-stopped", S3_IMAGE,
             # The test suite makes a collection per workspace, which fills the default
             # 7×30 MB volumes and then every upload fails with "No writable volumes"
             # (hit twice on 20/11). Unlimited volumes, 1 GB each.
             "server", "-s3", "-s3.port=8333", "-s3.config=/etc/s3.json", "-dir=/data",
             "-volume.max=0", "-master.volumeSizeLimitMB=1024"],
            lambda: http_answers(f"http://127.0.0.1:{S3_PORT}/"),
        )
    return {"endpoint": f"http://127.0.0.1:{S3_PORT}", **creds}


# --------------------------------------------------------------------------- .dev

def write_private(path: Path, data: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(data)
    os.chmod(path, 0o600)


def write_env(pg: dict[str, str], s3: dict[str, str], reset: bool) -> Path:
    env_file = DEV / "profilehub.env"
    if env_file.exists() and not reset:
        say(".dev/profilehub.env đã có (giữ nguyên; --reset-env để tạo lại)")
        return env_file
    base = f"postgresql://{pg['user']}:{pg['password']}@127.0.0.1:{PG_PORT}"
    text = "\n".join([
        "# Local DEV only (generated by scripts/dev_setup.py). Never commit; never paste into chat.",
        "PROFILEHUB_ENV=dev",
        f"PROFILEHUB_DATABASE_URL={base}/{DEV_DB}",
        f"PROFILEHUB_TEST_DATABASE_URL={base}/{TEST_DB}",
        f"PROFILEHUB_MASTER_KEY_FILE={DEV / 'master.key'}",
        f"PROFILEHUB_STATE_DIR={DEV / 'state'}",
        "PROFILEHUB_ALLOWED_ORIGINS=http://localhost:5174,http://127.0.0.1:5174",
        f"PROFILEHUB_S3_ENDPOINT={s3['endpoint']}",
        f"PROFILEHUB_S3_ACCESS_KEY={s3['accessKey']}",
        f"PROFILEHUB_S3_SECRET_KEY={s3['secretKey']}",
        f"PROFILEHUB_S3_BUCKET={BUCKET}",
        "",
    ])
    write_private(env_file, text)
    say("ghi .dev/profilehub.env (0600)")
    return env_file


def ensure_master_key() -> Path:
    key_file = DEV / "master.key"
    if key_file.exists():
        say("giữ .dev/master.key hiện có")
        return key_file
    write_private(key_file, base64.b64encode(secrets.token_bytes(32)).decode() + "\n")
    say("sinh .dev/master.key (32 byte, base64, 0600)")
    return key_file


def dev_settings_env(env_file: Path) -> dict[str, str]:
    return {**os.environ, "PROFILEHUB_ENV_FILE": str(env_file), "PYTHONPATH": str(ROOT / "backend")}


# --------------------------------------------------------------------------- installs

def python312() -> str:
    for cand in ("python3.12", "/opt/homebrew/bin/python3.12", "/usr/local/bin/python3.12",
                 "/Users/loveminsu/.local/bin/python3.12"):
        path = shutil.which(cand) if "/" not in cand else (cand if Path(cand).exists() else None)
        if path:
            out = subprocess.run([path, "-c", "import sys; print('%d.%d' % sys.version_info[:2])"],
                                 capture_output=True, text=True).stdout.strip()
            if out == "3.12":
                return path
    raise RuntimeError("cần Python 3.12 (pyproject: >=3.12,<3.13); cài bằng: brew install python@3.12")


def ensure_venv() -> Path:
    if not (VENV / "bin" / "python").exists():
        py = python312()
        say(f"tạo backend/.venv bằng {py}")
        run([py, "-m", "venv", str(VENV)])
    say("cài backend (extras: engines, store, dev)")
    run([str(VENV / "bin" / "python"), "-m", "pip", "install", "-q", "--upgrade", "pip", "setuptools", "wheel"])
    run([str(VENV / "bin" / "python"), "-m", "pip", "install", "-q", "-e", f"{ROOT / 'backend'}[engines,store,dev]"])
    return VENV


def ensure_web() -> None:
    if shutil.which("pnpm") is None:
        raise RuntimeError("không thấy pnpm (npm i -g pnpm@11.25.0)")
    if (ROOT / "web" / "node_modules").exists():
        say("web/node_modules đã có; cập nhật theo lockfile")
    else:
        say("pnpm install cho web/")
    run(["pnpm", "install", "--frozen-lockfile"], cwd=ROOT / "web")


# --------------------------------------------------------------------------- DB + admin

def migrate(env: dict[str, str]) -> None:
    say("chạy migration + đăng ký engine build")
    run([str(VENV / "bin" / "python"), "-m", "profilehub.cli", "migrate"], cwd=ROOT / "backend", env=env)


def ensure_admin(env: dict[str, str]) -> Path:
    login = DEV / "dev-admin.login"
    code = ("import sys, json, psycopg\n"
            "from psycopg.rows import dict_row\n"
            "from profilehub.config import load_settings\n"
            "s = load_settings()\n"
            "with psycopg.connect(s.database_url, row_factory=dict_row) as c:\n"
            "    n = c.execute(\"SELECT count(*) AS n FROM operator WHERE role = 'admin'\").fetchone()['n']\n"
            "print(n)\n")
    out = run([str(VENV / "bin" / "python"), "-c", code], cwd=ROOT / "backend", env=env).stdout.strip()
    if login.exists() or out.splitlines()[-1:] != ["0"]:
        say("đã có admin (giữ nguyên .dev/dev-admin.login nếu có)")
        return login
    password = secrets.token_urlsafe(18)
    password_file = DEV / "dev-admin.password"
    write_private(password_file, password + "\n")
    run([str(VENV / "bin" / "python"), "-m", "profilehub.cli", "create-admin", "--email", "admin@profilehub.dev",
         "--name", "Sabo", "--password-file", str(password_file)], cwd=ROOT / "backend", env=env)
    write_private(login, json.dumps({"email": "admin@profilehub.dev", "password_file": str(password_file)},
                                    indent=2) + "\n")
    say("tạo admin admin@profilehub.dev (mật khẩu ở .dev/dev-admin.password, 0600, không in ra)")
    return login


def ensure_bucket(env: dict[str, str]) -> None:
    code = ("import os\n"
            "from profilehub.config import load_settings\n"
            "s = load_settings()\n"
            "s.object_store().ensure_bucket()\n"
            "print('bucket ok:', s.s3_bucket)\n")
    run([str(VENV / "bin" / "python"), "-c", code], cwd=ROOT / "backend", env=env)


def fetch_engine() -> None:
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise RuntimeError("bản fpc 148 dựng sẵn ở đây chỉ có macOS arm64; bản khác xem runtime/engines.lock")
    import hashlib
    import urllib.request

    target_dir = DEV / "engines" / "fpc-148-macos"
    if (target_dir / "Chromium.app").exists():
        say("đã có .dev/engines/fpc-148-macos/Chromium.app")
        return
    target_dir.mkdir(parents=True, exist_ok=True)
    dmg = target_dir / "fpc148.dmg"
    say("tải fingerprint-chromium 148 (macOS arm64)")
    urllib.request.urlretrieve(FPC_URL, dmg)
    digest = hashlib.sha256(dmg.read_bytes()).hexdigest()
    if digest != FPC_SHA256:
        dmg.unlink()
        raise RuntimeError("sha256 của bản tải về không khớp engines.lock; đã xoá file")
    run(["hdiutil", "attach", str(dmg), "-nobrowse", "-mountpoint", str(target_dir / "mnt")])
    try:
        run(["ditto", str(target_dir / "mnt" / "Chromium.app"), str(target_dir / "Chromium.app")])
    finally:
        run(["hdiutil", "detach", str(target_dir / "mnt"), "-quiet"], check=False)
        dmg.unlink(missing_ok=True)
    say("xong .dev/engines/fpc-148-macos/Chromium.app")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Dựng môi trường DEV ProfileHub trên máy mới.")
    parser.add_argument("--skip-install", action="store_true", help="chỉ dựng container và .dev/")
    parser.add_argument("--skip-web", action="store_true", help="bỏ qua pnpm install")
    parser.add_argument("--reset-env", action="store_true", help="tạo lại .dev/profilehub.env")
    parser.add_argument("--fetch-engine", action="store_true", help="tải fpc 148 vào .dev/engines (macOS arm64)")
    args = parser.parse_args(argv)

    os.umask(0o077)
    DEV.mkdir(mode=0o700, exist_ok=True)
    os.chmod(DEV, 0o700)

    if not docker_ok():
        return fail("Docker Desktop chưa chạy. Mở Docker Desktop rồi chạy lại.")
    say(f"Docker {docker('version', '--format', '{{.Server.Version}}', quiet=True).stdout.strip()}")

    pg = ensure_postgres()
    s3 = ensure_s3()
    env_file = write_env(pg, s3, args.reset_env)
    ensure_master_key()

    if not args.skip_install:
        ensure_venv()
        if not args.skip_web:
            ensure_web()
        env = dev_settings_env(env_file)
        migrate(env)
        ensure_bucket(env)
        ensure_admin(env)

    if args.fetch_engine:
        fetch_engine()

    say("sẵn sàng. Lệnh tiếp theo:")
    print("  cd backend && PYTHONPATH=. .venv/bin/python -m pytest -q")
    print("  cd web && pnpm tsc --noEmit -p .")
    print("  ./scripts/dev-api.sh            # API http://127.0.0.1:8080")
    print("  cd web && pnpm dev --mode m2 --port 5174")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except RuntimeError as exc:
        sys.exit(fail(str(exc)))
