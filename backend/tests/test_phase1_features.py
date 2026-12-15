"""Phase 1 feature tests: groups, ungrouped filter, machines/tokens, account security, snapshots & purge."""

from __future__ import annotations

from uuid import uuid4

import psycopg
import pyotp
import pytest
from psycopg.rows import dict_row

from profilehub.coordinator import worker_ops
from tests.conftest import Client, _make_operator

pytestmark = pytest.mark.db


def _create_profile(admin: Client, name: str, *, group_id: str | None = None) -> dict:
    body = {
        "name": name,
        "engine": "fingerprint_chromium",
        "target_os": "windows",
        "locale": "en-US",
        "timezone": "America/New_York",
        "allow_direct_egress": True,
    }
    if group_id:
        body["group_id"] = group_id
    r = admin.post("/api/v1/profiles", json=body, ok=True)
    return r.json()


# --- 1.2: ungrouped filter + group rename / delete ---------------------------


def test_ungrouped_filter_and_group_lifecycle(admin: Client, staff: Client, database):
    g1 = admin.post("/api/v1/groups", json={"name": "P1 Folder A"}, ok=True).json()
    g2 = admin.post("/api/v1/groups", json={"name": "P1 Folder B"}, ok=True).json()
    p_grouped = _create_profile(admin, "P1 Grouped", group_id=g1["id"])
    p_ungrouped = _create_profile(admin, "P1 Ungrouped")

    # Ungrouped filter returns only profiles with group_id IS NULL
    r = admin.get("/api/v1/profiles", params={"ungrouped": "true"})
    assert r.status_code == 200
    ids = {x["id"] for x in r.json()["items"]}
    assert p_ungrouped["id"] in ids
    assert p_grouped["id"] not in ids

    # Mutually exclusive with group_id
    r_bad = admin.get("/api/v1/profiles", params={"ungrouped": "true", "group_id": g1["id"]})
    assert r_bad.status_code == 400
    assert r_bad.json()["error"]["code"] == "bad_filter"

    # Staff cannot rename or delete groups
    assert staff.patch(f"/api/v1/groups/{g1['id']}", json={"name": "Nope"}).status_code == 403
    assert staff.delete(f"/api/v1/groups/{g1['id']}").status_code == 403

    # Rename conflict vs success
    assert admin.patch(f"/api/v1/groups/{g1['id']}", json={"name": g2["name"]}).status_code == 409
    renamed = admin.patch(f"/api/v1/groups/{g1['id']}", json={"name": "P1 Folder Renamed"}, ok=True).json()
    assert renamed["name"] == "P1 Folder Renamed"
    assert renamed["profiles"] == 1

    # Grant staff access to g1, then delete g1 -> profile becomes ungrouped & staff session is revoked
    admin.put(
        f"/api/v1/operators/{staff.id}/grants",
        json={"target_kind": "group", "target_id": g1["id"], "can_run": True},
        ok=True,
    )
    staff.login()
    assert staff.get("/api/v1/profiles").status_code == 200

    deleted = admin.delete(f"/api/v1/groups/{g1['id']}", ok=True).json()
    assert deleted["ok"] is True
    assert deleted["moved_profiles"] == 1

    # Staff session was revoked when group grant was removed
    assert staff.get("/api/v1/profiles").status_code == 401
    staff.login()

    # Profile still exists and is now ungrouped
    p_after = admin.get(f"/api/v1/profiles/{p_grouped['id']}").json()
    assert p_after["group"] is None

    # Clean up g2
    admin.delete(f"/api/v1/groups/{g2['id']}", ok=True)


# --- 1.3: machines & worker tokens -------------------------------------------


