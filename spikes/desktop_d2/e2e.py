"""D2 E2E: a desktop profile on this Mac (ADR-006), through the product path.

operator API -> placement (home machine only) -> worker API (HTTP) -> desktop
agent (worker daemon + NativeRuntimeBackend) -> fingerprint-chromium running
natively on macOS (window off screen: DEV test) -> close -> sealed snapshot in
the object store -> the local profile directory is deleted -> reopen restores
it from the store.

Also: the agent's credential is paired with one person and the worker row
takes that owner; the identity is generated on the home machine with its OS;
another person cannot open it; a Windows profile is refused on this Mac.

    FPC_MAC_APP=/path/Chromium.app PYTHONPATH=backend backend/.venv/bin/python spikes/desktop_d2/e2e.py

TEST-SITE only (the slice's test site and authenticated test proxy, in
Docker); no real account, no real proxy.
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
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "spikes" / "m2_e2e"))
sys.path.insert(0, str(ROOT / "spikes" / "s1_eng_slice"))
import e2e as E  # noqa: E402
import slice as S  # noqa: E402

from profilehub.cli import ensure_workspace, sync_engine_builds  # noqa: E402
from profilehub.coordinator import placement, worker_ops  # noqa: E402
from profilehub.coordinator.identity import load_identity  # noqa: E402
from profilehub.coordinator.store import ObjectStore  # noqa: E402
from profilehub.runtime.runner import TOKEN_HEADER  # noqa: E402
from profilehub.services import operators, profiles  # noqa: E402
from profilehub.services.common import Ctx, ServiceError, set_master_key, store_secret  # noqa: E402

OUT = HERE / "out"
E.DB_NAME = "profilehub_d2e2e"  # never the DEV stack's database
WORKER = "mac-d2"
WORKER_PORT = 18091
WORKER_API = f"http://127.0.0.1:{WORKER_PORT}"
CHECKPOINT_S = 25
APP = Path(os.environ.get("FPC_MAC_APP", ""))
EXE = APP / "Contents" / "MacOS" / "Chromium"


def page(rid: str, action: str, **params: Any) -> dict[str, Any]:
    info = json.loads((OUT / "ctl" / f"ph-rt-{rid}").read_text())
    req = urllib.request.Request(f"http://127.0.0.1:{info['port']}/ph/page", method="POST",
                                 data=json.dumps({"action": action, "params": params}).encode(),
                                 headers={"Content-Type": "application/json", TOKEN_HEADER: info["token"]})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return {"ok": False, "status": e.code, "error": e.read().decode("utf-8", "replace")[:300]}


def wait_title(rid: str, wanted: tuple[str, ...], seconds: int = 60) -> str | None:
    script = (f"async () => {{ for (let i = 0; i < {seconds * 4}; i++) {{ const t = document.title;"
              f" if ({json.dumps(list(wanted))}.includes(t)) return t;"
              " await new Promise(r => setTimeout(r, 250)); } return document.title; }")
    r = page(rid, "evaluate", script=script)
    return (r.get("result") or {}).get("result") if r.get("ok") else f"error:{r}"


def site(rid: str, path: str, done: tuple[str, ...]) -> str | None:
    page(rid, "navigate", url=f"http://{S.SITE}:8000{path}")
    return wait_title(rid, done)


def dump(rid: str) -> dict[str, Any]:
    if site(rid, "/dump", ("dump-done",)) != "dump-done":
        return {"error": "dump did not finish"}
    r = page(rid, "evaluate", script="() => document.getElementById('result').textContent")
    raw = (r.get("result") or {}).get("result")
    return json.loads(raw) if raw else {"error": str(r)[:200]}


def browser_pids(directory: Path) -> list[int]:
    import psutil

    out = []
    for p in psutil.process_iter(["pid", "cmdline"]):
        if any(str(directory) in a for a in (p.info.get("cmdline") or [])):
            out.append(p.info["pid"])
    return out


def main() -> int:
    if not EXE.is_file():
        print("set FPC_MAC_APP to fingerprint-chromium's Chromium.app", file=sys.stderr)
        return 2
    os.umask(0o077)
    OUT.mkdir(parents=True, exist_ok=True)
    run = E.Run()
    secrets_dir = Path(tempfile.mkdtemp(prefix="ph-d2-"))
    url = E.fresh_database()

    @contextlib.contextmanager
    def tx():
        with psycopg.connect(url, row_factory=dict_row) as conn, conn.transaction():
            yield conn

    master_key = secrets.token_bytes(32)
    set_master_key(master_key)
    key_file = E.secret_file(secrets_dir / "master.key", base64.b64encode(master_key).decode())
    bucket = f"ph-d2-{secrets.token_hex(4)}"
    ObjectStore(E.dev_env("PROFILEHUB_S3_ENDPOINT"), E.dev_env("PROFILEHUB_S3_ACCESS_KEY"),
                E.dev_env("PROFILEHUB_S3_SECRET_KEY"), bucket).ensure_bucket()
    staff_pw = secrets.token_urlsafe(18)
    with tx() as c:
        ws = ensure_workspace(c)["id"]
        sync_engine_builds(c)
        staff = operators.create_operator(c, None, ws, "d2-staff@example.test", "D2 Nhân viên", "staff", staff_pw)
        other = operators.create_operator(c, None, ws, "d2-other@example.test", "D2 Người khác", "staff",
                                          secrets.token_urlsafe(18))
        admin = operators.create_operator(c, None, ws, "d2-admin@example.test", "D2 Admin", "admin",
                                          secrets.token_urlsafe(18))
        token = worker_ops.create_credential(c, WORKER, owner_operator_id=staff["id"])  # this Mac is staff's
    ips = S.setup_network(publish_proxy=True)
    proxy_exit = ips[S.PROXY][S.NET_EXT]

    coord_env = {**os.environ, "PROFILEHUB_ENV_FILE": str(secrets_dir / "none.env"), "PROFILEHUB_ENV": "dev",
                 "PROFILEHUB_DATABASE_URL": url, "PROFILEHUB_MASTER_KEY_FILE": str(key_file),
                 "PROFILEHUB_S3_ENDPOINT": E.dev_env("PROFILEHUB_S3_ENDPOINT"),
                 "PROFILEHUB_S3_ACCESS_KEY": E.dev_env("PROFILEHUB_S3_ACCESS_KEY"),
                 "PROFILEHUB_S3_SECRET_KEY": E.dev_env("PROFILEHUB_S3_SECRET_KEY"), "PROFILEHUB_S3_BUCKET": bucket,
                 "PYTHONPATH": str(ROOT / "backend")}
    run.procs.append(subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "--factory", "profilehub.api.worker_app:create_worker_app",
         "--host", "127.0.0.1", "--port", str(WORKER_PORT), "--log-level", "warning"],
        env=coord_env, stdout=open(OUT / "worker_api.log", "w"), stderr=subprocess.STDOUT))

    # -- the desktop agent: token + config only, the browser runs natively --
    token_file = E.secret_file(secrets_dir / "worker.token", token + "\n")
    state_dir = OUT / "agent-state"
    subprocess.run(["rm", "-rf", str(state_dir), str(OUT / "ctl")])
    cfg = E.secret_file(secrets_dir / "agent.toml", "\n".join([
        'backend = "native"', f'worker_id = "{WORKER}"', 'worker_class = "desktop-macos-arm64"', 'arch = "arm64"',
        f'coordinator_url = "{WORKER_API}"', f'token_file = "{token_file}"', f'state_dir = "{state_dir}"',
        'deployment = "dev"', 'capacity_slots = 3', 'window = "offscreen"', f"checkpoint_every_s = {CHECKPOINT_S}",
        "", "[executables]", f'fingerprint_chromium = "{EXE}"',
        "", "[preflight]", f'url = "http://{S.SITE}:8000/_egress"', 'scope = "dev_fixture"', ""]))
    agent_env = {k: v for k, v in os.environ.items() if not k.startswith("PROFILEHUB_")}
    agent_env["PYTHONPATH"] = str(ROOT / "backend")
    run.procs.append(subprocess.Popen(
        [sys.executable, "-m", "profilehub.agent.worker", "--config", str(cfg), "--page-control",
         "--dev-control-dir", str(OUT / "ctl")],
        env=agent_env, stdout=open(OUT / "agent.log", "w"), stderr=subprocess.STDOUT))
    run.step("agent_has_no_coordinator_secrets",
             not any(k.startswith("PROFILEHUB_") for k in agent_env) and "master" not in cfg.read_text())

    from fastapi.testclient import TestClient

    from profilehub.api.app import create_app
    from profilehub.config import Settings

    app = create_app(Settings(database_url=url, master_key_file=key_file, environment="dev", cookie_secure=True,
                              allowed_origins=("https://testserver",)))
    http = TestClient(app, base_url="https://testserver")
    http.__enter__()
    r = http.post("/api/v1/auth/login", json={"email": "d2-staff@example.test", "password": staff_pw})
    csrf = http.cookies.get("ph_csrf") or ""

    def post(path: str) -> Any:
        return http.post(path, headers={"x-csrf-token": csrf})

    try:
        run.step("staff_logged_in", r.status_code == 200)
        machine = E.wait(lambda: _worker(tx), 120)
        run.step("agent_registered_as_staffs_mac",
                 bool(machine) and machine["host_os"] == "macos" and machine["owner_operator_id"] == staff["id"]
                 and "fingerprint_chromium" in (machine["image_digests"] or {}), machine=machine)
        with tx() as c:
            secret = store_secret(c, ws, "proxy_password", S.PROXY_PASS)
            proxy = c.execute("""INSERT INTO proxy (workspace_id, label, protocol, host, port, username,
                                     password_secret_id, exit_policy, expected_ip)
                                 VALUES (%s, 'test proxy', 'http', '127.0.0.1', %s, %s, %s, 'static_ip', %s)
                                 RETURNING id""",
                              (ws, S.PROXY_HOST_PORT, S.PROXY_USER, secret, proxy_exit)).fetchone()["id"]
            actx = Ctx(operator_id=admin["id"], workspace_id=ws, role="admin", name="D2 Admin")
            created = profiles.create(c, actx, {"name": "d2-mac", "engine": "fingerprint_chromium",
                                                "runtime_mode": "desktop", "home_worker_id": WORKER,
                                                "locale": "en-US", "timezone": "America/New_York",
                                                "proxy_id": proxy, "assignee_id": staff["id"]},
                                     allow_experimental=True)
            pid = created["id"]
        run.step("desktop_profile_created_on_the_mac",
                 created["runtime_mode"] == "desktop" and created["target_os"] == "macos"
                 and (created["home_machine"] or {}).get("id") == WORKER, home=created["home_machine"])
        with tx() as c:
            try:
                profiles.create(c, actx, {"name": "d2-win", "engine": "fingerprint_chromium", "runtime_mode": "desktop",
                                          "home_worker_id": WORKER, "target_os": "windows", "locale": "en-US",
                                          "timezone": "America/New_York"}, allow_experimental=True)
                refused = None
            except ServiceError as e:
                refused = e.code
        run.step("windows_profile_refused_on_this_mac", refused == "desktop_os_mismatch", code=refused)

        def state() -> dict:
            with tx() as c:
                return c.execute("SELECT lifecycle_state, head_session_rev, state_reason FROM browser_profile "
                                 "WHERE id = %s", (pid,)).fetchone()

        ready = E.wait(lambda: state()["lifecycle_state"] == "ready", 180, 2)
        with tx() as c:
            identity, checksum, _v = load_identity(c, pid)
        run.step("identity_made_on_the_mac_and_r0_ready",
                 bool(ready) and state()["head_session_rev"] == 0 and identity["target_os"] == "macos"
                 and identity["payload"]["persona"]["platform"] == "macos", state=state(), identity_checksum=checksum)

        with tx() as c:
            try:
                placement.request_open(c, pid, other["id"], allow_experimental=True)
                code = None
            except placement.PlacementError as e:
                code = e.code
        run.step("another_person_cannot_open_it", code == "not_home_machine", code=code)

        def open_and_wait(label: str) -> str | None:
            res = post(f"/api/v1/profiles/{pid}/open").json()
            rid = (res.get("runtime") or {}).get("id")
            ok = E.wait(lambda: http.get(f"/api/v1/profiles/{pid}/runtime").json().get("state") == "running", 240, 2)
            run.step(f"{label}_running", bool(ok) and rid is not None, open=res,
                     status=http.get(f"/api/v1/profiles/{pid}/runtime").json())
            return rid

        rid = open_and_wait("first_open")
        if rid is None:
            return finish(run, http)
        pdir = state_dir / "profiles" / f"ph-rt-{rid}"
        pids = browser_pids(pdir)
        docker = subprocess.run(["docker", "ps", "-aq", "--filter", f"label=ph.worker={WORKER}"],
                                capture_output=True, text=True).stdout.split()
        run.step("browser_runs_natively_no_container", len(pids) >= 2 and not docker, browser_processes=len(pids))
        ua = page(rid, "evaluate", script="() => [navigator.userAgent, navigator.platform, "
                                          "navigator.hardwareConcurrency, Intl.DateTimeFormat().resolvedOptions().timeZone]")
        got = (ua.get("result") or {}).get("result") or []
        run.step("presents_the_profiles_identity",
                 len(got) == 4 and "Macintosh" in got[0] and got[1] == "MacIntel" and got[3] == "America/New_York",
                 observed=got)
        log_before = len(S.site_log())
        wrote = site(rid, "/kv?ops=set:a=1,set:b=2", ("kv-done", "kv-error"))
        hits = S.site_log()[log_before:]
        run.step("browsed_only_through_the_proxy",
                 wrote == "kv-done" and bool(hits) and all(h["peer"] in ips[S.PROXY].values() for h in hits),
                 requests=len(hits), peers=sorted({h["peer"] for h in hits}))
        cp = E.wait(lambda: (state()["head_session_rev"] or 0) >= 1, CHECKPOINT_S + 60, 2)
        run.step("periodic_checkpoint_committed", bool(cp), head=state()["head_session_rev"])

        head_before = state()["head_session_rev"]
        post(f"/api/v1/profiles/{pid}/close")
        ready = E.wait(lambda: state()["lifecycle_state"] == "ready" and state()["head_session_rev"] > head_before,
                       180, 2)
        with tx() as c:
            rtrow = c.execute("SELECT data_state FROM runtime WHERE id = %s", (rid,)).fetchone()
            snap = c.execute("""SELECT s.format, s.receipt IS NOT NULL AS receipt FROM session_revision r
                                JOIN session_snapshot s ON s.snapshot_id = r.snapshot_id
                                WHERE r.profile_id = %s ORDER BY r.rev DESC LIMIT 1""", (pid,)).fetchone()
        run.step("close_saved_to_cloud_and_local_copy_deleted",
                 bool(ready) and rtrow["data_state"] == "final_committed" and snap["receipt"]
                 and not pdir.exists() and not browser_pids(pdir)
                 and not (state_dir / "native" / f"ph-rt-{rid}.json").exists(),
                 state=state(), snapshot=snap, local_dir_exists=pdir.exists())

        rid2 = open_and_wait("reopen")
        if rid2 is not None:
            d = dump(rid2)
            run.step("reopen_restored_the_data_from_the_cloud",
                     d.get("cookies", {}).get("ph_a") == "1" and d.get("localStorage", {}).get("ph_b") == "2"
                     and d.get("indexedDB", {}).get("a") == "1", dump=d)
            post(f"/api/v1/profiles/{pid}/close")
            run.step("second_close_ready", bool(E.wait(
                lambda: state()["lifecycle_state"] == "ready"
                and http.get(f"/api/v1/profiles/{pid}/runtime").json()["runtime"] is None, 180, 2)), state=state())
        log_text = (OUT / "agent.log").read_text() + (OUT / "worker_api.log").read_text()
        log_text += "".join(p.read_text() for p in (state_dir / "logs").glob("*.log"))
        run.step("no_secret_in_logs", token not in log_text and S.PROXY_PASS not in log_text
                 and base64.b64encode(master_key).decode() not in log_text)
    except Exception as e:  # noqa: BLE001 - recorded; the processes are still stopped
        run.step("harness_error", False, error=f"{type(e).__name__}: {e}"[:400])
    return finish(run, http)


def _worker(tx) -> dict | None:
    with tx() as c:
        return c.execute("""SELECT id, host_os, owner_operator_id, image_digests, reconciled_at FROM worker
                            WHERE id = %s AND reconciled_at IS NOT NULL""", (WORKER,)).fetchone()


def finish(run: Any, http: Any) -> int:
    with contextlib.suppress(Exception):
        http.__exit__(None, None, None)
    for p in run.procs:
        with contextlib.suppress(Exception):
            p.send_signal(signal.SIGINT)
            p.wait(timeout=30)
        with contextlib.suppress(Exception):
            p.kill()
    report = {"label": "DEV · TEST-SITE · D2 desktop path: operator API -> placement (home machine) -> worker API "
                       "(HTTP) -> desktop agent -> fingerprint-chromium native on macOS",
              "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "duration_s": round(time.time() - run.t0, 1),
              "host": platform.platform(), "steps": run.steps, "all_pass": all(s["ok"] for s in run.steps)}
    (OUT / "report.json").write_text(json.dumps(report, indent=2, default=str, ensure_ascii=False))
    print(json.dumps({"all_pass": report["all_pass"], "passed": sum(s["ok"] for s in run.steps),
                      "steps": len(run.steps)}))
    return 0 if report["all_pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
