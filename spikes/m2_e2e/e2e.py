"""M2 DEV E2E: the product path end to end on Docker DEV (docs/plan/M2_PLAN.md).

  staff -> operator API POST /open -> placement (queue, slot, quota)
        -> worker API (separate process, HTTP, worker token, scheduler)
        -> worker daemon (separate process: profilehub.agent.worker)
        -> real runtime container (DockerRuntimeBackend): staged restore with
           issued data keys + signed URLs, isolated network, STARTED -> proxy
           network -> mandatory preflight -> READY
        -> browse TEST-SITE through the authenticated test proxy
        -> periodic checkpoint (overlay)
  staff -> POST /close -> close barrier -> pack bound to the receipt -> seal
           under the issued key -> upload -> commit -> stop proof -> Ready
  reopen -> the new runtime restores the committed full: the data is back.

The worker processes never get the master key or an object-store credential.

    PH_M2_ENGINE=camoufox|fingerprint_chromium PYTHONPATH=backend backend/.venv/bin/python spikes/m2_e2e/e2e.py
"""

from __future__ import annotations

import base64
import contextlib
import json
import os
import platform
import secrets
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE.parents[0] / "s1_eng_slice"))
sys.path.insert(0, str(HERE.parents[0] / "s1_6_fencing"))
import backend as B  # noqa: E402
import slice as S  # noqa: E402

from profilehub import db as phdb  # noqa: E402
from profilehub.cli import ensure_workspace, sync_engine_builds  # noqa: E402
from profilehub.coordinator import worker_ops  # noqa: E402
from profilehub.coordinator.identity import load_identity  # noqa: E402
from profilehub.coordinator.store import ObjectStore  # noqa: E402
from profilehub.engines import get_provider  # noqa: E402
from profilehub.services import operators, profiles  # noqa: E402
from profilehub.services.common import Ctx, set_master_key, store_secret  # noqa: E402

ENGINE = os.environ.get("PH_M2_ENGINE", "camoufox")
OUT = HERE / ("out" if ENGINE == "camoufox" else f"out-{ENGINE}")
DB_NAME = "profilehub_m2e2e"
WORKER = "w-m2"
WORKER_API = "http://127.0.0.1:18081"
CHECKPOINT_S = 25


def dev_env(name: str) -> str:
    for line in (ROOT / ".dev" / "profilehub.env").read_text().splitlines():
        if line.startswith(name + "="):
            return line.split("=", 1)[1]
    raise SystemExit(f"{name} missing in .dev/profilehub.env")


class Run:
    def __init__(self) -> None:
        self.steps: list[dict[str, Any]] = []
        self.t0 = time.time()
        self.procs: list[subprocess.Popen] = []

    def step(self, name: str, ok: bool, **detail: Any) -> bool:
        self.steps.append({"step": name, "ok": bool(ok), "t": round(time.time() - self.t0, 1), **detail})
        print(json.dumps({"step": name, "ok": bool(ok)}), flush=True)
        return bool(ok)


def wait(cond, timeout: float, every: float = 1.0):
    end = time.time() + timeout
    while time.time() < end:
        v = cond()
        if v:
            return v
        time.sleep(every)
    return None


def fresh_database() -> str:
    base = dev_env("PROFILEHUB_DATABASE_URL")
    url = base.rsplit("/", 1)[0] + "/" + DB_NAME
    with psycopg.connect(base, autocommit=True) as c:
        c.execute(f"DROP DATABASE IF EXISTS {DB_NAME} WITH (FORCE)")
        c.execute(f"CREATE DATABASE {DB_NAME}")
    phdb.migrate(url)
    return url


def secret_file(path: Path, data: str) -> Path:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(data)
    return path


