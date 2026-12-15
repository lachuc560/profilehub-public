"""Tests for DELETE /api/v1/operators/{operator_id} and operators.delete_operator."""

from __future__ import annotations

import uuid

import psycopg
import pyotp
import pytest
from psycopg.rows import dict_row

from profilehub.coordinator import worker_ops
from profilehub.services import operators
from profilehub.services.common import Conflict, Ctx, NotFound, ServiceError

pytestmark = pytest.mark.db


def _create_staff(admin, email: str, name: str = "Staff User", password: str = "Strong-Pass-12345!") -> dict:
    r = admin.post(
        "/api/v1/operators",
        json={"email": email, "name": name, "role": "staff", "password": password},
        ok=True,
    )
    return r.json()


def test_delete_operator_full_fk_graph_and_recreate(admin, app, database):
    from tests.conftest import Client

    email = "delete-full@example.test"
    password = "Strong-Pass-12345!"
    op = _create_staff(admin, email, name="Delete Full", password=password)
    op_id = uuid.UUID(op["id"])

    # Create a group & permission_grant first, then log in as staff and enroll MFA
    # so operator_session + totp_secret_id exist without hitting the 30s TOTP replay guard.
    group = admin.post("/api/v1/groups", json={"name": f"DelGrp-{uuid.uuid4().hex[:6]}"}, ok=True).json()
    admin.put(
        f"/api/v1/operators/{op['id']}/grants",
        json={"target_kind": "group", "target_id": group["id"], "can_run": True},
        ok=True,
    )

    staff_client = Client(app, email, password)
    staff_client.login(mfa=False)
    enroll = staff_client.post("/api/v1/auth/mfa/enroll", ok=True).json()
    seed = enroll["seed"]
    staff_client.post("/api/v1/auth/mfa/confirm", json={"code": pyotp.TOTP(seed).now()}, ok=True)
    staff_client.totp_seed = seed
    assert staff_client.get("/api/v1/profiles").status_code == 200

    idle_wid = f"idle-w-{uuid.uuid4().hex[:8]}"
    used_wid = f"used-w-{uuid.uuid4().hex[:8]}"
    with psycopg.connect(database["url"], row_factory=dict_row) as conn:
        totp_secret_id = conn.execute(
            "SELECT totp_secret_id FROM operator WHERE id = %s",
            (op_id,),
        ).fetchone()["totp_secret_id"]
        assert totp_secret_id is not None

        for wid in (idle_wid, used_wid):
            conn.execute(
                """INSERT INTO worker (id, worker_class, arch, host_os, state, boot_id, reconciled_at,
                                       owner_operator_id, image_digests)
                   VALUES (%s, 'desktop-windows-amd64', 'amd64', 'windows', 'online', 'boot-1', now(),
                           %s, '{"aliasmode_chromium": "native:159"}'::jsonb)""",
                (wid, op_id),
            )
            worker_ops.create_credential(conn, wid, created_by=op_id, owner_operator_id=op_id)

    # Create a desktop profile referencing used_wid and assigned to op_id.
    prof = admin.post(
        "/api/v1/profiles",
        json={
            "name": f"del-prof-{uuid.uuid4().hex[:6]}",
            "engine": "aliasmode_chromium",
            "target_os": "windows",
            "runtime_mode": "desktop",
            "home_worker_id": used_wid,
            "assignee_id": op["id"],
            "locale": "en-US",
            "timezone": "UTC",
        },
        ok=True,
    ).json()

    # Add a runtime_request row for op_id.
    with psycopg.connect(database["url"], row_factory=dict_row) as conn:
        conn.execute(
            """INSERT INTO runtime_request (workspace_id, profile_id, operator_id, state, worker_id)
               VALUES (%s, %s, %s, 'cancelled', %s)""",
            (database["workspace_id"], prof["id"], op_id, idle_wid),
        )

    # Delete operator via API.
    res = admin.delete(f"/api/v1/operators/{op['id']}")
    assert res.status_code == 204, res.text

    # Existing session and future login must fail.
    assert staff_client.get("/api/v1/profiles").status_code == 401
    login_res = staff_client.http.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert login_res.status_code == 401

    # Absent from operator list.
    listed_ids = {o["id"] for o in admin.get("/api/v1/operators").json()["items"]}
    assert op["id"] not in listed_ids

    # Assigned profile stays intact with assignee_id cleared.
    prof_after = admin.get(f"/api/v1/profiles/{prof['id']}").json()
    assert prof_after["assignee"] is None

    # Verify DB state: idle worker removed, in-use worker reassigned & draining, credentials revoked, secret deleted, audit logged.
    with psycopg.connect(database["url"], row_factory=dict_row) as conn:
        assert conn.execute("SELECT 1 FROM operator WHERE id = %s", (op_id,)).fetchone() is None
        assert conn.execute("SELECT 1 FROM secret WHERE id = %s", (totp_secret_id,)).fetchone() is None
        assert conn.execute("SELECT 1 FROM worker WHERE id = %s", (idle_wid,)).fetchone() is None

        used_row = conn.execute("SELECT owner_operator_id, state FROM worker WHERE id = %s", (used_wid,)).fetchone()
        assert used_row is not None
        assert str(used_row["owner_operator_id"]) == str(admin.id)
        assert used_row["state"] == "draining"

        creds = conn.execute(
            "SELECT revoked_at, owner_operator_id, created_by FROM worker_credential WHERE worker_id = ANY(%s::text[])",
            ([idle_wid, used_wid],),
        ).fetchall()
        assert len(creds) == 2
        assert all(c["revoked_at"] is not None and c["owner_operator_id"] is None and c["created_by"] is None for c in creds)

        audit_row = conn.execute(
            "SELECT details FROM audit_event WHERE action = 'operator.delete' AND target_id = %s",
            (op_id,),
        ).fetchone()
        assert audit_row is not None
        assert audit_row["details"]["email"] == email
        assert audit_row["details"]["name"] == "Delete Full"
        assert audit_row["details"]["role"] == "staff"

    # Re-creating an operator with the same email succeeds.
    recreated = _create_staff(admin, email, name="Recreated User", password=password)
    assert recreated["email"] == email
    admin.delete(f"/api/v1/operators/{recreated['id']}", ok=True)


