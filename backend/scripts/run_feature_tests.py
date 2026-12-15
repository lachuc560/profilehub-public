"""4-layer automated feature test suite for ProfileHub.

Layers:
  1. Infrastructure & Health (Operator API, Gateway, Tailscale HTTPS, Worker API, Postgres, S3)
  2. Live E2E Workflow over HTTP (Auth/CSRF/Origin, RBAC, Proxies, Folders, Profile CRUD,
     Vault, Trash/Restore/Purge, Desktop Client auto-pairing, Live Browser Open/Close + .phprofile Export/Import)
  3. Backend pytest regression suite
  4. Frontend TypeScript + Vite production build

Usage:
    python scripts/run_feature_tests.py
    python scripts/run_feature_tests.py --skip-build
    python scripts/run_feature_tests.py --json-out results.json
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

import httpx
import psycopg
import pyotp

from profilehub.config import load_settings
from profilehub.security import passwords

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND_DIR = REPO_ROOT / "profilehub" / "backend"
WEB_DIR = REPO_ROOT / "profilehub" / "web"

OPERATOR_URL = os.environ.get("PROFILEHUB_SERVER_URL", "http://127.0.0.1:8080").rstrip("/")
GATEWAY_URL = os.environ.get("PROFILEHUB_GATEWAY_URL", "http://127.0.0.1:18080").rstrip("/")
TAILSCALE_URL = os.environ.get("PROFILEHUB_TAILSCALE_URL", "https://profilehub.example.com").rstrip("/")


@dataclass
class CheckResult:
    layer: str
    name: str
    ok: bool
    duration_ms: int
    detail: str = ""


class SuiteRunner:
    def __init__(self) -> None:
        self.results: list[CheckResult] = []

    def run(self, layer: str, name: str, fn: Callable[[], str | None]) -> bool:
        t0 = time.perf_counter()
        try:
            detail = fn() or "OK"
            ms = int((time.perf_counter() - t0) * 1000)
            self.results.append(CheckResult(layer, name, True, ms, detail))
            print(f"  [PASS] {layer} | {name} ({ms}ms) - {detail}")
            return True
        except Exception as exc:  # noqa: BLE001
            import traceback

            ms = int((time.perf_counter() - t0) * 1000)
            tb_lines = [ln.strip() for ln in traceback.format_exc().strip().splitlines() if ln.strip()]
            loc = next((ln for ln in reversed(tb_lines) if "run_feature_tests.py" in ln), "")
            detail = f"{type(exc).__name__}: {exc} ({loc})" if loc else f"{type(exc).__name__}: {exc}"
            self.results.append(CheckResult(layer, name, False, ms, detail))
            print(f"  [FAIL] {layer} | {name} ({ms}ms) - {detail}")
            return False


def _tcp_open(host: str, port: int, timeout: float = 3.0) -> None:
    with socket.create_connection((host, port), timeout=timeout):
        pass


def _make_client(base_url: str, email: str, password: str, *, enroll_mfa: bool = False) -> httpx.Client:
    client = httpx.Client(base_url=base_url, timeout=20.0, follow_redirects=False)
    r = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
        headers={"Origin": base_url},
    )
    assert r.status_code == 200, f"login {email} failed: {r.status_code} {r.text[:200]}"
    csrf = client.cookies.get("ph_csrf") or ""
    if csrf:
        client.headers.update({"X-CSRF-Token": csrf, "Origin": base_url})
    if enroll_mfa:
        mfa = r.json().get("mfa") or {}
        if mfa.get("required") and not mfa.get("passed"):
            enr = client.post("/api/v1/auth/mfa/enroll", json={})
            assert enr.status_code == 200, f"mfa enroll failed: {enr.status_code} {enr.text}"
            code = pyotp.TOTP(enr.json()["seed"]).now()
            conf = client.post("/api/v1/auth/mfa/confirm", json={"code": code})
            assert conf.status_code == 200, f"mfa confirm failed: {conf.status_code} {conf.text}"
            new_csrf = client.cookies.get("ph_csrf") or ""
            if new_csrf:
                client.headers.update({"X-CSRF-Token": new_csrf})
    return client


def run_layer_1(runner: SuiteRunner, db_url: str) -> None:
    layer = "L1-Infra"

    def chk_operator() -> str:
        r = httpx.get(f"{OPERATOR_URL}/api/v1/health", timeout=5.0)
        assert r.status_code == 200 and r.json().get("status") == "ok", f"{r.status_code} {r.text}"
        return f"HTTP {r.status_code}"

    def chk_gateway() -> str:
        r_ui = httpx.get(f"{GATEWAY_URL}/", timeout=5.0)
        r_api = httpx.get(f"{GATEWAY_URL}/api/v1/health", timeout=5.0)
        assert r_ui.status_code == 200 and "<html" in r_ui.text.lower(), f"UI={r_ui.status_code}"
        assert r_api.status_code == 200 and r_api.json().get("status") == "ok", f"API={r_api.status_code}"
        return f"UI={r_ui.status_code}, API={r_api.status_code}"

    def chk_tailscale() -> str:
        r_ui = httpx.get(f"{TAILSCALE_URL}/", timeout=15.0)
        r_api = httpx.get(f"{TAILSCALE_URL}/api/v1/health", timeout=15.0)
        assert r_ui.status_code == 200, f"TS UI={r_ui.status_code}"
        assert r_api.status_code == 200 and r_api.json().get("status") == "ok", f"TS API={r_api.status_code}"
        return f"HTTPS UI={r_ui.status_code}, API={r_api.status_code}"

    def chk_worker_and_db() -> str:
        _tcp_open("127.0.0.1", 18081)
        _tcp_open("127.0.0.1", 55432)
        _tcp_open("127.0.0.1", 18333)
        with psycopg.connect(db_url) as conn:
            row = conn.execute(
                """SELECT id, image_digests FROM worker
                   WHERE state = 'online' AND reconciled_at IS NOT NULL
                     AND last_seen_at > now() - interval '60 seconds'
                   ORDER BY last_seen_at DESC LIMIT 1"""
            ).fetchone()
            assert row is not None, "no online reconciled worker in DB"
            digests = sorted((row[1] or {}).keys())
            assert len(digests) >= 5, f"expected >=5 engines, got {digests}"
            return f"worker={row[0]}, engines={len(digests)}"

    runner.run(layer, "Operator API (:8080)", chk_operator)
    runner.run(layer, "Gateway (:18080)", chk_gateway)
    runner.run(layer, "Tailscale Public HTTPS", chk_tailscale)
    runner.run(layer, "Worker API + Postgres + S3 + 5 Engines", chk_worker_and_db)


def run_layer_2(runner: SuiteRunner, db_url: str) -> None:
    layer = "L2-E2E"
    tag = uuid.uuid4().hex[:8]
    admin_email = f"e2e-adm-{tag}@example.test"
    staff_a_email = f"e2e-a-{tag}@example.test"
    staff_b_email = f"e2e-b-{tag}@example.test"
    pw = f"TestE2E!{tag}Aa"
    pw_hash = passwords.hash_password(pw)

    with psycopg.connect(db_url) as conn:
        ws_id = conn.execute("SELECT id FROM workspace ORDER BY created_at LIMIT 1").fetchone()[0]
        admin_id = conn.execute(
            """INSERT INTO operator (workspace_id, email, name, role, password_hash, mfa_required)
               VALUES (%s, %s, 'E2E Admin', 'admin', %s, TRUE) RETURNING id""",
            (ws_id, admin_email, pw_hash),
        ).fetchone()[0]
        staff_a_id = conn.execute(
            """INSERT INTO operator (workspace_id, email, name, role, password_hash, mfa_required)
               VALUES (%s, %s, 'E2E Staff A', 'staff', %s, FALSE) RETURNING id""",
            (ws_id, staff_a_email, pw_hash),
        ).fetchone()[0]
        staff_b_id = conn.execute(
            """INSERT INTO operator (workspace_id, email, name, role, password_hash, mfa_required)
               VALUES (%s, %s, 'E2E Staff B', 'staff', %s, FALSE) RETURNING id""",
            (ws_id, staff_b_email, pw_hash),
        ).fetchone()[0]
        conn.commit()

    created_profile_ids: list[str] = []
    created_proxy_ids: list[str] = []
    created_group_ids: list[str] = []
    paired_worker_ids: list[str] = []

    adm_cli: httpx.Client | None = None
    a_cli: httpx.Client | None = None
    b_cli: httpx.Client | None = None

    try:
        def chk_auth_security() -> str:
            nonlocal adm_cli, a_cli, b_cli
            adm_cli = _make_client(GATEWAY_URL, admin_email, pw, enroll_mfa=True)
            a_cli = _make_client(GATEWAY_URL, staff_a_email, pw)
            b_cli = _make_client(GATEWAY_URL, staff_b_email, pw)

            me = a_cli.get("/api/v1/auth/me")
            assert me.status_code == 200 and me.json()["operator"]["role"] == "staff"

            # Missing CSRF on POST must be rejected (403)
            no_csrf = a_cli.post(
                "/api/v1/groups",
                json={"name": f"bad-{tag}"},
                headers={"X-CSRF-Token": ""},
            )
            assert no_csrf.status_code == 403, f"expected 403 without CSRF, got {no_csrf.status_code}"

            # Bad Origin must be rejected (403)
            bad_origin = a_cli.post(
                "/api/v1/groups",
                json={"name": f"bad-{tag}"},
                headers={"Origin": "https://evil.example"},
            )
            assert bad_origin.status_code == 403, f"expected 403 on bad origin, got {bad_origin.status_code}"
            return "login + CSRF + Origin guards verified"

        def chk_rbac_boundaries() -> str:
            assert a_cli and adm_cli
            for admin_path in ("/api/v1/audit", "/api/v1/monitor"):
                r = a_cli.get(admin_path)
                assert r.status_code == 403, f"expected 403 for staff on {admin_path}, got {r.status_code}"
            r_op = a_cli.post("/api/v1/operators", json={"email": f"x-{tag}@example.test", "name": "X", "role": "staff", "password": "TestPassword!123"})
            assert r_op.status_code == 403, f"expected 403 on POST /operators, got {r_op.status_code}"
            r_tok = a_cli.post("/api/v1/machines/tokens", json={"worker_id": f"x-{tag}"})
            assert r_tok.status_code == 403, f"expected 403 on machines/tokens, got {r_tok.status_code}"
            return "staff allowed workspace tools; blocked on admin-only routes"

        def chk_proxies() -> str:
            assert a_cli and adm_cli
            ip_base = f"198.51.100.{(uuid.uuid4().int % 180) + 20}"
            ip_base2 = f"198.51.100.{(uuid.uuid4().int % 180) + 21}"
            if ip_base2 == ip_base:
                ip_base2 = "198.51.100.241"
            bulk = a_cli.post("/api/v1/proxies/bulk", json={"lines": [f"{ip_base}:3128", f"{ip_base2}:3128"]})
            assert bulk.status_code == 200 and bulk.json()["created"] == 2, f"bulk={bulk.status_code} {bulk.text}"
            p1_id = bulk.json()["items"][0]["proxy"]["id"]
            p2_id = bulk.json()["items"][1]["proxy"]["id"]
            created_proxy_ids.extend([p1_id, p2_id])

            up = a_cli.patch(f"/api/v1/proxies/{p1_id}", json={"label": f"StaffPx-{tag}"})
            assert up.status_code == 200 and up.json()["label"] == f"StaffPx-{tag}"
            assert a_cli.delete(f"/api/v1/proxies/{p2_id}").status_code == 204
            created_proxy_ids.remove(p2_id)

            adm_px = adm_cli.post("/api/v1/proxies", json={"text": f"203.0.113.{(uuid.uuid4().int % 180) + 20}:8080"})
            assert adm_px.status_code == 201
            adm_px_id = adm_px.json()["id"]
            created_proxy_ids.append(adm_px_id)
            assert a_cli.patch(f"/api/v1/proxies/{adm_px_id}", json={"label": "Hacked"}).status_code == 403
            assert a_cli.delete(f"/api/v1/proxies/{adm_px_id}").status_code == 403
            return "bulk import, edit, delete + admin isolation OK"

        def chk_folders_profiles_vault_trash() -> str:
            assert a_cli and b_cli
            g = a_cli.post("/api/v1/groups", json={"name": f"E2E-Dir-{tag}"})
            assert g.status_code == 201, g.text
            gid = g.json()["id"]
            created_group_ids.append(gid)
            assert a_cli.patch(f"/api/v1/groups/{gid}", json={"name": f"E2E-Dir2-{tag}"}).status_code == 200

            machines_resp = a_cli.get("/api/v1/machines")
            assert machines_resp.status_code == 200
            online_m = next((m for m in machines_resp.json().get("machines", []) if m.get("online")), None)
            assert online_m is not None, "no online desktop machine available"
            home_wid = online_m["id"]

            cp = a_cli.post(
                "/api/v1/profiles",
                json={
                    "name": f"e2e-p-{tag}",
                    "engine": "aliasmode_chromium",
                    "runtime_mode": "desktop",
                    "home_worker_id": home_wid,
                    "target_os": online_m["host_os"],
                    "group_id": gid,
                    "locale": "vi-VN",
                    "timezone": "Asia/Ho_Chi_Minh",
                    "allow_direct_egress": True,
                },
            )
            assert cp.status_code == 201, cp.text
            pid = cp.json()["id"]
            created_profile_ids.append(pid)

            # Staff A edits profile + location
            assert a_cli.patch(f"/api/v1/profiles/{pid}", json={"tags": ["e2e", tag]}).status_code == 200
            assert a_cli.patch(f"/api/v1/profiles/{pid}/location", json={"timezone": "Asia/Tokyo", "locale": "ja-JP"}).status_code == 200

            # Staff B isolation
            assert b_cli.get(f"/api/v1/profiles/{pid}").status_code == 404
            assert b_cli.delete(f"/api/v1/groups/{gid}").status_code == 403

            # Batch create 2 profiles
            bp = a_cli.post(
                "/api/v1/profiles/batch",
                json={
                    "engine": "aliasmode_chromium",
                    "runtime_mode": "desktop",
                    "home_worker_id": home_wid,
                    "target_os": online_m["host_os"],
                    "locale": "vi-VN",
                    "timezone": "Asia/Ho_Chi_Minh",
                    "allow_direct_egress": True,
                    "items": [
                        {"name": f"e2eb-{tag}-1"},
                        {"name": f"e2eb-{tag}-2"},
                    ],
                },
            )
            assert bp.status_code == 201, bp.text
            bp_data = bp.json()
            batch_ids = [x["id"] for x in (bp_data.get("created") or bp_data.get("items") or [])]
            assert len(batch_ids) == 2, f"unexpected batch response: {bp_data}"
            created_profile_ids.extend(batch_ids)

            # Vault add -> reveal requires MFA (403 without MFA) -> delete
            acc = a_cli.post(
                f"/api/v1/profiles/{pid}/accounts",
                json={"platform": "facebook", "handle": f"user_{tag}", "password": "VaultSecret!123"},
            )
            assert acc.status_code == 201, acc.text
            acc_id = acc.json()["id"]
            rev = a_cli.post(f"/api/v1/vault/accounts/{acc_id}/reveal-password", json={})
            assert rev.status_code == 403, f"expected 403 without MFA on reveal-password, got {rev.status_code} {rev.text}"
            assert a_cli.delete(f"/api/v1/accounts/{acc_id}").status_code == 204

            # Trash -> list -> restore -> trash -> purge -> delete empty folder
            for xid in [pid, *batch_ids]:
                assert a_cli.delete(f"/api/v1/profiles/{xid}").status_code == 204
            tr = a_cli.get("/api/v1/profiles?trash=1")
            assert tr.status_code == 200 and any(x["id"] == pid for x in tr.json()["items"])
            assert a_cli.post(f"/api/v1/profiles/{pid}/restore", json={}).status_code == 200
            assert a_cli.delete(f"/api/v1/profiles/{pid}").status_code == 204
            for xid in [pid, *batch_ids]:
                assert a_cli.delete(f"/api/v1/profiles/{xid}/purge").status_code == 204
                created_profile_ids.remove(xid)

            assert a_cli.delete(f"/api/v1/groups/{gid}").status_code == 200
            created_group_ids.remove(gid)
            return "folder + CRUD + batch + isolation + vault + trash/restore/purge OK"

        def chk_desktop_client_e2e() -> str:
            tmp_state = Path(tempfile.mkdtemp(prefix="ph-e2e-dc-"))
            dc_port = 19284
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "profilehub.desktop_client",
                    "--server-url",
                    OPERATOR_URL,
                    "--worker-url",
                    "http://127.0.0.1:18081",
                    "--port",
                    str(dc_port),
                    "--state-dir",
                    str(tmp_state),
                    "--headless",
                ],
                cwd=str(BACKEND_DIR),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )
            dc_base = f"http://127.0.0.1:{dc_port}"
            try:
                for _ in range(40):
                    try:
                        if httpx.get(f"{dc_base}/__desktop/status", timeout=1.5).status_code == 200:
                            break
                    except Exception:
                        time.sleep(0.2)
                else:
                    raise RuntimeError("desktop_client failed to listen")

                dc_cli = _make_client(dc_base, staff_a_email, pw)
                status: dict[str, Any] = {}
                for _ in range(40):
                    status = dc_cli.get("/__desktop/status").json()
                    if status.get("state") == "running":
                        break
                    if status.get("state") == "error":
                        raise RuntimeError(f"desktop_client error: {status}")
                    time.sleep(0.25)
                assert status.get("state") == "running", f"unexpected status: {status}"
                assert len(status.get("engines") or []) >= 5, f"engines={status.get('engines')}"
                paired_worker_ids.append(status["worker_id"])

                # Logout stops embedded agent
                assert dc_cli.post("/api/v1/auth/logout", json={}).status_code == 200
                for _ in range(20):
                    st2 = dc_cli.get("/__desktop/status").json()
                    if st2.get("state") == "idle":
                        break
                    time.sleep(0.2)
                return f"paired worker={status['worker_id']}, engines={len(status['engines'])}"
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                shutil.rmtree(tmp_state, ignore_errors=True)

        def chk_live_browser_and_bundle() -> str:
            assert adm_cli
            machines_resp = adm_cli.get("/api/v1/machines")
            assert machines_resp.status_code == 200
            machines = [m for m in machines_resp.json().get("machines", []) if m.get("online") and m["id"] not in paired_worker_ids]
            online_m = next((m for m in machines if m["id"] == "win-sabo"), machines[0] if machines else None)
            assert online_m is not None, "no online desktop machine available"
            # Create an aliasmode_chromium direct-egress profile on online desktop machine
            cp = adm_cli.post(
                "/api/v1/profiles",
                json={
                    "name": f"e2e-live-{tag}",
                    "engine": "aliasmode_chromium",
                    "runtime_mode": "desktop",
                    "home_worker_id": online_m["id"],
                    "target_os": online_m["host_os"],
                    "locale": "vi-VN",
                    "timezone": "Asia/Ho_Chi_Minh",
                    "allow_direct_egress": True,
                },
            )
            assert cp.status_code == 201, cp.text
            pid = cp.json()["id"]
            created_profile_ids.append(pid)

            # Vault add + reveal with MFA (adm_cli has MFA enrolled) + delete
            v_acc = adm_cli.post(
                f"/api/v1/profiles/{pid}/accounts",
                json={"platform": "facebook", "handle": f"mfa_{tag}", "password": "VaultSecret!123"},
            )
            assert v_acc.status_code == 201, v_acc.text
            v_acc_id = v_acc.json()["id"]
            v_rev = adm_cli.post(f"/api/v1/vault/accounts/{v_acc_id}/reveal-password", json={})
            assert v_rev.status_code == 200 and v_rev.json()["password"] == "VaultSecret!123", f"rev={v_rev.status_code} {v_rev.text}"
            assert adm_cli.delete(f"/api/v1/accounts/{v_acc_id}").status_code == 204

            # Wait for r0 -> ready
            for _ in range(90):
                st = adm_cli.get(f"/api/v1/profiles/{pid}").json()["state"]
                if st == "ready":
                    break
                time.sleep(0.5)
            else:
                raise RuntimeError(f"profile {pid} did not become ready")

            # Open live browser
            op = adm_cli.post(f"/api/v1/profiles/{pid}/open", json={})
            assert op.status_code in (200, 202), f"open={op.status_code} {op.text}"
            for _ in range(120):
                p_detail = adm_cli.get(f"/api/v1/profiles/{pid}").json()
                if p_detail["state"] == "running":
                    break
                if p_detail["state"] == "recovery_required":
                    raise RuntimeError(f"open failed -> recovery_required: {p_detail.get('state_reason')}")
                time.sleep(0.5)
            else:
                raise RuntimeError("live browser did not reach running within 60s")

            # Close live browser cleanly
            cl = adm_cli.post(f"/api/v1/profiles/{pid}/close", json={})
            assert cl.status_code in (200, 202), f"close={cl.status_code} {cl.text}"
            p_after: dict[str, Any] = {}
            for _ in range(120):
                p_after = adm_cli.get(f"/api/v1/profiles/{pid}").json()
                if p_after["state"] == "ready":
                    break
                if p_after["state"] == "recovery_required":
                    raise RuntimeError(f"close failed -> recovery_required: {p_after.get('state_reason')}")
                time.sleep(0.5)
            else:
                raise RuntimeError("live browser did not close to ready within 60s")

            # Export .phprofile with passphrase
            exp = adm_cli.post(
                f"/api/v1/profiles/{pid}/export",
                json={"include_proxy": False, "passphrase": f"pw-{tag}"},
            )
            assert exp.status_code == 200 and len(exp.content) > 100, f"export={exp.status_code}"
            bundle_bytes = exp.content

            # Wrong passphrase rejected
            bad_imp = adm_cli.post(
                "/api/v1/profiles/import",
                files={"file": (f"e2e-{tag}.phprofile", bundle_bytes, "application/octet-stream")},
                data={"passphrase": "wrong-passphrase", "name": f"e2e-imp-bad-{tag}"},
            )
            assert bad_imp.status_code in (400, 422), f"expected bad passphrase fail, got {bad_imp.status_code}"

            # Import right back into the SAME server
            imp = adm_cli.post(
                "/api/v1/profiles/import",
                files={"file": (f"e2e-{tag}.phprofile", bundle_bytes, "application/octet-stream")},
                data={
                    "passphrase": f"pw-{tag}",
                    "name": f"e2e-imp-{tag}",
                    "import_proxy": "false",
                    "allow_direct_egress": "true",
                },
            )
            assert imp.status_code == 201, f"import={imp.status_code} {imp.text}"
            imp_pid = imp.json()["profile"]["id"]
            created_profile_ids.append(imp_pid)
            assert imp.json()["profile"]["state"] == "ready"
            assert imp.json()["profile"]["fingerprint"]["hash"] == p_after["fingerprint"]["hash"]
            return f"live open+close head_rev={p_after.get('head_rev')}, bundle export/import same-server OK"

        if runner.run(layer, "Auth + CSRF + Origin Guard", chk_auth_security):
            runner.run(layer, "RBAC Admin vs Staff Boundaries", chk_rbac_boundaries)
            runner.run(layer, "Staff Proxy Bulk/Edit/Delete + Isolation", chk_proxies)
            runner.run(layer, "Folders + Profile CRUD + Batch + Vault + Trash", chk_folders_profiles_vault_trash)
            runner.run(layer, "Desktop Client Auto-Pair + Logout E2E", chk_desktop_client_e2e)
            runner.run(layer, "Live Browser Open/Close + .phprofile Clone", chk_live_browser_and_bundle)
    finally:
        for c in (adm_cli, a_cli, b_cli):
            if c is not None:
                c.close()
        with psycopg.connect(db_url) as conn:
            for pid in created_profile_ids:
                # Best-effort soft-delete; purged if no artifacts
                conn.execute("UPDATE browser_profile SET deleted_at = COALESCE(deleted_at, now()) WHERE id = %s", (pid,))
            for px_id in created_proxy_ids:
                conn.execute("UPDATE proxy SET deleted_at = COALESCE(deleted_at, now()) WHERE id = %s", (px_id,))
            for gid in created_group_ids:
                conn.execute("UPDATE browser_profile SET group_id = NULL WHERE group_id = %s", (gid,))
                conn.execute("DELETE FROM profile_group WHERE id = %s", (gid,))
            for wid in paired_worker_ids:
                conn.execute("DELETE FROM worker_command WHERE worker_id = %s", (wid,))
                conn.execute("DELETE FROM worker_credential WHERE worker_id = %s", (wid,))
                conn.execute("DELETE FROM worker WHERE id = %s", (wid,))
            for op_id in (admin_id, staff_a_id, staff_b_id):
                conn.execute("DELETE FROM operator_session WHERE operator_id = %s", (op_id,))
                conn.execute("UPDATE operator SET disabled_at = COALESCE(disabled_at, now()) WHERE id = %s", (op_id,))
            conn.commit()


def run_layer_3(runner: SuiteRunner) -> None:
    layer = "L3-Pytest"
    test_files = [
        "tests/test_staff_self_create.py",
        "tests/test_proxies_p1.py",
        "tests/test_profile_bundle.py",
        "tests/test_profile_location.py",
        "tests/test_desktop_client.py",
        "tests/test_concurrent_start.py",
        "tests/test_remote_viewer.py",
        "tests/test_system_monitor.py",
        "tests/test_telegram_storage.py",
    ]

    def chk_pytest() -> str:
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", *test_files, "-q"],
            cwd=str(BACKEND_DIR),
            capture_output=True,
            text=True,
        )
        summary = (proc.stdout or "").strip().splitlines()[-1] if proc.stdout else ""
        if proc.returncode != 0:
            tail = ((proc.stdout or "") + "\n" + (proc.stderr or ""))[-1500:]
            raise RuntimeError(f"exit={proc.returncode}: {tail}")
        return summary or "all passed"

    runner.run(layer, f"Backend pytest ({len(test_files)} suites)", chk_pytest)


def run_layer_4(runner: SuiteRunner) -> None:
    layer = "L4-WebBuild"

    def chk_build() -> str:
        npm_cmd = "npm.cmd" if sys.platform == "win32" else "npm"
        proc = subprocess.run(
            [npm_cmd, "run", "build"],
            cwd=str(WEB_DIR),
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            tail = ((proc.stdout or "") + "\n" + (proc.stderr or ""))[-1200:]
            raise RuntimeError(f"exit={proc.returncode}: {tail}")
        return "tsc -b && vite build OK"

    runner.run(layer, "TypeScript + Vite Production Build", chk_build)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ProfileHub 4-Layer Feature Test Suite")
    parser.add_argument("--skip-build", action="store_true", help="Skip Layer 4 npm run build")
    parser.add_argument("--json-out", type=Path, default=None, help="Write JSON results to file")
    args = parser.parse_args(argv)

    settings = load_settings()
    runner = SuiteRunner()
    t_start = time.perf_counter()

    print("=== ProfileHub Automated Feature Test Suite ===")
    run_layer_1(runner, settings.database_url)
    run_layer_2(runner, settings.database_url)
    run_layer_3(runner)
    if not args.skip_build:
        run_layer_4(runner)

    total_ms = int((time.perf_counter() - t_start) * 1000)
    passed = sum(1 for r in runner.results if r.ok)
    failed = len(runner.results) - passed
    print(f"\n=== SUMMARY: {passed}/{len(runner.results)} passed, {failed} failed ({total_ms}ms) ===")

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps(
                {
                    "passed": passed,
                    "failed": failed,
                    "total": len(runner.results),
                    "duration_ms": total_ms,
                    "results": [asdict(r) for r in runner.results],
                },
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