def main() -> int:
    os.umask(0o077)
    OUT.mkdir(parents=True, exist_ok=True)
    S.OUT = OUT
    run = Run()
    secrets_dir = Path(tempfile.mkdtemp(prefix="ph-m2-"))
    url = fresh_database()

    @contextlib.contextmanager
    def tx():
        with psycopg.connect(url, row_factory=dict_row) as conn, conn.transaction():
            yield conn

    master_key = secrets.token_bytes(32)  # this run's coordinator key; never given to the worker processes
    set_master_key(master_key)
    key_file = secret_file(secrets_dir / "master.key", base64.b64encode(master_key).decode())
    bucket = f"ph-m2-{secrets.token_hex(4)}"
    store = ObjectStore(dev_env("PROFILEHUB_S3_ENDPOINT"), dev_env("PROFILEHUB_S3_ACCESS_KEY"),
                        dev_env("PROFILEHUB_S3_SECRET_KEY"), bucket)
    store.ensure_bucket()
    with tx() as c:
        ws = ensure_workspace(c)["id"]
        sync_engine_builds(c, paused={})  # engine harness: both engines
        staff_pw = secrets.token_urlsafe(18)
        staff = operators.create_operator(c, None, ws, "m2-staff@example.test", "M2 Staff", "staff", staff_pw)
        token = worker_ops.create_credential(c, WORKER)
    ips = S.setup_network()
    proxy_exit = ips[S.PROXY][S.NET_EXT]
    clock_helper = B.ensure_clock_helper()

    # -- coordinator: the worker API in its own process (has the master key and the store credential) --
    coord_env = {**os.environ, "PROFILEHUB_ENV_FILE": str(secrets_dir / "none.env"), "PROFILEHUB_ENV": "dev",
                 "PROFILEHUB_DATABASE_URL": url, "PROFILEHUB_MASTER_KEY_FILE": str(key_file),
                 "PROFILEHUB_S3_ENDPOINT": dev_env("PROFILEHUB_S3_ENDPOINT"),
                 "PROFILEHUB_S3_ACCESS_KEY": dev_env("PROFILEHUB_S3_ACCESS_KEY"),
                 "PROFILEHUB_S3_SECRET_KEY": dev_env("PROFILEHUB_S3_SECRET_KEY"), "PROFILEHUB_S3_BUCKET": bucket,
                 "PYTHONPATH": str(ROOT / "backend")}
    api_log = open(OUT / "worker_api.log", "w")
    api = subprocess.Popen([sys.executable, "-m", "uvicorn", "--factory", "profilehub.api.worker_app:create_worker_app",
                            "--host", "127.0.0.1", "--port", "18081", "--log-level", "warning"],
                           env=coord_env, stdout=api_log, stderr=subprocess.STDOUT)
    run.procs.append(api)

    # -- the worker: its own process, its own environment: token + config only --
    token_file = secret_file(secrets_dir / "worker.token", token + "\n")
    state_dir = OUT / "worker-state"
    subprocess.run(["rm", "-rf", str(state_dir)])
    images = {e: img for e, (img, _p) in S.IMAGES.items()}
    platforms = {e: p for e, (_i, p) in S.IMAGES.items()}
    cfg = secrets_dir / "worker.toml"
    secret_file(cfg, "\n".join([
        f'worker_id = "{WORKER}"', 'worker_class = "dev-mac"', 'arch = "arm64"',
        f'coordinator_url = "{WORKER_API}"', f'token_file = "{token_file}"', f'state_dir = "{state_dir}"',
        'deployment = "dev"', 'capacity_slots = 2', f'proxy_network = "{S.NET_INT}"',
        'isolated_network = "phm2-isolated"', f'seccomp_profile = "{S.SECCOMP}"', 'memory = "3g"',
        f"checkpoint_every_s = {CHECKPOINT_S}", "", "[images]", *[f'{e} = "{i}"' for e, i in images.items()],
        "", "[platforms]", *[f'{e} = "{p}"' for e, p in platforms.items()],
        "", "[preflight]", f'url = "http://{S.SITE}:8000/_egress"', 'scope = "dev_fixture"', ""]))
    worker_env = {k: v for k, v in os.environ.items() if not k.startswith("PROFILEHUB_")}
    worker_env["PYTHONPATH"] = str(ROOT / "backend")
    worker_log = open(OUT / "worker_daemon.log", "w")
    daemon = subprocess.Popen([sys.executable, "-m", "profilehub.agent.worker", "--config", str(cfg),
                               "--docker-vm-clock", clock_helper, "--page-control",
                               "--dev-control-dir", str(OUT / "ctl")],
                              env=worker_env, stdout=worker_log, stderr=subprocess.STDOUT)
    run.procs.append(daemon)
    run.step("worker_process_has_no_coordinator_secrets",
             not any(k.startswith("PROFILEHUB_") for k in worker_env) and "master" not in cfg.read_text())

    # -- operator API (in this process) --
    from fastapi.testclient import TestClient

    from profilehub.api.app import create_app
    from profilehub.config import Settings

    app = create_app(Settings(database_url=url, master_key_file=key_file, environment="dev", cookie_secure=True,
                              allowed_origins=("https://testserver",)))
    http = TestClient(app, base_url="https://testserver")
    http.__enter__()
    r = http.post("/api/v1/auth/login", json={"email": "m2-staff@example.test", "password": staff_pw})
    csrf = http.cookies.get("ph_csrf") or ""

    def post(path: str) -> Any:
        return http.post(path, headers={"x-csrf-token": csrf})

    try:
        run.step("staff_logged_in", r.status_code == 200)
        # -- the profile: created like the admin screen does; the WORKER generates its identity
        #    offline in the engine image, the coordinator checks it and commits r0 (M2-4) --
        build = get_provider(ENGINE).build.id
        with tx() as c:
            secret = store_secret(c, ws, "proxy_password", S.PROXY_PASS)
            proxy = c.execute("""INSERT INTO proxy (workspace_id, label, protocol, host, port, username,
                                     password_secret_id, exit_policy, expected_ip)
                                 VALUES (%s, 'test proxy', 'http', %s, 3128, %s, %s, 'static_ip', %s) RETURNING id""",
                              (ws, S.PROXY, S.PROXY_USER, secret, proxy_exit)).fetchone()["id"]
            admin = Ctx(operator_id=None, workspace_id=ws, role="system", name="m2-e2e")
            created = profiles.create(c, admin, {"name": f"m2-{ENGINE}", "engine": ENGINE, "target_os": "windows",
                                                 "locale": "en-US", "timezone": "America/New_York",
                                                 "geolocation": {"latitude": 40.7128, "longitude": -74.006},
                                                 "proxy_id": proxy, "assignee_id": staff["id"]},
                                      allow_experimental=True)
            pid = created["id"]
        run.step("profile_created_waiting_for_worker",
                 created["state"] == "maintenance" and created["state_reason"] == "waiting_for_worker")

        def state() -> dict:
            with tx() as c:
                return c.execute("SELECT lifecycle_state, head_session_rev FROM browser_profile WHERE id = %s",
                                 (pid,)).fetchone()

        online = wait(lambda: http.get("/api/v1/meta").json().get("runtime_available"), 120)
        ready = wait(lambda: state()["lifecycle_state"] == "ready", 180, 2)
        with tx() as c:
            identity, checksum, _v = load_identity(c, pid)
            reason = c.execute("SELECT state_reason FROM browser_profile WHERE id = %s", (pid,)).fetchone()["state_reason"]
        run.step("worker_generated_identity_and_r0_ready",
                 bool(ready) and state()["head_session_rev"] == 0 and reason is None and identity["engine"] == ENGINE
                 and identity["engine_build_id"] == build and identity["timezone"] == "America/New_York",
                 state=state(), identity_checksum=checksum)
        meta = {k: http.get("/api/v1/meta").json().get(k) for k in ("runtime_available", "free_slots")}
        run.step("worker_online_through_its_token", bool(online) and meta["free_slots"] == 2, meta=meta)  # its 2 slots

        def open_and_wait(label: str) -> tuple[str | None, Any]:
            res = post(f"/api/v1/profiles/{pid}/open").json()
            rid = (res.get("runtime") or {}).get("id")
            ok = wait(lambda: http.get(f"/api/v1/profiles/{pid}/runtime").json().get("state") == "running", 300, 2)
            status = http.get(f"/api/v1/profiles/{pid}/runtime").json()
            run.step(f"{label}_running", bool(ok) and rid is not None, open=res, status=status)
            return rid, status

        def page_for(rid: str):
            rt = S.Runtime(ENGINE, f"ph-rt-{rid}", "", identity, None)
            rt.token = (OUT / "ctl" / f"ph-rt-{rid}").read_text().strip()
            return rt

        def site(rt, path: str, done: tuple[str, ...]) -> str:
            rt.page("navigate", url=f"http://{S.SITE}:8000{path}")
            return rt.wait_title(done)

        def dump(rt) -> dict:
            if site(rt, "/dump", ("dump-done",)) != "dump-done":
                return {"error": "dump did not finish"}
            res = rt.page("evaluate", script="() => document.getElementById('result').textContent")
            raw = ((res.get("body") or {}).get("result") or {}).get("result")
            return json.loads(raw) if raw else {"error": str(res)[:200]}

        # 1. open
        rid, status = open_and_wait("first_open")
        if rid is None:
            return finish(run, http)
        holder = http.get(f"/api/v1/profiles/{pid}").json().get("holder") or {}
        mine = http.get("/api/v1/runtimes/mine").json()
        run.step("holder_and_my_runtimes", holder.get("id") == str(staff["id"]) and mine["quota"]["live"] == 1,
                 holder=holder, quota=mine["quota"], free_slots=mine["free_slots"])
        # 2. browse through the proxy
        rt = page_for(rid)
        log_before = len(S.site_log())
        wrote = site(rt, "/kv?ops=set:a=1,set:b=2", ("kv-done", "kv-error"))
        hits = S.site_log()[log_before:]
        run.step("browsed_test_site_only_through_the_proxy",
                 wrote == "kv-done" and bool(hits) and all(h["peer"] in ips[S.PROXY].values() for h in hits),
                 requests=len(hits), peers=sorted({h["peer"] for h in hits}))
        # 3. the periodic checkpoint lands as an overlay revision
        cp = wait(lambda: (state()["head_session_rev"] or 0) >= 1, CHECKPOINT_S + 60, 2)
        run.step("periodic_checkpoint_committed", bool(cp), head=state()["head_session_rev"])
        # 4. close: commit the final full, stop proof, Ready
        head_before = state()["head_session_rev"]
        closing = post(f"/api/v1/profiles/{pid}/close").json()
        ready = wait(lambda: state()["lifecycle_state"] == "ready" and state()["head_session_rev"] > head_before, 180, 2)
        with tx() as c:
            rtrow = c.execute("SELECT data_state, stop_confirmed_at FROM runtime WHERE id = %s", (rid,)).fetchone()
            snap = c.execute("""SELECT s.format, s.receipt IS NOT NULL AS receipt FROM session_revision r
                                JOIN session_snapshot s ON s.snapshot_id = r.snapshot_id
                                WHERE r.profile_id = %s ORDER BY r.rev DESC LIMIT 1""", (pid,)).fetchone()
        gone = subprocess.run(["docker", "inspect", f"ph-rt-{rid}"], capture_output=True).returncode != 0
        vol_gone = subprocess.run(["docker", "volume", "inspect", f"ph-vol-{rid}"], capture_output=True).returncode != 0
        run.step("close_committed_full_with_receipt_and_ready",
                 bool(ready) and rtrow["data_state"] == "final_committed" and snap["receipt"] and gone and vol_gone,
                 closing=closing.get("runtime"), state=state(), snapshot=snap, container_gone=gone, volume_gone=vol_gone)
        # 5. reopen: the committed full comes back
        rid2, _ = open_and_wait("reopen")
        if rid2 is not None:
            d = dump(page_for(rid2))
            run.step("reopen_restored_the_data",
                     d.get("cookies", {}).get("ph_a") == "1" and d.get("localStorage", {}).get("ph_b") == "2"
                     and d.get("indexedDB", {}).get("a") == "1", dump=d)
            post(f"/api/v1/profiles/{pid}/close")
            run.step("second_close_ready", bool(wait(lambda: state()["lifecycle_state"] == "ready"
                                                     and http.get(f"/api/v1/profiles/{pid}/runtime").json()["runtime"] is None,
                                                     180, 2)), state=state())
        log_text = (OUT / "worker_daemon.log").read_text() + (OUT / "worker_api.log").read_text()
        run.step("no_secret_in_logs", token not in log_text and S.PROXY_PASS not in log_text
                 and base64.b64encode(master_key).decode() not in log_text)
    finally:
        pass
    return finish(run, http, image_ids={e: B.S.sh(["docker", "image", "inspect", "-f", "{{.Id}}", i]).stdout.strip()
                                        for e, i in images.items()})


