"""A ShardX profile from create to ready, using the real provider (review 20/11, item 4).

Each piece had a unit test; this one proves they line up: the service pins a persona, the
agent's digest makes the machine eligible for the engine, the identity that comes back is
accepted (persona included), r0 commits, and the profile reaches `ready`.
"""
from __future__ import annotations

import uuid

import pytest
from psycopg.types.json import Jsonb

from profilehub.coordinator import core, initial, placement
from profilehub.engines import get_provider
from profilehub.engines.contract import IdentityRequest
from profilehub.engines.shardx_chromium import library_dir
from profilehub.services import profiles

pytestmark = pytest.mark.db

import contextlib

import psycopg
from psycopg.rows import dict_row

from profilehub.coordinator.store import LocalObjectStore


@pytest.fixture
def tx(database, tmp_path):
    @contextlib.contextmanager
    def run():
        with psycopg.connect(database["url"], row_factory=dict_row) as conn, conn.transaction():
            yield conn

    return run


@pytest.fixture
def store(tmp_path):
    return LocalObjectStore(tmp_path / "objects")


needs_library = pytest.mark.skipif(not library_dir().is_dir(), reason="persona library not vendored")


def _admin(tx, ws):
    with tx() as c:
        row = c.execute("SELECT id FROM operator WHERE workspace_id = %s AND role = 'admin' LIMIT 1",
                        (ws,)).fetchone()
        if row is not None:
            return row["id"]
        from profilehub.services import operators

        created = operators.create_operator(c, None, ws, f"admin-{uuid.uuid4().hex[:6]}@test.local", "Admin",
                                           "admin", "correct horse battery")
        return created["id"] if isinstance(created, dict) else created


def _machine(tx, owner) -> str:
    wid = f"w-shardx-{uuid.uuid4().hex[:6]}"
    with tx() as c:
        c.execute("""INSERT INTO worker (id, worker_class, arch, boot_id, host_os, owner_operator_id, reconciled_at,
                                        last_seen_at)
                     VALUES (%s, 'desktop', 'arm64', 'b', 'macos', %s, now(), now())""", (wid, owner))
    return wid


@needs_library
def test_create_identity_ready_and_open_on_a_machine_that_reports_shardx(tx, database, store):
    from profilehub.services.common import Ctx

    ws = database["workspace_id"]
    owner = _admin(tx, ws)
    wid = _machine(tx, owner)
    ctx = Ctx(operator_id=owner, workspace_id=ws, role="admin", name="t")

    with tx() as c:  # the machine can run the engine
        core.report_images(c, wid, {"fingerprint_chromium": "native:x", "shardx_chromium": "native:y"})

    with tx() as c:
        p = profiles.create(c, ctx, {"name": f"e2e-{uuid.uuid4().hex[:6]}", "engine": "shardx_chromium",
                                     "runtime_mode": "desktop", "home_worker_id": wid,
                                     "locale": "en-US", "timezone": "America/New_York",
                                     "target_os": "macos"}, allow_experimental=True)
    assert p["target_os"] == "macos", "the persona takes the machine's OS unless drift is allowed"

    with tx() as c:
        req = c.execute("SELECT identity_request FROM browser_profile WHERE id = %s", (p["id"],)).fetchone()[
            "identity_request"]
    assert req["persona"], "the persona is pinned at create time"

    # What the agent would generate, through the same provider and pinned build.
    identity = get_provider("shardx_chromium").generate_identity(IdentityRequest(
        target_os=req["target_os"], locale=req["locale"], timezone=req["timezone"], seed=req.get("seed"),
        device=req.get("device"), persona=req.get("persona")))
    with tx() as c:
        c.execute("INSERT INTO worker_command (worker_id, kind, payload) VALUES (%s, 'identity', %s)",
                  (wid, Jsonb({"profile_id": str(p["id"])})))
        op = initial.accept_identity(c, wid, p["id"], {**identity.canonical()})

    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        initial.commit_r0(tx, store, Path(tmp), database["key"], p["id"], op)

    with tx() as c:
        row = c.execute("SELECT lifecycle_state, fingerprint_summary FROM browser_profile WHERE id = %s",
                        (p["id"],)).fetchone()
    assert row["lifecycle_state"] == "ready"
    assert row["fingerprint_summary"]["persona"] == req["persona"]
    assert row["fingerprint_summary"]["os"] == "macos"

    # And it opens on that machine (the host lock only has to accept the pair).
    with tx() as c:
        placed = placement.request_open(c, p["id"], owner, allow_experimental=True)
    assert placed["runtime"]["worker_id"] == wid
