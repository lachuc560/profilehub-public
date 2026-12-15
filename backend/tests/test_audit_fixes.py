"""Regression tests for security, integrity, coordinator, and engine fixes from the system audit."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from uuid import uuid4

import psycopg
import pyotp
import pytest
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from profilehub.api.app import create_app
from profilehub.config import Settings
from profilehub.coordinator.store import LocalObjectStore, StoreError
from profilehub.engines.contract import IdentityRequest, ProxyConfig
from profilehub.engines.shardx_chromium import ShardxChromiumProvider, _apply_request
from profilehub.services import auth as auth_service
from profilehub.services import profiles, proxy_probe
from profilehub.vendor.foxprofile.chrome_engine.proxy_bridge import (
    Upstream,
    UpstreamError,
    _socks5_connect,
)
from tests.conftest import Client, _make_operator


def test_local_object_store_rejects_windows_and_posix_traversal(tmp_path) -> None:
    store = LocalObjectStore(tmp_path / "objects")
    for bad_key in (
        "..\\escape.txt",
        "ws\\..\\escape.txt",
        "C:\\Windows\\System32\\cmd.exe",
        "/etc/passwd",
        "ws/../escape",
        "ws/foo\x00bar",
        "",
    ):
        with pytest.raises(StoreError):
            store._path(bad_key)
    ok_path = store._path("ws/prof/snap.enc")
    assert ok_path.is_relative_to((tmp_path / "objects").resolve())


def test_proxy_probe_blocks_private_hosts_non_ip_and_formats_ipv6(monkeypatch) -> None:
    monkeypatch.delenv("PROFILEHUB_ALLOW_PRIVATE_PROXIES", raising=False)
    assert proxy_probe.proxy_url("http", "2001:db8::1", 8080, "u", "p") == "http://u:p@[2001:db8::1]:8080"
    assert ProxyConfig("socks5", "2001:db8::1", 1080).url() == "socks5://[2001:db8::1]:1080"

    blocked = proxy_probe.probe("http", "127.0.0.1", 8080, None, None)
    assert blocked["ok"] is False and blocked["error_code"] == "proxy_host_blocked"

    meta_blocked = proxy_probe.probe("http", "169.254.169.254", 80, None, None)
    assert meta_blocked["ok"] is False and meta_blocked["error_code"] == "proxy_host_blocked"

    monkeypatch.setattr(proxy_probe, "_http_get", lambda *_a, **_kw: (200, "<html>captive portal</html>"))
    captive = proxy_probe.probe("http", "93.184.216.34", 8080, None, None)
    assert captive["ok"] is False and captive["error_code"] == "proxy_probe_failed"


def test_proxy_bridge_rejects_oversized_socks5_host() -> None:
    class _DummyWriter:
        def write(self, _data: bytes) -> None:
            pass

        async def drain(self) -> None:
            pass

    class _DummyReader:
        def __init__(self) -> None:
            self._replies = [b"\x05\x00"]

        async def readexactly(self, n: int) -> bytes:
            return self._replies.pop(0)[:n]

    long_host = "a." * 130 + "example.com"
    with pytest.raises(UpstreamError, match="Hostname too long"):
        asyncio.run(_socks5_connect(_DummyReader(), _DummyWriter(), Upstream("socks5", "198.51.100.1", 1080), long_host, 443))


def test_shardx_provider_lifecycle_and_locale_dedup() -> None:
    provider = ShardxChromiumProvider()
    for method in ("start", "stop", "diagnostics", "reset_web_storage", "web_storage_origins"):
        assert callable(getattr(provider, method)), f"missing {method}"
    assert "lockfile" in provider.session_exclusions()

    persona = {"navigator": {}, "screen": {}, "window": {}, "client_hints": {}, "webgl": {"renderer": "RTX"}}
    req = IdentityRequest(
        target_os="windows",
        locale="en-US",
        timezone="America/New_York",
        seed=12345,
    )
    out = _apply_request(persona, req)
    assert out["navigator"]["languages"] == ["en-US", "en"]
    assert out["navigator"]["accept_language"] == "en-US,en;q=0.9"

    summary = profiles._identity_summary(
        {
            "version": 1,
            "engine_build_id": ShardxChromiumProvider.build.id,
            "target_os": "windows",
            "locale": "en-US",
            "timezone": "America/New_York",
            "geolocation": None,
            "checksum": "abc123",
            "created_at": datetime.now(UTC),
            "payload": out,
        }
    )
    assert summary["headline"]["user_agent"] is not None
    assert summary["headline"]["webgl"] == "RTX"


def test_docker_backend_direct_egress_spec(monkeypatch) -> None:
    from profilehub.agent import runtime_backend as rb

    backend = object.__new__(rb.DockerRuntimeBackend)
    backend.cfg = type(
        "Cfg",
        (),
        {"preflight_url": "https://probe.example/ip", "preflight_scope": "production", "preflight": lambda *a: {}},
    )()
    backend.live = {
        "rid": type(
            "L",
            (),
            {"material": {"identity": {}, "proxy": None, "profile_id": "p", "start_urls": []}, "token": "t", "overlay": None},
        )()
    }
    backend.page_control = False
    monkeypatch.setattr(rb.subprocess, "Popen", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("stop-before-docker")))
    with pytest.raises(RuntimeError, match="stop-before-docker"):
        backend.start(type("H", (), {"grant": type("G", (), {"runtime_id": "rid", "fencing_token": 1})(), "name": "n"})(), {})


@pytest.mark.db
def test_bulk_proxy_redacts_passwords_and_direct_exclusivity(admin: Client) -> None:
    r = admin.post(
        "/api/v1/proxies/bulk",
        json={"lines": ["socks5://alice:SuperSecret99@198.51.100.77:1080", "198.51.100.78:8080:bob:SecretPass88"]},
        ok=True,
    )
    body = r.json()
    assert body["created"] == 2
    dumped = str(body)
    assert "SuperSecret99" not in dumped
    assert "SecretPass88" not in dumped

    p_dir = admin.post(
        "/api/v1/profiles",
        json={
            "name": "Direct Excl Test",
            "engine": "fingerprint_chromium",
            "target_os": "windows",
            "locale": "en-US",
            "timezone": "America/New_York",
            "allow_direct_egress": True,
        },
        ok=True,
    ).json()
    px_id = body["items"][0]["proxy"]["id"]
    r_rep = admin.post(f"/api/v1/profiles/{p_dir['id']}/proxy", json={"proxy_id": px_id})
    assert r_rep.status_code == 400 and r_rep.json()["error"]["code"] == "direct_egress_with_proxy"


@pytest.mark.db
def test_binding_conflict_resolved_and_purge_committed_r0(admin: Client, database) -> None:
    px = admin.post("/api/v1/proxies", json={"text": "198.51.100.90:8080"}, ok=True).json()
    px2 = admin.post("/api/v1/proxies", json={"text": "198.51.100.91:8080"}, ok=True).json()
    p1 = admin.post(
        "/api/v1/profiles",
        json={
            "name": "Conflict P1",
            "engine": "fingerprint_chromium",
            "target_os": "windows",
            "locale": "en-US",
            "timezone": "America/New_York",
            "proxy_id": px["id"],
        },
        ok=True,
    ).json()
    admin.delete(f"/api/v1/profiles/{p1['id']}", ok=True)
    p2 = admin.post(
        "/api/v1/profiles",
        json={
            "name": "Conflict P2",
            "engine": "fingerprint_chromium",
            "target_os": "windows",
            "locale": "en-US",
            "timezone": "America/New_York",
            "proxy_id": px["id"],
        },
        ok=True,
    ).json()
    assert p2["proxy"]["id"] == px["id"]

    restored = admin.post(f"/api/v1/profiles/{p1['id']}/restore", ok=True).json()
    assert restored["state"] == "binding_conflict"

    fixed = admin.patch(f"/api/v1/profiles/{p1['id']}", json={"proxy_id": px2["id"]}, ok=True).json()
    assert fixed["state"] == "maintenance"
    assert fixed["proxy"]["id"] == px2["id"]

    # Seed committed r0 without operation_artifact (same as initial.commit_r0) and purge cleanly
    with psycopg.connect(database["url"], row_factory=dict_row, autocommit=True) as conn:
        op_id, snap_id = uuid4(), uuid4()
        conn.execute(
            "INSERT INTO checkpoint_operation (operation_id, profile_id, kind, fencing_token, snapshot_id, state, finished_at) "
            "VALUES (%s, %s, 'initial', 1, %s, 'committed', now())",
            (op_id, p1["id"], snap_id),
        )
        conn.execute(
            "INSERT INTO session_snapshot (snapshot_id, operation_id, profile_id, fencing_token, kind, format, "
            "engine, engine_build_id, object_key, size, identity_version, status) "
            "VALUES (%s, %s, %s, 1, 'initial', 'chromium-user-data/v1', 'fingerprint_chromium', "
            "'fingerprint_chromium@148.0.7778.215+a1', %s, 1024, 1, 'committed')",
            (snap_id, op_id, p1["id"], f"test/{p1['id']}/{snap_id}"),
        )
        conn.execute(
            "INSERT INTO session_revision (profile_id, rev, snapshot_id, operation_id, kind) "
            "VALUES (%s, 0, %s, %s, 'initial')",
            (p1["id"], snap_id, op_id),
        )
        conn.execute(
            "UPDATE browser_profile SET lifecycle_state = 'ready', pending_operation = NULL, "
            "head_session_rev = 0, last_commit_at = now(), engine_locked_at = now() WHERE id = %s",
            (p1["id"],),
        )
    admin.delete(f"/api/v1/profiles/{p1['id']}", ok=True)
    admin.delete(f"/api/v1/profiles/{p1['id']}/purge", ok=True)
    assert admin.get(f"/api/v1/profiles/{p1['id']}").status_code == 404


@pytest.mark.db
def test_auth_security_mfa_rate_limit_non_ascii_and_cross_workspace_idor(app, database) -> None:
    # Non-ASCII token must hash cleanly and resolve to 401/AuthError, never 500 UnicodeEncodeError
    with psycopg.connect(database["url"], row_factory=dict_row) as conn, pytest.raises(auth_service.AuthError):
        auth_service.resolve_session(conn, "không-hợp-lệ", 60)

    # MFA verify rate limiting + token rotation
    op, pw = _make_operator(database, "mfa-rate@example.test", "admin")
    c = Client(app, op["email"], pw)
    c.login(mfa=False)
    seed = c.post("/api/v1/auth/mfa/enroll", ok=True).json()["seed"]
    old_sess = c.http.cookies.get("ph_session")
    c.post("/api/v1/auth/mfa/confirm", json={"code": pyotp.TOTP(seed).now()}, ok=True)
    assert c.http.cookies.get("ph_session") != old_sess

    # Wrong MFA attempts hit rate limit
    with psycopg.connect(database["url"], autocommit=True) as conn:
        conn.execute("UPDATE operator SET mfa_last_step = NULL WHERE id = %s", (op["id"],))
    c2 = Client(app, op["email"], pw)
    c2.login(mfa=False)
    for _ in range(10):
        r_bad = c2.post("/api/v1/auth/mfa/verify", json={"code": "000000"})
        assert r_bad.status_code == 400
    assert c2.post("/api/v1/auth/mfa/verify", json={"code": "000000"}).status_code == 429
    auth_service.mfa_limiter._hits.clear()

    # Cross-workspace operator grant IDOR blocked + self-demotion blocked
    with psycopg.connect(database["url"], row_factory=dict_row, autocommit=True) as conn:
        other_ws = conn.execute("INSERT INTO workspace (name) VALUES ('Other WS') RETURNING id").fetchone()["id"]
    other_op, _ = _make_operator(database, "other-ws-op@example.test", "staff")
    with psycopg.connect(database["url"], autocommit=True) as conn:
        conn.execute("UPDATE operator SET workspace_id = %s WHERE id = %s", (other_ws, other_op["id"]))
    assert c.get(f"/api/v1/operators/{other_op['id']}/grants").status_code == 404
    assert c.patch(f"/api/v1/operators/{op['id']}", json={"role": "staff"}).status_code == 400


@pytest.mark.db
def test_production_security_headers_and_hidden_openapi(settings) -> None:
    prod_settings = Settings(
        database_url=settings.database_url,
        master_key_file=settings.master_key_file,
        environment="production",
        cookie_secure=True,
        allowed_origins=("https://testserver",),
    )
    prod_app = create_app(prod_settings)
    with TestClient(prod_app, base_url="https://testserver") as client:
        assert client.get("/api/v1/docs").status_code == 404
        assert client.get("/api/v1/openapi.json").status_code == 404
        health = client.get("/api/v1/health")
        assert health.status_code == 200
        assert "Content-Security-Policy" in health.headers
        assert health.headers.get("Permissions-Policy") == "camera=(), microphone=(), geolocation=()"
        assert "Strict-Transport-Security" in health.headers