def finish(run: Run, http: Any, image_ids: dict | None = None) -> int:
    with contextlib.suppress(Exception):
        http.__exit__(None, None, None)
    for p in run.procs:
        with contextlib.suppress(Exception):
            p.send_signal(signal.SIGINT)
            p.wait(timeout=20)
        with contextlib.suppress(Exception):
            p.kill()
    for name in subprocess.run(["docker", "ps", "-aq", "--filter", f"label=ph.worker={WORKER}"],
                               capture_output=True, text=True).stdout.split():
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)
    src = subprocess.run([sys.executable, str(ROOT / "runtime" / "source_digest.py")], capture_output=True,
                         text=True).stdout.strip()
    report = {"label": "DEV · TEST-SITE · M2 product path: operator API -> placement -> worker API (HTTP) -> "
                       "worker daemon -> runtime container",
              "engine": ENGINE, "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
              "duration_s": round(time.time() - run.t0, 1), "host": platform.platform(), "source_sha256": src,
              "image_ids": image_ids, "steps": run.steps, "all_pass": all(s["ok"] for s in run.steps)}
    (OUT / "report.json").write_text(json.dumps(report, indent=2, default=str, ensure_ascii=False))
    print(json.dumps({"all_pass": report["all_pass"]}), flush=True)
    return 0 if report["all_pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
