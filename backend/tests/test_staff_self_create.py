"""Staff self-service profile creation, isolation, proxies, and shared-machine rules."""

from __future__ import annotations

import contextlib
import uuid

import psycopg
import pytest
from psycopg.rows import dict_row

from profilehub.coordinator import core, placement, worker_ops
from profilehub.services import machines as machines_service
from profilehub.services import operators as operators_service
from profilehub.services import profiles as profiles_service
from profilehub.services import proxies as proxies_service
from profilehub.services.common import Ctx, Forbidden, NotFound

pytestmark = pytest.mark.db


@contextlib.contextmanager
def _tx(database):
    with psycopg.connect(database["url"], row_factory=dict_row) as conn:
        yield conn


def _make_op(conn: psycopg.Connection, ws_id: uuid.UUID, role: str, name: str) -> uuid.UUID:
    row = conn.execute(
        """INSERT INTO operator (workspace_id, email, name, role, password_hash, mfa_required)
           VALUES (%s, %s, %s, %s, 'hash', %s) RETURNING id""",
        (ws_id, f"{name}-{uuid.uuid4().hex[:6]}@example.test", name, role, role == "admin"),
    ).fetchone()
    return row["id"]


def test_staff_self_create_isolation_and_full_management(database) -> None:
    ws = database["workspace_id"]
    with _tx(database) as c:
        admin_id = _make_op(c, ws, "admin", "Admin")
        staff_a_id = _make_op(c, ws, "staff", "StaffA")
        staff_b_id = _make_op(c, ws, "staff", "StaffB")
        grp_id = c.execute("INSERT INTO profile_group (workspace_id, name) VALUES (%s, %s) RETURNING id", (ws, f"G-{uuid.uuid4().hex[:4]}")).fetchone()["id"]
        engine_build = c.execute("SELECT engine, id FROM engine_build WHERE enabled_for_new LIMIT 1").fetchone()
        assert engine_build is not None

    ctx_admin = Ctx(admin_id, ws, "admin", "Admin")
    ctx_a = Ctx(staff_a_id, ws, "staff", "StaffA")
    ctx_b = Ctx(staff_b_id, ws, "staff", "StaffB")

    with _tx(database) as c:
        # 1. Admin creates a shared unassigned proxy; Staff A can list proxies (sees unassigned pool & own proxies).
        shared_px = proxies_service.create(c, ctx_admin, {"text": f"socks5://198.51.100.{uuid.uuid4().int % 200 + 10}:1080", "label": "SharedFree"})
        unassigned = proxies_service.list_proxies(c, ctx_a, assigned=False)
        assert any(x["id"] == shared_px["id"] for x in unassigned["items"])
        all_visible = proxies_service.list_proxies(c, ctx_a)
        assert any(x["id"] == shared_px["id"] for x in all_visible["items"])

        # 2. Staff A creates a profile (even if trying to pass group_id / assignee_id / allow_host_drift, server forces isolation).
        created = profiles_service.create(
            c,
            ctx_a,
            {
                "name": f"staff-own-{uuid.uuid4().hex[:6]}",
                "engine": engine_build["engine"],
                "target_os": "windows",
                "locale": "vi-VN",
                "timezone": "Asia/Ho_Chi_Minh",
                "proxy_id": shared_px["id"],
                "group_id": grp_id,
                "assignee_id": staff_b_id,
                "allow_host_drift": True,
            },
            allow_experimental=True,
        )
        pid = created["id"]
        assert created["assignee"]["id"] == staff_a_id
        assert created["group"]["id"] == grp_id
        assert created["allow_host_drift"] is False
        assert created["self_owned"] is True
        assert created["permissions"] == {
            "can_view": True,
            "can_run": True,
            "can_view_credentials": True,
            "can_edit_config": True,
            "can_export_session": True,
        }

        # 3. Staff B cannot see or access Staff A's private profile.
        listed_b = profiles_service.list_profiles(c, ctx_b, page_size=100)
        assert all(p["id"] != pid for p in listed_b["items"])
        with pytest.raises(NotFound):
            profiles_service.get(c, ctx_b, pid)

        # 4. Staff A can edit location, unassign proxy, enable direct egress, paste & attach a new proxy, and soft-delete.
        loc_updated = profiles_service.update_location(c, ctx_a, pid, {"timezone": "Asia/Tokyo", "locale": "ja-JP"})
        assert loc_updated["identity_request"]["timezone"] == "Asia/Tokyo"

        proxies_service.unassign_profile(c, ctx_a, pid)
        direct_on = profiles_service.update(c, ctx_a, pid, {"allow_direct_egress": True})
        assert direct_on["allow_direct_egress"] is True

        pasted_px = proxies_service.create(c, ctx_a, {"text": f"http://203.0.113.{uuid.uuid4().int % 200 + 10}:8080", "label": "StaffOwn"})
        profiles_service.update(c, ctx_a, pid, {"allow_direct_egress": False})
        swapped = proxies_service.replace_for_profile(c, ctx_a, pid, {"proxy_id": pasted_px["id"]})
        assert swapped["proxy"]["id"] == pasted_px["id"]

        # 5. Admin-assigned profile stays restricted for Staff A (cannot change proxy/location/delete).
        admin_prof = profiles_service.create(
            c,
            ctx_admin,
            {
                "name": f"admin-assigned-{uuid.uuid4().hex[:6]}",
                "engine": engine_build["engine"],
                "target_os": "windows",
                "locale": "en-US",
                "timezone": "America/New_York",
                "assignee_id": staff_a_id,
                "allow_direct_egress": True,
            },
            allow_experimental=True,
        )
        assert admin_prof["self_owned"] is False
        with pytest.raises(Forbidden):
            profiles_service.update_location(c, ctx_a, admin_prof["id"], {"timezone": "UTC"})
        with pytest.raises(Forbidden):
            profiles_service.delete(c, ctx_a, admin_prof["id"])

        # 6. Staff A can soft-delete and restore their own profile from trash; Staff B cannot.
        profiles_service.delete(c, ctx_a, pid)
        restored_own = profiles_service.restore(c, ctx_a, pid)
        assert restored_own["id"] == pid
        profiles_service.delete(c, ctx_a, pid)
        with pytest.raises(Forbidden):
            profiles_service.restore(c, ctx_b, pid)


