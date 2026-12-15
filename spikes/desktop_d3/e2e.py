"""D3 E2E: a desktop profile moves to another machine; cookies out and in (ADR-006).

Two desktop agents on this Mac stand for two people's machines (mac-a for
staff A, mac-b for staff B). Through the operator API:
  A opens the profile on mac-a, a test site writes cookie / localStorage /
  IndexedDB, A closes -> admin exports the saved cookies -> admin moves the
  profile to mac-b -> A can no longer open it -> B opens it on mac-b: the
  directory mac-a wrote is restored, its cookie store (bound to mac-a, as
  Windows DPAPI would be) is dropped and the saved copy loaded -> the data is
  there -> admin imports a cookie file -> B's next start loads it and it stays
  with the profile -> the export now has it.

Its own test network (phd3-*, other ports), so a running DEV stack is not
touched. TEST-SITE only; no real account, no real proxy.

    FPC_MAC_APP=/path/Chromium.app PYTHONPATH=backend backend/.venv/bin/python spikes/desktop_d3/e2e.py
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
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import psycopg
import pyotp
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
from profilehub.runtime.runner import TOKEN_HEADER  # noqa: E402
from profilehub.services import operators  # noqa: E402
from profilehub.services.common import set_master_key, store_secret  # noqa: E402

# A test network of its own beside the DEV stack's.
S.SITE, S.PROXY, S.NET_INT, S.NET_EXT = "phd3-site", "phd3-proxy", "phd3-int", "phd3-ext"
S.SITE_HOST_PORT, S.PROXY_LOG_PORT, S.PROXY_HOST_PORT = 18300, 18399, 18328
S.PROXY_HOST_PORTS = (18328,)
E.DB_NAME = "profilehub_d3e2e"
OUT = HERE / "out"
WORKER_PORT = 18092
APP = Path(os.environ.get("FPC_MAC_APP", ""))
EXE = APP / "Contents" / "MacOS" / "Chromium"
AGENTS = ("mac-a", "mac-b")


class Api:
    def __init__(self, app: Any, email: str, password: str, *, admin: bool = False) -> None:
        from fastapi.testclient import TestClient

        self.http = TestClient(app, base_url="https://testserver")
        self.http.__enter__()
        r = self.http.post("/api/v1/auth/login", json={"email": email, "password": password})
        assert r.status_code == 200, r.text
        if admin:  # an admin sets up two-step sign-in at the first login
            seed = self.post("/api/v1/auth/mfa/enroll").json()["seed"]
            assert self.post("/api/v1/auth/mfa/confirm", json={"code": pyotp.TOTP(seed).now()}).status_code < 300

    def post(self, path: str, **kw: Any) -> Any:
        return self.http.post(path, headers={"x-csrf-token": self.http.cookies.get("ph_csrf") or ""}, **kw)

    def get(self, path: str) -> Any:
        return self.http.get(path)


def page(rid: str, action: str, **params: Any) -> dict[str, Any]:
    info = json.loads((OUT / "ctl" / f"ph-rt-{rid}").read_text())
    req = urllib.request.Request(f"http://127.0.0.1:{info['port']}/ph/page", method="POST",
                                 data=json.dumps({"action": action, "params": params}).encode(),
                                 headers={"Content-Type": "application/json", TOKEN_HEADER: info["token"]})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return {"ok": False, "status": e.code}


def site(rid: str, path: str, done: tuple[str, ...]) -> str | None:
    page(rid, "navigate", url=f"http://{S.SITE}:8000{path}")
    script = (f"async () => {{ for (let i = 0; i < 240; i++) {{ const t = document.title;"
              f" if ({json.dumps(list(done))}.includes(t)) return t;"
              " await new Promise(r => setTimeout(r, 250)); } return document.title; }")
    r = page(rid, "evaluate", script=script)
    return (r.get("result") or {}).get("result") if r.get("ok") else None


def dump(rid: str) -> dict[str, Any]:
    if site(rid, "/dump", ("dump-done",)) != "dump-done":
        return {"error": "dump did not finish"}
    r = page(rid, "evaluate", script="() => document.getElementById('result').textContent")
    raw = (r.get("result") or {}).get("result")
    return json.loads(raw) if raw else {"error": str(r)[:200]}


def main() -> int:
    if not EXE.is_file():
        print("set FPC_MAC_APP to fingerprint-chromium's Chromium.app", file=sys.stderr)
        return 2
    os.umask(0o077)
    OUT.mkdir(parents=True, exist_ok=True)
    run = E.Run()
    secrets_dir = Path(tempfile.mkdtemp(prefix="ph-d3-"))
    url = E.fresh_database()

    @contextlib.contextmanager
    def tx():
        with psycopg.connect(url, row_factory=dict_row) as conn, conn.transaction():
            yield conn

    master_key = secrets.token_bytes(32)
    set_master_key(master_key)
    key_file = E.secret_file(secrets_dir / "master.key", base64.b64encode(master_key).decode())
    bucket = f"ph-d3-{secrets.token_hex(4)}"
    s3 = {k: E.dev_env(f"PROFILEHUB_S3_{k.upper()}") for k in ("endpoint", "access_key", "secret_key")}
    ObjectStore(s3["endpoint"], s3["access_key"], s3["secret_key"], bucket).ensure_bucket()
    pw = {k: secrets.token_urlsafe(18) for k in ("a", "b", "admin")}
    with tx() as c:
        ws = ensure_workspace(c)["id"]
        sync_engine_builds(c)
        a = operators.create_operator(c, None, ws, "d3-a@example.test", "Nhân viên A", "staff", pw["a"])
        b = operators.create_operator(c, None, ws, "d3-b@example.test", "Nhân viên B", "staff", pw["b"])
        operators.create_operator(c, None, ws, "d3-admin@example.test", "Admin", "admin", pw["admin"])
        tokens = {"mac-a": worker_ops.create_credential(c, "mac-a", owner_operator_id=a["id"]),
                  "mac-b": worker_ops.create_credential(c, "mac-b", owner_operator_id=b["id"])}
    ips = S.setup_network(publish_proxy=True)
    proxy_exit = ips[S.PROXY][S.NET_EXT]
    coord_env = {**os.environ, "PROFILEHUB_ENV_FILE": str(secrets_dir / "none.env"), "PROFILEHUB_ENV": "dev",
                 "PROFILEHUB_DATABASE_URL": url, "PROFILEHUB_MASTER_KEY_FILE": str(key_file),
                 "PROFILEHUB_S3_ENDPOINT": s3["endpoint"], "PROFILEHUB_S3_ACCESS_KEY": s3["access_key"],
                 "PROFILEHUB_S3_SECRET_KEY": s3["secret_key"], "PROFILEHUB_S3_BUCKET": bucket,
                 "PYTHONPATH": str(ROOT / "backend")}
    run.procs.append(subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "--factory", "profilehub.api.worker_app:create_worker_app",
         "--host", "127.0.0.1", "--port", str(WORKER_PORT), "--log-level", "warning"],
        env=coord_env, stdout=open(OUT / "worker_api.log", "w"), stderr=subprocess.STDOUT))
    agent_env = {k: v for k, v in os.environ.items() if not k.startswith("PROFILEHUB_")}
    agent_env["PYTHONPATH"] = str(ROOT / "backend")
    subprocess.run(["rm", "-rf", str(OUT / "ctl")])
    for wid in AGENTS:
        token_file = E.secret_file(secrets_dir / f"{wid}.token", tokens[wid] + "\n")
        state_dir = OUT / f"agent-{wid}"
        subprocess.run(["rm", "-rf", str(state_dir)])
        cfg = E.secret_file(secrets_dir / f"{wid}.toml", "\n".join([
            'backend = "native"', f'worker_id = "{wid}"', 'worker_class = "desktop-macos-arm64"', 'arch = "arm64"',
            f'coordinator_url = "http://127.0.0.1:{WORKER_PORT}"', f'token_file = "{token_file}"',
            f'state_dir = "{state_dir}"', 'deployment = "dev"', 'capacity_slots = 3', 'window = "offscreen"',
            "checkpoint_every_s = 3600", "", "[executables]", f'fingerprint_chromium = "{EXE}"',
            "", "[preflight]", f'url = "http://{S.SITE}:8000/_egress"', 'scope = "dev_fixture"', ""]))
        run.procs.append(subprocess.Popen(
            [sys.executable, "-m", "profilehub.agent.worker", "--config", str(cfg), "--page-control",
             "--dev-control-dir", str(OUT / "ctl")],
            env=agent_env, stdout=open(OUT / f"{wid}.log", "w"), stderr=subprocess.STDOUT))

    from profilehub.api.app import create_app
    from profilehub.config import Settings

    app = create_app(Settings(database_url=url, master_key_file=key_file, environment="dev", cookie_secure=True,
                              allowed_origins=("https://testserver",), s3_endpoint=s3["endpoint"],
                              s3_access_key=s3["access_key"], s3_secret_key=s3["secret_key"], s3_bucket=bucket))
    admin = Api(app, "d3-admin@example.test", pw["admin"], admin=True)
    staff_a = Api(app, "d3-a@example.test", pw["a"])
    staff_b = Api(app, "d3-b@example.test", pw["b"])
    imported_value = f"imp-{secrets.token_hex(8)}"
    rids: dict[str, str] = {}
    try:
        both = E.wait(lambda: _online(tx) == 2, 120)
        run.step("two_machines_online", bool(both))
        with tx() as c:
            secret = store_secret(c, ws, "proxy_password", S.PROXY_PASS)
            proxy = c.execute("""INSERT INTO proxy (workspace_id, label, protocol, host, port, username,
                                     password_secret_id, exit_policy, expected_ip)
                                 VALUES (%s, 'test proxy', 'http', '127.0.0.1', %s, %s, %s, 'static_ip', %s)
                                 RETURNING id""",
                              (ws, S.PROXY_HOST_PORT, S.PROXY_USER, secret, proxy_exit)).fetchone()["id"]
        r = admin.post("/api/v1/profiles", json={
            "name": "d3-shop", "engine": "fingerprint_chromium", "target_os": "macos", "locale": "en-US",
            "timezone": "America/New_York", "runtime_mode": "desktop", "home_worker_id": "mac-a",
            "proxy_id": str(proxy), "tags": [], "note": ""})
        pid = r.json().get("id")
        run.step("profile_created_on_mac_a", r.status_code == 201 and r.json()["home_machine"]["id"] == "mac-a",
                 status=r.status_code)

        def state() -> dict:
            with tx() as c:
                return c.execute("SELECT lifecycle_state, head_session_rev FROM browser_profile WHERE id = %s",
                                 (pid,)).fetchone()

        E.wait(lambda: state()["lifecycle_state"] == "ready", 180, 2)

        def open_on(who: Api, label: str) -> str | None:
            res = who.post(f"/api/v1/profiles/{pid}/open").json()
            rid = (res.get("runtime") or {}).get("id")
            ok = E.wait(lambda: who.get(f"/api/v1/profiles/{pid}/runtime").json().get("state") == "running", 240, 2)
            run.step(f"{label}_running", bool(ok) and rid is not None, open=res)
            if rid:
                rids[label] = rid
            return rid if ok else None

        def close_by(who: Api, label: str) -> bool:
            head = state()["head_session_rev"]
            who.post(f"/api/v1/profiles/{pid}/close")
            ok = E.wait(lambda: state()["lifecycle_state"] == "ready" and state()["head_session_rev"] > head
                        and who.get(f"/api/v1/profiles/{pid}/runtime").json()["runtime"] is None, 180, 2)
            run.step(f"{label}_closed_and_saved", bool(ok), state=state())
            return bool(ok)

        rid = open_on(staff_a, "a_open")
        if rid is None:
            return finish(run, [admin, staff_a, staff_b])
        wrote = site(rid, "/kv?ops=set:a=1,set:b=2", ("kv-done", "kv-error"))
        run.step("a_wrote_session_data", wrote == "kv-done")
        close_by(staff_a, "a")

        exp = admin.post(f"/api/v1/profiles/{pid}/cookies/export")
        names = {c["name"]: c["value"] for c in exp.json().get("cookies", [])} if exp.status_code == 200 else {}
        run.step("export_has_the_saved_cookies", names.get("ph_a") == "1" and names.get("ph_b") == "2",
                 status=exp.status_code, count=len(names))

        tr = admin.post(f"/api/v1/profiles/{pid}/transfer", json={"worker_id": "mac-b"})
        run.step("admin_moved_it_to_mac_b", tr.status_code == 200 and tr.json()["home_machine"]["id"] == "mac-b",
                 status=tr.status_code)
        refused = staff_a.post(f"/api/v1/profiles/{pid}/open")  # A no longer even sees it
        run.step("a_cannot_open_it_any_more", refused.status_code in (404, 409)
                 and refused.json()["error"]["code"] in ("profile_not_found", "not_home_machine"),
                 status=refused.status_code)

        rid = open_on(staff_b, "b_open")
        if rid is None:
            return finish(run, [admin, staff_a, staff_b])
        d = dump(rid)
        run.step("b_has_the_session_from_mac_a",
                 d.get("cookies", {}).get("ph_a") == "1" and d.get("localStorage", {}).get("ph_b") == "2"
                 and d.get("indexedDB", {}).get("a") == "1", dump=d)
        imp = admin.post(f"/api/v1/profiles/{pid}/cookies/import", json={"text": json.dumps(
            [{"name": "ph_imp", "value": imported_value, "domain": S.SITE, "path": "/",
              "expirationDate": time.time() + 86400, "sameSite": "lax"}])})
        pending = admin.get(f"/api/v1/profiles/{pid}/cookies/imports").json()["imports"]
        run.step("admin_imported_a_cookie_file", imp.status_code == 201 and len(pending) == 1,
                 status=imp.status_code)
        close_by(staff_b, "b")
        log = (OUT / "agent-mac-b" / "logs" / f"ph-rt-{rids['b_open']}.log").read_text(errors="replace")
        ready = json.loads(next(line for line in log.splitlines() if line.startswith("PH:READY ")).split(" ", 1)[1])
        loaded = ready.get("cookies") or {}
        run.step("mac_b_dropped_mac_a_store_and_loaded_the_saved_copy",
                 any(d.endswith("Cookies") for d in loaded.get("dropped", [])) and loaded.get("saved", 0) >= 2,
                 cookies=loaded)

        rid = open_on(staff_b, "b_reopen")
        if rid is not None:
            d = dump(rid)
            after = admin.get(f"/api/v1/profiles/{pid}/cookies/imports").json()["imports"]
            run.step("imported_cookie_in_the_browser_and_applied",
                     d.get("cookies", {}).get("ph_imp") == imported_value and d.get("cookies", {}).get("ph_a") == "1"
                     and after == [], dump={k: v for k, v in d.items() if k != "cookies"})
            close_by(staff_b, "b_again")
            exp = admin.post(f"/api/v1/profiles/{pid}/cookies/export")
            names = {c["name"]: c["value"] for c in exp.json().get("cookies", [])} if exp.status_code == 200 else {}
            run.step("export_now_has_the_imported_cookie", names.get("ph_imp") == imported_value)
        with tx() as c:
            audit = json.dumps(c.execute("SELECT action, details FROM audit_event WHERE profile_id = %s",
                                         (pid,)).fetchall(), default=str)
        logs = audit + "".join(p.read_text(errors="replace") for p in OUT.rglob("*.log"))
        run.step("no_secret_in_logs_or_audit",
                 imported_value not in logs and S.PROXY_PASS not in logs and all(t not in logs for t in tokens.values())
                 and base64.b64encode(master_key).decode() not in logs)
    except Exception as e:  # noqa: BLE001 - recorded; the processes are still stopped
        run.step("harness_error", False, error=f"{type(e).__name__}: {e}"[:400])
    return finish(run, [admin, staff_a, staff_b])


def _online(tx) -> int:
    with tx() as c:
        return c.execute("""SELECT count(*) AS n FROM worker WHERE reconciled_at IS NOT NULL
                            AND image_digests ? 'fingerprint_chromium'""").fetchone()["n"]


def finish(run: Any, clients: list[Api]) -> int:
    for cl in clients:
        with contextlib.suppress(Exception):
            cl.http.__exit__(None, None, None)
    for p in run.procs:
        with contextlib.suppress(Exception):
            p.send_signal(signal.SIGINT)
            p.wait(timeout=30)
        with contextlib.suppress(Exception):
            p.kill()
    for c in (S.SITE, S.PROXY):
        subprocess.run(["docker", "rm", "-f", c], capture_output=True)
    for n in (S.NET_INT, S.NET_EXT):
        subprocess.run(["docker", "network", "rm", n], capture_output=True)
    report = {"label": "DEV · TEST-SITE · D3: transfer between two desktop agents, cookie export / import",
              "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "duration_s": round(time.time() - run.t0, 1),
              "host": platform.platform(), "steps": run.steps, "all_pass": all(s["ok"] for s in run.steps)}
    (OUT / "report.json").write_text(json.dumps(report, indent=2, default=str, ensure_ascii=False))
    print(json.dumps({"all_pass": report["all_pass"], "passed": sum(s["ok"] for s in run.steps),
                      "steps": len(run.steps)}))
    return 0 if report["all_pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
