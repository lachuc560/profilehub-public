"""A DEV stack for desktop mode (ADR-006): use the UI with the browser opening
on THIS Mac.

Worker API (+scheduler) on 127.0.0.1:18081, operator API on 127.0.0.1:18080
(the web app's `--mode m2` points there), and two desktop agents on this Mac:
- mac-sabo: paired with admin.login; windows open normally on the screen;
- mac-qa: paired with qa-admin.login; windows off screen (scripted UI checks).
Logins (passwords in 0600 files, never printed) in dev-stack/secrets/:
admin.login sets up TOTP at the first login; qa-admin.login carries its TOTP
seed; staff.login has no machine (it cannot open a desktop profile).

Profiles use the slice's TEST proxy: it forwards anywhere, so pages load, but
its exit is this Mac's own Internet address. Never sign in to a real account
through it.

    PYTHONPATH=backend backend/.venv/bin/python spikes/desktop_d2/dev_stack.py
    pnpm --dir web dev --mode m2 --port 5174

Close open profiles in the UI before stopping: a profile still open when the agent stops is
found unclean at its next start (recovery path, ADR-003).
"""

from __future__ import annotations

import atexit
import base64
import contextlib
import json
import os
import secrets
import signal
import subprocess
import sys
import time
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "spikes" / "m2_e2e"))
sys.path.insert(0, str(ROOT / "spikes" / "s1_eng_slice"))
import e2e as E  # noqa: E402
import slice as S  # noqa: E402

from profilehub.cli import ensure_workspace, sync_engine_builds  # noqa: E402
from profilehub.coordinator import worker_ops  # noqa: E402
from profilehub.coordinator.store import ObjectStore  # noqa: E402
from profilehub.security import passwords  # noqa: E402
from profilehub.services import operators, profiles  # noqa: E402
from profilehub.services.common import Ctx, set_master_key, store_secret  # noqa: E402

OUT = HERE / "dev-stack"
E.DB_NAME = "profilehub_d2dev"
API_PORT, WORKER_PORT = 18080, 18081
APP = ROOT / ".dev" / "engines" / "fpc-148-macos" / "Chromium.app"
EXE = APP / "Contents" / "MacOS" / "Chromium"
AGENTS = {"mac-sabo": ("admin", "normal"), "mac-qa": ("qa", "offscreen")}


