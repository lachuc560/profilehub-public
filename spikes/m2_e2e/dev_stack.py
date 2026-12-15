"""A full DEV stack to use the UI against a REAL worker (M2 DEV goal).

Same setup as e2e.py, but it keeps running: worker API (+scheduler) and the
worker daemon in their own processes, the operator API on 127.0.0.1:18080.
It creates logins (passwords written to 0600 files, never printed):
- staff.login: a staff member;
- admin.login: an admin who sets up TOTP at the first login (scan the QR
  with your own authenticator app);
- qa-admin.login: an admin with TOTP already set up, its seed in the file,
  for scripted UI checks;
and one profile per engine through the service, whose identities the worker
generates. Point Vite at it:

    PYTHONPATH=backend backend/.venv/bin/python spikes/m2_e2e/dev_stack.py
    PH_API_TARGET=http://127.0.0.1:18080 pnpm --dir web dev --port 5174

Stop with Ctrl-C (the stack's containers are removed).
"""

from __future__ import annotations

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
sys.path.insert(0, str(HERE))
import e2e as E  # noqa: E402

from profilehub.cli import ensure_workspace, sync_engine_builds  # noqa: E402
from profilehub.coordinator import worker_ops  # noqa: E402
from profilehub.coordinator.store import ObjectStore  # noqa: E402
from profilehub.security import passwords  # noqa: E402
from profilehub.services import operators, profiles  # noqa: E402
from profilehub.services.common import Ctx, set_master_key, store_secret  # noqa: E402

S, B = E.S, E.B
OUT = HERE / "dev-stack"
API_PORT = 18080