def test_delete_operator_safety_guards(admin, staff, database):
    # Staff cannot delete operators.
    r_forbidden = staff.delete(f"/api/v1/operators/{admin.id}")
    assert r_forbidden.status_code == 403 and r_forbidden.json()["error"]["code"] == "admin_only"

    # Admin cannot delete self.
    r_self = admin.delete(f"/api/v1/operators/{admin.id}")
    assert r_self.status_code == 400 and r_self.json()["error"]["code"] == "self_delete"

    # Unknown operator returns 404.
    r_missing = admin.delete(f"/api/v1/operators/{uuid.uuid4()}")
    assert r_missing.status_code == 404 and r_missing.json()["error"]["code"] == "operator_not_found"

    # Cannot delete the last active admin (via system context when only 1 active admin exists).
    with psycopg.connect(database["url"], row_factory=dict_row) as conn:
        active_admins = conn.execute(
            "SELECT id FROM operator WHERE workspace_id = %s AND role = 'admin' AND disabled_at IS NULL",
            (database["workspace_id"],),
        ).fetchall()
        assert len(active_admins) == 1
        sys_ctx = Ctx(None, database["workspace_id"], "system", actor_kind="cli")
        with pytest.raises(ServiceError) as exc_info:
            operators.delete_operator(conn, sys_ctx, active_admins[0]["id"])
        assert exc_info.value.code == "last_admin"
        with pytest.raises(NotFound):
            operators.delete_operator(conn, sys_ctx, uuid.uuid4())

    # Operator with active unconfirmed runtime cannot be deleted until runtime stops.
    op = _create_staff(admin, "active-rt@example.test", name="Active Runtime")
    op_id = uuid.UUID(op["id"])
    wid = f"rt-w-{uuid.uuid4().hex[:8]}"
    prof = admin.post(
        "/api/v1/profiles",
        json={
            "name": f"rt-prof-{uuid.uuid4().hex[:6]}",
            "engine": "aliasmode_chromium",
            "target_os": "windows",
            "locale": "en-US",
            "timezone": "UTC",
        },
        ok=True,
    ).json()
    rt_id = uuid.uuid4()
    with psycopg.connect(database["url"], row_factory=dict_row) as conn:
        conn.execute(
            """INSERT INTO worker (id, worker_class, arch, host_os, state, boot_id, reconciled_at, image_digests)
               VALUES (%s, 'server-linux-amd64', 'amd64', 'linux', 'online', 'boot-rt', now(), '{}'::jsonb)""",
            (wid,),
        )
        conn.execute(
            """INSERT INTO runtime (id, profile_id, worker_id, worker_boot_id, fencing_token, state, requested_by)
               VALUES (%s, %s, %s, 'boot-rt', 1, 'running', %s)""",
            (rt_id, prof["id"], wid, op_id),
        )

    r_conflict = admin.delete(f"/api/v1/operators/{op['id']}")
    assert r_conflict.status_code == 409
    assert r_conflict.json()["error"]["code"] == "operator_has_active_runtime"
    assert r_conflict.json()["error"]["action"] == "close_first"

    # Confirm runtime stop -> delete now succeeds.
    with psycopg.connect(database["url"], row_factory=dict_row) as conn:
        conn.execute("UPDATE runtime SET state = 'stopped', stop_confirmed_at = now() WHERE id = %s", (rt_id,))

    assert admin.delete(f"/api/v1/operators/{op['id']}").status_code == 204