def test_machines_and_worker_tokens(admin: Client, staff: Client, database):
    # Staff cannot create or revoke tokens
    assert staff.post("/api/v1/machines/tokens", json={"worker_id": "w-staff-no"}).status_code == 403
    assert staff.delete("/api/v1/machines/w-staff-no/tokens").status_code == 403

    # Invalid worker_id rejected
    assert admin.post("/api/v1/machines/tokens", json={"worker_id": "bad worker!"}).status_code == 400

    # Admin creates server worker token & desktop worker token
    srv = admin.post("/api/v1/machines/tokens", json={"worker_id": "vps-p1-01"}, ok=True).json()
    assert srv["token"].startswith("phw_")
    assert srv["owner_operator_id"] is None

    desk = admin.post(
        "/api/v1/machines/tokens",
        json={"worker_id": "win-p1-01", "owner_operator_id": str(staff.id)},
        ok=True,
    ).json()
    assert desk["token"].startswith("phw_")
    assert desk["owner_operator_id"] == str(staff.id)

    # Register workers in DB as if they polled
    with psycopg.connect(database["url"], row_factory=dict_row, autocommit=True) as conn:
        assert worker_ops.authenticate(conn, srv["token"]) == "vps-p1-01"
        assert worker_ops.authenticate(conn, desk["token"]) == "win-p1-01"
        conn.execute(
            "INSERT INTO worker (id, worker_class, arch, boot_id, host_os, owner_operator_id, reconciled_at) "
            "VALUES ('vps-p1-01', 'linux-x64', 'amd64', 'b1', 'linux', NULL, now()) ON CONFLICT (id) DO NOTHING"
        )
        conn.execute(
            "INSERT INTO worker (id, worker_class, arch, boot_id, host_os, owner_operator_id, reconciled_at) "
            "VALUES ('win-p1-01', 'desktop-win-x64', 'amd64', 'b2', 'windows', %s, now()) ON CONFLICT (id) DO NOTHING",
            (staff.id,),
        )

    # Admin sees both machines + credentials (never token_sha256)
    m_admin = admin.get("/api/v1/machines").json()
    m_ids = {m["id"] for m in m_admin["machines"]}
    assert {"vps-p1-01", "win-p1-01"} <= m_ids
    assert "credentials" in m_admin
    assert all("token_sha256" not in c for c in m_admin["credentials"])

    # Staff sees only their own desktop machine and no credentials
    m_staff = staff.get("/api/v1/machines").json()
    assert "credentials" not in m_staff
    assert [m["id"] for m in m_staff["machines"]] == ["win-p1-01"]

    # Audit log never contains plaintext token
    audits = admin.get("/api/v1/audit", params={"action": "machine."}).json()["items"]
    assert all(srv["token"] not in str(a["details"]) and desk["token"] not in str(a["details"]) for a in audits)

    # Revoke tokens
    rev = admin.delete("/api/v1/machines/win-p1-01/tokens", ok=True).json()
    assert rev["revoked"] >= 1
    with psycopg.connect(database["url"], row_factory=dict_row) as conn:
        assert worker_ops.authenticate(conn, desk["token"]) is None


# --- 1.4: account security (password, sessions, MFA reset) -------------------


def test_account_security_password_sessions_mfa_reset(app, database):
    op, pw1 = _make_operator(database, "sec-admin@example.test", "admin")
    c1 = Client(app, op["email"], pw1)
    c1.login(mfa=False)
    seed1 = c1.post("/api/v1/auth/mfa/enroll", ok=True).json()["seed"]
    c1.post("/api/v1/auth/mfa/confirm", json={"code": pyotp.TOTP(seed1).now()}, ok=True)
    c1.totp_seed = seed1

    def _reset_totp_replay():
        with psycopg.connect(database["url"], autocommit=True) as conn:
            conn.execute("UPDATE operator SET mfa_last_step = NULL WHERE id = %s", (op["id"],))

    # Second and third sessions for same user
    _reset_totp_replay()
    c2 = Client(app, op["email"], pw1, totp_seed=seed1)
    c2.login(mfa=True)

    _reset_totp_replay()
    c3 = Client(app, op["email"], pw1, totp_seed=seed1)
    c3.login(mfa=True)

    sessions = c1.get("/api/v1/auth/sessions").json()["items"]
    assert len(sessions) == 3
    current_s = next(s for s in sessions if s["current"])
    other_s = next(s for s in sessions if not s["current"])

    # Cannot revoke current session via session endpoint
    assert c1.delete(f"/api/v1/auth/sessions/{current_s['id']}").status_code == 400
    # Can revoke one other session
    c1.delete(f"/api/v1/auth/sessions/{other_s['id']}", ok=True)
    assert len(c1.get("/api/v1/auth/sessions").json()["items"]) == 2

    # Change password validation
    assert c1.post("/api/v1/auth/change-password", json={"current_password": "wrong", "new_password": "NewStrongPassword!123"}).status_code == 400
    assert c1.post("/api/v1/auth/change-password", json={"current_password": pw1, "new_password": "short"}).status_code == 400

    pw2 = "NewStrongPassword!2026"
    res = c1.post("/api/v1/auth/change-password", json={"current_password": pw1, "new_password": pw2}, ok=True).json()
    assert res["ok"] is True
    assert res["revoked_other_sessions"] >= 1

    # c1 remains logged in, c2/c3 are revoked
    assert c1.get("/api/v1/auth/me").status_code == 200
    assert c2.get("/api/v1/auth/me").status_code == 401
    assert c3.get("/api/v1/auth/me").status_code == 401

    # Old password fails, new password works
    assert c2.http.post("/api/v1/auth/login", json={"email": op["email"], "password": pw1}).status_code == 401
    _reset_totp_replay()
    c2.password = pw2
    c2.login(mfa=True)

    # Reset MFA: wrong password or wrong code fails
    _reset_totp_replay()
    assert c1.post("/api/v1/auth/mfa/reset", json={"password": "wrong", "code": pyotp.TOTP(seed1).now()}).status_code == 400
    assert c1.post("/api/v1/auth/mfa/reset", json={"password": pw2, "code": "000000"}).status_code == 400

    # Valid MFA reset
    reset_res = c1.post("/api/v1/auth/mfa/reset", json={"password": pw2, "code": pyotp.TOTP(seed1).now()}, ok=True).json()
    seed2 = reset_res["seed"]
    assert seed2 != seed1

    # Until confirmed, c1 is MFA-gated (403 on protected endpoints) and c2 was revoked
    assert c1.get("/api/v1/profiles").status_code == 403
    assert c2.get("/api/v1/auth/me").status_code == 401

    # Confirm new MFA seed
    c1.post("/api/v1/auth/mfa/confirm", json={"code": pyotp.TOTP(seed2).now()}, ok=True)
    assert c1.get("/api/v1/profiles").status_code == 200