def main() -> int:
    os.umask(0o077)
    OUT.mkdir(parents=True, exist_ok=True)
    S.OUT = OUT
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
    bucket = f"ph-m2dev-{secrets.token_hex(4)}"
    ObjectStore(E.dev_env("PROFILEHUB_S3_ENDPOINT"), E.dev_env("PROFILEHUB_S3_ACCESS_KEY"),
                E.dev_env("PROFILEHUB_S3_SECRET_KEY"), bucket).ensure_bucket()
    staff_pw, admin_pw, qa_pw, qa_seed = (secrets.token_urlsafe(18), secrets.token_urlsafe(18),
                                          secrets.token_urlsafe(18), passwords.new_totp_seed())
    with tx() as c:
        ws = ensure_workspace(c)["id"]
        sync_engine_builds(c, paused={})  # both engines for the demo profiles; the pause is applied after
        staff = operators.create_operator(c, None, ws, "staff@m2.dev", "Nhân viên M2", "staff", staff_pw)
        operators.create_operator(c, None, ws, "admin@m2.dev", "Quản trị M2", "admin", admin_pw)
        qa = operators.create_operator(c, None, ws, "qa-admin@m2.dev", "QA quản trị", "admin", qa_pw)
        c.execute("UPDATE operator SET totp_secret_id = %s, mfa_enabled = true WHERE id = %s",
                  (store_secret(c, ws, "operator_totp_seed", qa_seed), qa["id"]))
        token = worker_ops.create_credential(c, E.WORKER)
    E.secret_file(secrets_dir / "staff.login", json.dumps({"email": "staff@m2.dev", "password": staff_pw}))
    E.secret_file(secrets_dir / "admin.login", json.dumps({"email": "admin@m2.dev", "password": admin_pw}))
    E.secret_file(secrets_dir / "qa-admin.login", json.dumps({"email": "qa-admin@m2.dev", "password": qa_pw,
                                                              "totp_seed": qa_seed}))
    ips = S.setup_network()
    proxy_exit = ips[S.PROXY][S.NET_EXT]
    clock_helper = B.ensure_clock_helper()
    env = {**os.environ, "PROFILEHUB_ENV_FILE": str(secrets_dir / "none.env"), "PROFILEHUB_ENV": "dev",
           "PROFILEHUB_DATABASE_URL": url, "PROFILEHUB_MASTER_KEY_FILE": str(key_file),
           "PROFILEHUB_S3_ENDPOINT": E.dev_env("PROFILEHUB_S3_ENDPOINT"),
           "PROFILEHUB_S3_ACCESS_KEY": E.dev_env("PROFILEHUB_S3_ACCESS_KEY"),
           "PROFILEHUB_S3_SECRET_KEY": E.dev_env("PROFILEHUB_S3_SECRET_KEY"), "PROFILEHUB_S3_BUCKET": bucket,
           "PROFILEHUB_STATE_DIR": str(OUT / "coordinator-state"), "PROFILEHUB_COOKIE_SECURE": "false",
           "PROFILEHUB_ALLOWED_ORIGINS": "http://localhost:5174,http://127.0.0.1:5174",
           "PYTHONPATH": str(E.ROOT / "backend")}
    procs = [
        subprocess.Popen([sys.executable, "-m", "uvicorn", "--factory", "profilehub.api.worker_app:create_worker_app",
                          "--host", "127.0.0.1", "--port", "18081", "--log-level", "warning"],
                         env=env, stdout=open(OUT / "worker_api.log", "w"), stderr=subprocess.STDOUT),
        subprocess.Popen([sys.executable, "-m", "uvicorn", "--factory", "profilehub.api.app:create_app",
                          "--host", "127.0.0.1", "--port", str(API_PORT), "--log-level", "warning"],
                         env=env, stdout=open(OUT / "operator_api.log", "w"), stderr=subprocess.STDOUT),
    ]
    token_file = E.secret_file(secrets_dir / "worker.token", token + "\n")
    state_dir = OUT / "worker-state"
    subprocess.run(["rm", "-rf", str(state_dir)])
    cfg = secrets_dir / "worker.toml"
    E.secret_file(cfg, "\n".join([
        f'worker_id = "{E.WORKER}"', 'worker_class = "dev-mac"', 'arch = "arm64"',
        f'coordinator_url = "{E.WORKER_API}"', f'token_file = "{token_file}"', f'state_dir = "{state_dir}"',
        'deployment = "dev"', 'capacity_slots = 2', f'proxy_network = "{S.NET_INT}"',
        'isolated_network = "phm2-isolated"', f'seccomp_profile = "{S.SECCOMP}"', 'memory = "3g"',
        "checkpoint_every_s = 120", "", "[images]", *[f'{e} = "{i}"' for e, (i, _p) in S.IMAGES.items()],
        "", "[platforms]", *[f'{e} = "{p}"' for e, (_i, p) in S.IMAGES.items()],
        "", "[preflight]", f'url = "http://{S.SITE}:8000/_egress"', 'scope = "dev_fixture"', ""]))
    worker_env = {k: v for k, v in os.environ.items() if not k.startswith("PROFILEHUB_")}
    worker_env["PYTHONPATH"] = str(E.ROOT / "backend")
    procs.append(subprocess.Popen([sys.executable, "-m", "profilehub.agent.worker", "--config", str(cfg),
                                   "--docker-vm-clock", clock_helper, "--page-control",
                                   "--dev-control-dir", str(OUT / "ctl")],
                                  env=worker_env, stdout=open(OUT / "worker_daemon.log", "w"), stderr=subprocess.STDOUT))
    # Demo profiles after the worker reported its CPUs: their devices must fit it.
    for _ in range(180):
        with tx() as c:
            if c.execute("SELECT 1 FROM worker WHERE cpu_count IS NOT NULL").fetchone():
                break
        time.sleep(1)
    with tx() as c:
        system = Ctx(operator_id=None, workspace_id=ws, role="system", name="dev-stack")
        for engine in ("camoufox", "fingerprint_chromium"):
            secret = store_secret(c, ws, "proxy_password", S.PROXY_PASS)
            # One proxy row per endpoint+user: the second profile reaches the same test proxy by its IP.
            host = S.PROXY if engine == "camoufox" else ips[S.PROXY][S.NET_INT]
            proxy = c.execute("""INSERT INTO proxy (workspace_id, label, protocol, host, port, username,
                                     password_secret_id, exit_policy, expected_ip)
                                 VALUES (%s, %s, 'http', %s, 3128, %s, %s, 'static_ip', %s) RETURNING id""",
                              (ws, f"proxy test ({engine})", host, S.PROXY_USER, secret, proxy_exit)).fetchone()["id"]
            profiles.create(c, system, {"name": f"Demo {engine}", "engine": engine, "target_os": "windows",
                                        "locale": "vi-VN", "timezone": "Asia/Ho_Chi_Minh",
                                        "geolocation": {"latitude": 10.7769, "longitude": 106.7009},
                                        "proxy_id": proxy, "assignee_id": staff["id"]}, allow_experimental=True)
        sync_engine_builds(c)  # the product's pause list (cli.PAUSED_FOR_NEW): existing profiles keep opening
    print(json.dumps({"operator_api": f"http://127.0.0.1:{API_PORT}", "logins": str(secrets_dir), "logs": str(OUT)}),
          flush=True)
    stop = {"now": False}
    signal.signal(signal.SIGINT, lambda *_: stop.update(now=True))
    signal.signal(signal.SIGTERM, lambda *_: stop.update(now=True))
    while not stop["now"]:
        time.sleep(1)
    for p in procs:
        with contextlib.suppress(Exception):
            p.send_signal(signal.SIGINT)
            p.wait(timeout=20)
        with contextlib.suppress(Exception):
            p.kill()
    for name in subprocess.run(["docker", "ps", "-aq", "--filter", f"label=ph.worker={E.WORKER}"],
                               capture_output=True, text=True).stdout.split():
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