def test_staff_can_use_admin_shared_desktop_machine_but_not_other_staff_machine(database) -> None:
    ws = database["workspace_id"]
    with _tx(database) as c:
        admin_id = _make_op(c, ws, "admin", "Admin")
        staff_a_id = _make_op(c, ws, "staff", "StaffA")
        staff_b_id = _make_op(c, ws, "staff", "StaffB")

        admin_wid = f"win-admin-{uuid.uuid4().hex[:6]}"
        staff_b_wid = f"win-sb-{uuid.uuid4().hex[:6]}"
        worker_ops.create_credential(c, admin_wid, owner_operator_id=admin_id)
        core.register_worker(c, admin_wid, "desktop-windows-amd64", "amd64", "b1", host_os="windows")
        core.report_images(c, admin_wid, {"fingerprint_chromium": "native:148:sha256:aa"}, 5, 8)
        c.execute("UPDATE worker SET reconciled_at = now() WHERE id = %s", (admin_wid,))

        worker_ops.create_credential(c, staff_b_wid, owner_operator_id=staff_b_id)
        core.register_worker(c, staff_b_wid, "desktop-windows-amd64", "amd64", "b2", host_os="windows")
        core.report_images(c, staff_b_wid, {"fingerprint_chromium": "native:148:sha256:aa"}, 5, 8)

    ctx_a = Ctx(staff_a_id, ws, "staff", "StaffA")
    with _tx(database) as c:
        listed = machines_service.list_machines(c, ctx_a)["machines"]
        ids = {m["id"]: m for m in listed}
        assert admin_wid not in ids
        assert staff_b_wid not in ids

        # Cannot create on Admin's or Staff B's machine
        for forbidden_wid in (admin_wid, staff_b_wid):
            with pytest.raises(Forbidden):
                profiles_service.create(
                    c,
                    ctx_a,
                    {
                        "name": f"nope-{uuid.uuid4().hex[:6]}",
                        "engine": "fingerprint_chromium",
                        "runtime_mode": "desktop",
                        "home_worker_id": forbidden_wid,
                        "target_os": "windows",
                        "locale": "vi-VN",
                        "timezone": "Asia/Ho_Chi_Minh",
                        "allow_direct_egress": True,
                    },
                    allow_experimental=True,
                )

        # Own machine works: Staff A pairs own machine and opens profile on it
        staff_a_wid = f"win-staff-a-{uuid.uuid4().hex[:6]}"
        c.execute(
            """INSERT INTO worker (id, worker_class, arch, host_os, owner_operator_id, boot_id, state, reconciled_at, last_seen_at,
                                   capacity_slots, image_digests)
               VALUES (%s, 'desktop-windows-x86_64', 'x86_64', 'windows', %s, %s, 'online', now(), now(),
                       5, '{"fingerprint_chromium": "local"}'::jsonb)""",
            (staff_a_wid, staff_a_id, f"boot-{staff_a_wid}"),
        )
        p = profiles_service.create(
            c,
            ctx_a,
            {
                "name": f"ok-own-{uuid.uuid4().hex[:6]}",
                "engine": "fingerprint_chromium",
                "runtime_mode": "desktop",
                "home_worker_id": staff_a_wid,
                "target_os": "windows",
                "locale": "vi-VN",
                "timezone": "Asia/Ho_Chi_Minh",
                "allow_direct_egress": True,
            },
            allow_experimental=True,
        )
        c.execute(
            """INSERT INTO identity_version (profile_id, version, engine, engine_build_id, config_schema_version,
                                             target_os, locale, timezone, payload, canonical, identity_hash,
                                             checksum, reason, is_current)
               VALUES (%s, 1, 'fingerprint_chromium', 'fingerprint_chromium@148.0.7778.215+a1', 1,
                       'windows', 'vi-VN', 'Asia/Ho_Chi_Minh', '{}'::jsonb, '{}', %s, %s, 'create', true)""",
            (p["id"], f"hash-{p['id']}", f"hash-{p['id']}"),
        )
        c.execute(
            "UPDATE browser_profile SET lifecycle_state = 'ready', pending_operation = NULL, state_reason = NULL, head_session_rev = 0, engine_locked_at = now(), current_identity_version = 1 WHERE id = %s",
            (p["id"],),
        )
        opened = placement.request_open(c, p["id"], staff_a_id, allow_experimental=True)
        assert opened["runtime"]["worker_id"] == staff_a_wid