# --- 1.5: snapshot history & safe trash purge --------------------------------


def test_snapshots_and_trash_purge(admin: Client, staff: Client, database):
    p_clean = _create_profile(admin, "P1 Clean Purge")
    p_art = _create_profile(admin, "P1 Artifact Guard")

    # Seed committed r0 for p_art (including an operation_artifact row)
    with psycopg.connect(database["url"], row_factory=dict_row, autocommit=True) as conn:
        op_id = uuid4()
        snap_id = uuid4()
        conn.execute(
            """INSERT INTO checkpoint_operation (operation_id, profile_id, kind, fencing_token, snapshot_id, state, finished_at)
               VALUES (%s, %s, 'initial', 1, %s, 'committed', now())""",
            (op_id, p_art["id"], snap_id),
        )
        conn.execute(
            """INSERT INTO session_snapshot (snapshot_id, operation_id, profile_id, fencing_token, kind, format,
                                             engine, engine_build_id, object_key, size, identity_version, status)
               VALUES (%s, %s, %s, 1, 'initial', 'tar+aes256gcm', 'fingerprint_chromium',
                       'fingerprint_chromium@148.0.7778.215+a1', %s, 4096, 1, 'committed')""",
            (snap_id, op_id, p_art["id"], f"test/{p_art['id']}/{snap_id}"),
        )
        conn.execute(
            """INSERT INTO session_revision (profile_id, rev, snapshot_id, operation_id, kind)
               VALUES (%s, 0, %s, %s, 'initial')""",
            (p_art["id"], snap_id, op_id),
        )
        conn.execute(
            """INSERT INTO operation_artifact (operation_id, snapshot_id, object_key, envelope, worker_id)
               VALUES (%s, %s, %s, '{}'::jsonb, 'w-test')""",
            (op_id, snap_id, f"test/{p_art['id']}/{snap_id}"),
        )
        conn.execute(
            "UPDATE browser_profile SET lifecycle_state = 'ready', pending_operation = NULL, "
            "head_session_rev = 0, last_commit_at = now(), engine_locked_at = now() WHERE id = %s",
            (p_art["id"],),
        )

    # Snapshot history endpoint
    snaps = admin.get(f"/api/v1/profiles/{p_art['id']}/snapshots").json()["items"]
    assert len(snaps) == 1
    assert snaps[0]["rev"] == 0
    assert snaps[0]["is_head"] is True
    assert snaps[0]["size"] == 4096

    # Move both to trash
    admin.delete(f"/api/v1/profiles/{p_clean['id']}", ok=True)
    admin.delete(f"/api/v1/profiles/{p_art['id']}", ok=True)

    # Staff cannot purge or empty trash
    assert staff.delete(f"/api/v1/profiles/{p_clean['id']}/purge").status_code == 403
    assert staff.post("/api/v1/profiles/trash/empty").status_code == 403

    # Empty trash purges p_clean and skips p_art (immutable operation_artifact)
    res = admin.post("/api/v1/profiles/trash/empty", ok=True).json()
    assert res["purged"] >= 1
    assert res["skipped"] >= 1
    art_result = next(r for r in res["results"] if r["id"] == p_art["id"])
    assert art_result["ok"] is False
    assert art_result["code"] == "purge_blocked_artifacts"

    # p_clean is completely gone, p_art remains in trash
    assert admin.get(f"/api/v1/profiles/{p_clean['id']}").status_code == 404
    assert admin.get(f"/api/v1/profiles/{p_art['id']}").status_code == 200

    # Bulk purge on another clean trashed profile
    p_bulk = _create_profile(admin, "P1 Bulk Purge")
    admin.delete(f"/api/v1/profiles/{p_bulk['id']}", ok=True)
    bulk_res = admin.post("/api/v1/profiles/bulk", json={"ids": [p_bulk["id"]], "action": "purge"}, ok=True).json()
    assert bulk_res["ok"] == 1
    assert admin.get(f"/api/v1/profiles/{p_bulk['id']}").status_code == 404
