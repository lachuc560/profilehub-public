"""Instant-ready profiles (inline identity) and "open on the machine I clicked from"."""

from __future__ import annotations

import contextlib
import secrets
import tempfile
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg.rows import dict_row

from profilehub.coordinator import initial, placement
from profilehub.coordinator.store import ObjectStore
from profilehub.services import profiles as profiles_service
from profilehub.services.common import Ctx

pytestmark = pytest.mark.db


def _env(name: str) -> str | None:
    import os

    if os.environ.get(name):
        return os.environ[name]
    env = Path(__file__).resolve().parents[2] / ".dev" / "profilehub.env"
    if env.exists():
        for line in env.read_text().splitlines():
            if line.startswith(name + "="):
                return line.split("=", 1)[1]
    return None


@contextlib.contextmanager
def _tx(database):
    with psycopg.connect(database["url"], row_factory=dict_row) as conn:
        yield conn


def _op(c, ws, role, name):
    return c.execute(
        """INSERT INTO operator (workspace_id, email, name, role, password_hash, mfa_required)
           VALUES (%s, %s, %s, %s, 'hash', %s) RETURNING id""",
        (ws, f"{name}-{uuid.uuid4().hex[:6]}@example.test", name, role, role == "admin")).fetchone()["id"]


def _worker(c, wid, owner, engines):
    import json

    c.execute(
        """INSERT INTO worker (id, worker_class, arch, host_os, owner_operator_id, boot_id, state, reconciled_at,
                               last_seen_at, capacity_slots, image_digests)
           VALUES (%s, 'desktop-windows-x86_64', 'x86_64', 'windows', %s, %s, 'online', now(), now(), 5, %s::jsonb)""",
        (wid, owner, f"boot-{wid}", json.dumps({e: "local" for e in engines})))


def _make_ready(c, pid):
    c.execute(
        """INSERT INTO identity_version (profile_id, version, engine, engine_build_id, config_schema_version,
                                         target_os, locale, timezone, payload, canonical, identity_hash,
                                         checksum, reason, is_current)
           VALUES (%s, 1, 'fingerprint_chromium', 'fingerprint_chromium@148.0.7778.215+a1', 1,
                   'windows', 'vi-VN', 'Asia/Ho_Chi_Minh', '{}'::jsonb, '{}', %s, %s, 'create', true)""",
        (pid, f"hash-{pid}", f"hash-{pid}"))
    c.execute("""UPDATE browser_profile SET lifecycle_state = 'ready', pending_operation = NULL, state_reason = NULL,
                 head_session_rev = 0, engine_locked_at = now(), current_identity_version = 1 WHERE id = %s""", (pid,))


def test_inline_identity_makes_a_new_profile_ready(database):
    endpoint = _env("PROFILEHUB_S3_ENDPOINT")
    if not endpoint:
        pytest.skip("no S3 endpoint configured")
    store = ObjectStore(endpoint, _env("PROFILEHUB_S3_ACCESS_KEY"), _env("PROFILEHUB_S3_SECRET_KEY"),
                        f"ph-inl-{secrets.token_hex(4)}")
    store.ensure_bucket()
    ws = database["workspace_id"]
    with _tx(database) as c:
        admin = _op(c, ws, "admin", "AdminInline")
        build = c.execute("SELECT 1 FROM engine_build WHERE engine = 'aliasmode_chromium' AND enabled_for_new").fetchone()
        c.commit()
    if build is None:
        pytest.skip("aliasmode_chromium not enabled in this database")
    ctx = Ctx(admin, ws, "admin", "AdminInline")
    with _tx(database) as c:
        p = profiles_service.create(c, ctx, {
            "name": f"inline-{uuid.uuid4().hex[:6]}", "engine": "aliasmode_chromium", "target_os": "windows",
            "locale": "vi-VN", "timezone": "Asia/Ho_Chi_Minh", "allow_direct_egress": True}, allow_experimental=True)
        c.commit()

    @contextlib.contextmanager
    def tx():
        with psycopg.connect(database["url"], row_factory=dict_row) as conn, conn.transaction():
            yield conn

    assert initial.initialize_inline(tx, store, Path(tempfile.mkdtemp()), database["key"], p["id"]) is True
    with _tx(database) as c:
        got = profiles_service.get(c, ctx, p["id"])
    assert got["state"] == "ready" and got["head_rev"] == 0 and got["identity"] is not None
    # Nothing left for the worker job to do.
    assert initial.initialize_inline(tx, store, Path(tempfile.mkdtemp()), database["key"], p["id"]) is False