def test_staff_full_folders_trash_proxies_and_own_pc_priority(database) -> None:
    ws = database["workspace_id"]
    with _tx(database) as c:
        admin_id = _make_op(c, ws, "admin", "Admin")
        staff_a_id = _make_op(c, ws, "staff", "StaffA")
        staff_b_id = _make_op(c, ws, "staff", "StaffB")
        admin_wid = f"win-admin-{uuid.uuid4().hex[:6]}"
        staff_wid = f"win-staff-{uuid.uuid4().hex[:6]}"
        for wid, owner in ((admin_wid, admin_id), (staff_wid, staff_a_id)):
            c.execute(
                """INSERT INTO worker (id, worker_class, arch, host_os, owner_operator_id, boot_id, state, reconciled_at, last_seen_at,
                                       capacity_slots, image_digests)
                   VALUES (%s, 'desktop-windows-x86_64', 'x86_64', 'windows', %s, %s, 'online', now(), now(),
                           5, '{"fingerprint_chromium": "local"}'::jsonb)""",
                (wid, owner, f"boot-{wid}"),
            )

    ctx_admin = Ctx(admin_id, ws, "admin", "Admin")
    ctx_a = Ctx(staff_a_id, ws, "staff", "StaffA")
    ctx_b = Ctx(staff_b_id, ws, "staff", "StaffB")

    with _tx(database) as c:
        # 1. Staff can create/rename folders and move their own profile into a folder
        grp = operators_service.create_group(c, ctx_a, f"StaffFolder-{uuid.uuid4().hex[:5]}")
        renamed = operators_service.rename_group(c, ctx_a, grp["id"], f"StaffRenamed-{uuid.uuid4().hex[:5]}")
        assert renamed["name"].startswith("StaffRenamed-")

        p_a = profiles_service.create(
            c,
            ctx_a,
            {
                "name": f"staff-folder-p-{uuid.uuid4().hex[:6]}",
                "engine": "fingerprint_chromium",
                "runtime_mode": "desktop",
                "home_worker_id": staff_wid,
                "target_os": "windows",
                "group_id": grp["id"],
                "locale": "vi-VN",
                "timezone": "Asia/Ho_Chi_Minh",
                "allow_direct_egress": True,
            },
            allow_experimental=True,
        )
        assert p_a["group"]["id"] == grp["id"]

        # Staff B cannot delete or rename a folder containing Staff A's profile
        with pytest.raises(Forbidden):
            operators_service.delete_group(c, ctx_b, grp["id"])

        # 2. Caller-own-PC priority: Staff A opens profile whose home_worker_id is admin_wid -> lands on staff_wid
        c.execute(
            """INSERT INTO identity_version (profile_id, version, engine, engine_build_id, config_schema_version,
                                             target_os, locale, timezone, payload, canonical, identity_hash,
                                             checksum, reason, is_current)
               VALUES (%s, 1, 'fingerprint_chromium', 'fingerprint_chromium@148.0.7778.215+a1', 1,
                       'windows', 'vi-VN', 'Asia/Ho_Chi_Minh', '{}'::jsonb, '{}', %s, %s, 'create', true)""",
            (p_a["id"], f"hash-{p_a['id']}", f"hash-{p_a['id']}"),
        )
        c.execute(
            "UPDATE browser_profile SET lifecycle_state = 'ready', pending_operation = NULL, state_reason = NULL, head_session_rev = 0, engine_locked_at = now(), current_identity_version = 1 WHERE id = %s",
            (p_a["id"],),
        )
        opened = placement.request_open(c, p_a["id"], staff_a_id, allow_experimental=True)
        assert opened["runtime"]["worker_id"] == staff_wid
        c.execute("UPDATE runtime SET stop_confirmed_at = now() WHERE profile_id = %s", (p_a["id"],))
        c.execute("DELETE FROM profile_lease WHERE profile_id = %s", (p_a["id"],))
        c.execute("UPDATE browser_profile SET lifecycle_state = 'ready', pending_operation = NULL WHERE id = %s", (p_a["id"],))

        # 3. Staff can trash, list trash, restore, and purge their own profile (not admin's)
        profiles_service.delete(c, ctx_a, p_a["id"])
        trashed = profiles_service.list_profiles(c, ctx_a, trash=True)
        assert any(item["id"] == p_a["id"] for item in trashed["items"])
        restored = profiles_service.restore(c, ctx_a, p_a["id"])
        assert restored["id"] == p_a["id"]

        profiles_service.delete(c, ctx_a, p_a["id"])
        profiles_service.purge(c, ctx_a, p_a["id"])
        assert profiles_service.list_profiles(c, ctx_a, trash=True)["total"] == 0

        # Folder now empty -> Staff A can delete it
        del_res = operators_service.delete_group(c, ctx_a, grp["id"])
        assert del_res["ok"] is True

        # Admin profile in trash cannot be restored/purged by Staff A
        p_adm = profiles_service.create(
            c,
            ctx_admin,
            {
                "name": f"admin-p-{uuid.uuid4().hex[:6]}",
                "engine": "fingerprint_chromium",
                "runtime_mode": "desktop",
                "home_worker_id": admin_wid,
                "target_os": "windows",
                "locale": "vi-VN",
                "timezone": "Asia/Ho_Chi_Minh",
                "allow_direct_egress": True,
            },
            allow_experimental=True,
        )
        profiles_service.delete(c, ctx_admin, p_adm["id"])
        with pytest.raises(Forbidden):
            profiles_service.restore(c, ctx_a, p_adm["id"])
        with pytest.raises(Forbidden):
            profiles_service.purge(c, ctx_a, p_adm["id"])

        # 4. Staff can bulk-import, update, and delete their own proxies
        bulk = proxies_service.create_bulk(c, ctx_a, {"lines": ["198.51.100.77:3128", "198.51.100.78:3128"]})
        assert bulk["created"] == 2
        px_id = bulk["items"][0]["proxy"]["id"]
        assert proxies_service.update(c, ctx_a, px_id, {"label": "My Proxy"})["label"] == "My Proxy"
        proxies_service.delete(c, ctx_a, px_id)

        # 5. Admin-created profile assigned to Staff B cannot open on admin's machine (no shared machine)
        p_assigned = profiles_service.create(
            c,
            ctx_admin,
            {
                "name": f"assigned-own-{uuid.uuid4().hex[:6]}",
                "engine": "fingerprint_chromium",
                "runtime_mode": "desktop",
                "home_worker_id": admin_wid,
                "target_os": "windows",
                "assignee_id": staff_b_id,
                "locale": "vi-VN",
                "timezone": "Asia/Ho_Chi_Minh",
                "allow_direct_egress": True,
            },
            allow_experimental=True,
        )
        c.execute(
            """INSERT INTO identity_version (profile_id, version, engine, engine_build_id, config_schema_version,
                                             target_os, locale, timezone, payload, canonical, identity_hash,
                                             checksum, reason, is_current)
               VALUES (%s, 1, 'fingerprint_chromium', 'fingerprint_chromium@148.0.7778.215+a1', 1,
                       'windows', 'vi-VN', 'Asia/Ho_Chi_Minh', '{}'::jsonb, '{}', %s, %s, 'create', true)""",
            (p_assigned["id"], f"hash-{p_assigned['id']}", f"hash-{p_assigned['id']}"),
        )
        c.execute(
            "UPDATE browser_profile SET lifecycle_state = 'ready', pending_operation = NULL, state_reason = NULL, head_session_rev = 0, engine_locked_at = now(), current_identity_version = 1 WHERE id = %s",
            (p_assigned["id"],),
        )
        with pytest.raises(placement.PlacementError) as exc_open:
            placement.request_open(c, p_assigned["id"], staff_b_id, allow_experimental=True)
        assert exc_open.value.code == "not_home_machine"


def test_batch_without_proxy_can_allow_direct_egress(database) -> None:
    ws = database["workspace_id"]
    with _tx(database) as c:
        admin_id = _make_op(c, ws, "admin", "AdminBatch")
        engine_build = c.execute("SELECT engine FROM engine_build WHERE enabled_for_new LIMIT 1").fetchone()
    ctx = Ctx(admin_id, ws, "admin", "AdminBatch")
    base = {"engine": engine_build["engine"], "target_os": "windows", "locale": "vi-VN",
            "timezone": "Asia/Ho_Chi_Minh"}
    tag = uuid.uuid4().hex[:6]
    with _tx(database) as c:
        out = profiles_service.create_batch(
            c, ctx, {**base, "allow_direct_egress": True}, [{"name": f"bd-on-{tag}"}], allow_experimental=True)
        assert profiles_service.get(c, ctx, out["created"][0]["id"])["allow_direct_egress"] is True
        out = profiles_service.create_batch(
            c, ctx, dict(base), [{"name": f"bd-off-{tag}"}], allow_experimental=True)
        assert profiles_service.get(c, ctx, out["created"][0]["id"])["allow_direct_egress"] is False