def main() -> int:
    if not EXE.is_file():
        print(f"fingerprint-chromium for macOS is missing: {EXE}", file=sys.stderr)
        return 2
    os.umask(0o077)
    OUT.mkdir(parents=True, exist_ok=True)
    secrets_dir = OUT / "secrets"
    secrets_dir.mkdir(exist_ok=True, mode=0o700)
    url = E.fresh_database()

    @contextlib.contextmanager
    def tx():
        with psycopg.connect(url, row_factory=dict_row) as conn, conn.transaction():
            yield conn

    master_key = secrets.token_bytes(32)
    set_master_key(master_key)
    key_file = E.secret_file(secrets_dir / "master.key", base64.b64encode(master_key).decode())
    bucket = f"ph-d2dev-{secrets.token_hex(4)}"
    ObjectStore(E.dev_env("PROFILEHUB_S3_ENDPOINT"), E.dev_env("PROFILEHUB_S3_ACCESS_KEY"),
                E.dev_env("PROFILEHUB_S3_SECRET_KEY"), bucket).ensure_bucket()
    staff_pw, admin_pw, qa_pw, qa_seed = (secrets.token_urlsafe(18), secrets.token_urlsafe(18),
                                          secrets.token_urlsafe(18), passwords.new_totp_seed())
    with tx() as c:
        ws = ensure_workspace(c)["id"]
        sync_engine_builds(c)
        staff = operators.create_operator(c, None, ws, "staff@m2.dev", "Nhân viên M2", "staff", staff_pw)
        admin = operators.create_operator(c, None, ws, "admin@m2.dev", "Sabo", "admin", admin_pw)
        qa = operators.create_operator(c, None, ws, "qa-admin@m2.dev", "QA quản trị", "admin", qa_pw)
        c.execute("UPDATE operator SET totp_secret_id = %s, mfa_enabled = true WHERE id = %s",
                  (store_secret(c, ws, "operator_totp_seed", qa_seed), qa["id"]))
        owners = {"admin": admin["id"], "qa": qa["id"]}
        tokens = {wid: worker_ops.create_credential(c, wid, owner_operator_id=owners[who])
                  for wid, (who, _w) in AGENTS.items()}
    E.secret_file(secrets_dir / "staff.login", json.dumps({"email": "staff@m2.dev", "password": staff_pw}))
    E.secret_file(secrets_dir / "admin.login", json.dumps({"email": "admin@m2.dev", "password": admin_pw}))
    E.secret_file(secrets_dir / "qa-admin.login", json.dumps({"email": "qa-admin@m2.dev", "password": qa_pw,
                                                              "totp_seed": qa_seed}))
    ips = S.setup_network(publish_proxy=True)
    proxy_exit = ips[S.PROXY][S.NET_EXT]
    env = {**os.environ, "PROFILEHUB_ENV_FILE": str(secrets_dir / "none.env"), "PROFILEHUB_ENV": "dev",
           "PROFILEHUB_DATABASE_URL": url, "PROFILEHUB_MASTER_KEY_FILE": str(key_file),
           "PROFILEHUB_S3_ENDPOINT": E.dev_env("PROFILEHUB_S3_ENDPOINT"),
           "PROFILEHUB_S3_ACCESS_KEY": E.dev_env("PROFILEHUB_S3_ACCESS_KEY"),
           "PROFILEHUB_S3_SECRET_KEY": E.dev_env("PROFILEHUB_S3_SECRET_KEY"), "PROFILEHUB_S3_BUCKET": bucket,
           "PROFILEHUB_STATE_DIR": str(OUT / "coordinator-state"), "PROFILEHUB_COOKIE_SECURE": "false",
           "PROFILEHUB_ALLOWED_ORIGINS": "http://localhost:5174,http://127.0.0.1:5174",
           "PYTHONPATH": str(ROOT / "backend")}
    procs = [
        subprocess.Popen([sys.executable, "-m", "uvicorn", "--factory", "profilehub.api.worker_app:create_worker_app",
                          "--host", "127.0.0.1", "--port", str(WORKER_PORT), "--log-level", "warning"],
                         env=env, stdout=open(OUT / "worker_api.log", "w"), stderr=subprocess.STDOUT),
        subprocess.Popen([sys.executable, "-m", "uvicorn", "--factory", "profilehub.api.app:create_app",
                          "--host", "127.0.0.1", "--port", str(API_PORT), "--log-level", "warning"],
                         env=env, stdout=open(OUT / "operator_api.log", "w"), stderr=subprocess.STDOUT),
    ]
    atexit.register(_stop, procs)  # a failed setup never leaves servers or agents behind
    agent_env = {k: v for k, v in os.environ.items() if not k.startswith("PROFILEHUB_")}
    agent_env["PYTHONPATH"] = str(ROOT / "backend")
    for wid, (_who, window) in AGENTS.items():
        token_file = E.secret_file(secrets_dir / f"{wid}.token", tokens[wid] + "\n")
        state_dir = OUT / f"agent-{wid}"
        subprocess.run(["rm", "-rf", str(state_dir)])
        cfg = E.secret_file(secrets_dir / f"{wid}.toml", "\n".join([
            'backend = "native"', f'worker_id = "{wid}"', 'worker_class = "desktop-macos-arm64"', 'arch = "arm64"',
            f'coordinator_url = "http://127.0.0.1:{WORKER_PORT}"', f'token_file = "{token_file}"',
            f'state_dir = "{state_dir}"', 'deployment = "dev"', 'capacity_slots = 5', f'window = "{window}"',
            "checkpoint_every_s = 300", "", "[executables]", f'fingerprint_chromium = "{EXE}"',
            "", "[preflight]", f'url = "http://{S.SITE}:8000/_egress"', 'scope = "dev_fixture"', ""]))
        extra = ["--page-control", "--dev-control-dir", str(OUT / "ctl")] if window == "offscreen" else []
        procs.append(subprocess.Popen([sys.executable, "-m", "profilehub.agent.worker", "--config", str(cfg), *extra],
                                      env=agent_env, stdout=open(OUT / f"{wid}.log", "w"), stderr=subprocess.STDOUT))
    for _ in range(120):
        with tx() as c:
            if c.execute("SELECT count(*) AS n FROM worker WHERE reconciled_at IS NOT NULL").fetchone()["n"] == len(AGENTS):
                break
        time.sleep(1)
    with tx() as c:
        actx = Ctx(operator_id=admin["id"], workspace_id=ws, role="admin", name="Sabo")
        # One proxy row per published port of the test proxy (an endpoint is unique per workspace).
        proxy_ids = []
        for n, port in enumerate(S.PROXY_HOST_PORTS, 1):
            secret = store_secret(c, ws, "proxy_password", S.PROXY_PASS)
            proxy_ids.append(c.execute(
                """INSERT INTO proxy (workspace_id, label, protocol, host, port, username, password_secret_id,
                                      exit_policy, expected_ip)
                   VALUES (%s, %s, 'http', '127.0.0.1', %s, %s, %s, 'static_ip', %s) RETURNING id""",
                (ws, f"proxy test {n}", port, S.PROXY_USER, secret, proxy_exit)).fetchone()["id"])
        for (wid, (who, _w)), proxy in zip(AGENTS.items(), proxy_ids, strict=False):
            profiles.create(c, actx, {"name": "Demo Mac" if who == "admin" else "QA Mac", "engine": "fingerprint_chromium",
                                      "runtime_mode": "desktop", "home_worker_id": wid, "locale": "vi-VN",
                                      "timezone": "Asia/Ho_Chi_Minh", "proxy_id": proxy,
                                      "start_urls": ["https://example.com"]}, allow_experimental=True)
    print(json.dumps({"operator_api": f"http://127.0.0.1:{API_PORT}", "logins": str(secrets_dir), "logs": str(OUT),
                      "staff_without_machine": str(staff["id"])}), flush=True)
    stop = {"now": False}
    signal.signal(signal.SIGINT, lambda *_: stop.update(now=True))
    signal.signal(signal.SIGTERM, lambda *_: stop.update(now=True))
    while not stop["now"]:
        time.sleep(1)
    _stop(procs)
    return 0


def _stop(procs: list[subprocess.Popen]) -> None:
    for p in procs:
        with contextlib.suppress(Exception):
            p.send_signal(signal.SIGINT)
            p.wait(timeout=30)
        with contextlib.suppress(Exception):
            p.kill()


if __name__ == "__main__":
    sys.exit(main())