def test_open_runs_on_the_machine_clicked_from_and_never_hops(database):
    ws = database["workspace_id"]
    with _tx(database) as c:
        admin = _op(c, ws, "admin", "AdminPref")
        staff = _op(c, ws, "staff", "StaffPref")
        other = _op(c, ws, "staff", "OtherPref")
        admin_w, staff_w = f"win-adm-{uuid.uuid4().hex[:6]}", f"win-stf-{uuid.uuid4().hex[:6]}"
        _worker(c, admin_w, admin, ["fingerprint_chromium"])
        _worker(c, staff_w, staff, [])  # the staff machine has no engine yet
        c.commit()
        ctx_admin = Ctx(admin, ws, "admin", "AdminPref")
        p = profiles_service.create(c, ctx_admin, {
            "name": f"pref-{uuid.uuid4().hex[:6]}", "engine": "fingerprint_chromium", "runtime_mode": "desktop",
            "home_worker_id": admin_w, "assignee_id": staff, "target_os": "windows", "locale": "vi-VN", "timezone": "Asia/Ho_Chi_Minh",
            "allow_direct_egress": True}, allow_experimental=True)
        _make_ready(c, p["id"])
        c.commit()

    with _tx(database) as c:
        # No engine on the machine it was clicked from: refused, not moved to another machine.
        with pytest.raises(placement.PlacementError) as e:
            placement.request_open(c, p["id"], staff, allow_experimental=True, preferred_worker_id=staff_w)
        assert e.value.code == "preferred_worker_missing_engine"
    with _tx(database) as c:
        # Somebody else's machine.
        with pytest.raises(placement.PlacementError) as e:
            placement.request_open(c, p["id"], other, allow_experimental=True, preferred_worker_id=staff_w)
        assert e.value.code == "preferred_worker_forbidden"
    with _tx(database) as c:
        c.execute("""UPDATE worker SET image_digests = '{"fingerprint_chromium": "local"}'::jsonb WHERE id = %s""",
                  (staff_w,))
        out = placement.request_open(c, p["id"], staff, allow_experimental=True, preferred_worker_id=staff_w)
        assert out["runtime"]["worker_id"] == staff_w
        c.commit()


def test_probe_text_checks_a_pasted_proxy_without_saving_or_leaking_it():
    from profilehub.services import proxies as proxies_service
    from profilehub.services.common import ServiceError

    seen = {}

    def fake_probe(protocol, host, port, username, password):
        seen.update(protocol=protocol, host=host, port=port, username=username, password=password)
        return {"ok": True, "exit_ip": "198.51.100.7", "country": "US", "timezone": "America/New_York",
                "latency_ms": 120, "error_code": None, "error": None, "details": {}}

    ctx = Ctx(uuid.uuid4(), uuid.uuid4(), "staff", "S")
    out = proxies_service.probe_text(ctx, "socks5://u:secret@203.0.113.9:1080", probe=fake_probe)
    assert out["check"]["country"] == "US" and out["check"]["timezone"] == "America/New_York"
    assert seen["protocol"] == "socks5" and seen["host"] == "203.0.113.9" and seen["password"] == "secret"
    assert "secret" not in repr(out)
    for bad in ("", "not a proxy", "http://:80"):
        with pytest.raises(ServiceError):
            proxies_service.probe_text(ctx, bad, probe=fake_probe)
