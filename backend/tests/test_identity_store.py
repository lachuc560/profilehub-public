"""Identities round-trip exactly (migration 0009, found by the M2 DEV E2E). Real Postgres."""

from __future__ import annotations

import contextlib
import uuid

import psycopg
import pytest
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from profilehub.coordinator.core import CoordinatorError
from profilehub.coordinator.identity import load_identity, store_identity
from profilehub.engines.contract import canonical_sha256

pytestmark = pytest.mark.db
BUILD = "camoufox@156.0.1-beta.36+a1"
FLOAT32_MAX = 3.4028234663852886e+38  # Camoufox audio fingerprint: AudioParam max/min values
IDENTITY = {"engine": "camoufox", "engine_build_id": BUILD, "config_schema_version": 1, "target_os": "windows",
            "locale": "en-US", "timezone": "UTC", "geolocation": {"latitude": 40.7, "longitude": -74.0, "accuracy": 50.0},
            "payload": {"fpgen": {"audio": {"values": {"gain": {"maxValue": FLOAT32_MAX, "minValue": -FLOAT32_MAX}}}},
                        "camou_config": {"screen.width": 1920}}}


@pytest.fixture(scope="module")
def tx(database):
    @contextlib.contextmanager
    def _tx():
        with psycopg.connect(database["url"], row_factory=dict_row) as conn, conn.transaction():
            yield conn

    return _tx


def profile(tx, ws) -> uuid.UUID:
    with tx() as c:
        return c.execute("""INSERT INTO browser_profile (workspace_id, name, engine, engine_build_id, target_os,
                                identity_request) VALUES (%s, %s, 'camoufox', %s, 'windows', %s) RETURNING id""",
                         (ws, f"id-{uuid.uuid4().hex[:6]}", BUILD, Jsonb({}))).fetchone()["id"]


def test_jsonb_alone_would_change_a_large_float(tx):
    with tx() as c:
        back = c.execute("SELECT %s::jsonb AS v", (Jsonb({"x": FLOAT32_MAX}),)).fetchone()["v"]["x"]
    assert back == 340282346638528860000000000000000000000 and isinstance(back, int)  # what the E2E hit


def test_an_identity_comes_back_exactly(tx, database):
    pid = profile(tx, database["workspace_id"])
    with tx() as c:
        checksum = store_identity(c, pid, 1, IDENTITY)
    with tx() as c:
        identity, got, version = load_identity(c, pid)
    gain = identity["payload"]["fpgen"]["audio"]["values"]["gain"]
    assert gain["maxValue"] == FLOAT32_MAX and isinstance(gain["maxValue"], float)
    assert got == checksum == canonical_sha256(identity) and version == 1


def test_a_row_whose_columns_no_longer_match_its_checksum_is_refused(tx, database):
    """An older row without the exact text: rebuilt from the columns, and its
    jsonb copy changed the float, so the checksum no longer matches: no launch."""
    pid = profile(tx, database["workspace_id"])
    other = {**IDENTITY, "payload": {**IDENTITY["payload"], "camou_config": {"screen.width": 1366}}}  # no clone
    with tx() as c:
        store_identity(c, pid, 1, other)
        c.execute("UPDATE identity_version SET canonical = NULL WHERE profile_id = %s", (pid,))
    with tx() as c, pytest.raises(CoordinatorError) as e:
        load_identity(c, pid)
    assert e.value.code == "identity_corrupt"
