"""Tests for Desktop Client self-pairing, engine auto-detection, and local proxy guards."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import json
import sys
import threading
import uuid
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer
import psycopg
import pytest
from psycopg.rows import dict_row

from profilehub.coordinator import placement, worker_ops
from profilehub.desktop_client import (
    EmbeddedAgentManager,
    _rewrite_set_cookie_for_http,
    active_update_dir,
    auto_detect_executables,
    build_proxy_app,
    check_and_apply_client_update,
    current_client_version,
    find_web_dist,
    is_allowed_local_origin,
    load_client_config,
    save_client_config,
)
from profilehub.services import client_update, machines as machines_service
from profilehub.services.common import Ctx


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


@pytest.mark.db
def test_pair_self_multi_user_isolation_rotation_and_audit(database) -> None:
    ws = database["workspace_id"]
    with _tx(database) as c:
        admin_id = _make_op(c, ws, "admin", "Admin")
        staff_a_id = _make_op(c, ws, "staff", "StaffA")
        staff_b_id = _make_op(c, ws, "staff", "StaffB")

    ctx_admin = Ctx(admin_id, ws, "admin", "Admin")
    ctx_a = Ctx(staff_a_id, ws, "staff", "StaffA")
    ctx_b = Ctx(staff_b_id, ws, "staff", "StaffB")

    with _tx(database) as c:
        res_a1 = machines_service.pair_self(
            c,
            ctx_a,
            hostname="SHARED-PC.local",
            arch="x86_64",
            os_name="windows",
            worker_api_url="http://127.0.0.1:18081",
        )
        res_b = machines_service.pair_self(
            c,
            ctx_b,
            hostname="SHARED-PC.local",
            arch="x86_64",
            os_name="windows",
            worker_api_url="http://127.0.0.1:18081",
        )
        res_admin = machines_service.pair_self(
            c,
            ctx_admin,
            hostname="SHARED-PC.local",
            arch="x86_64",
            os_name="windows",
        )

        # Same host, different operators -> distinct worker IDs.
        assert res_a1["worker_id"] != res_b["worker_id"]
        assert res_a1["worker_id"] != res_admin["worker_id"]
        assert res_a1["worker_api_url"] == "http://127.0.0.1:18081"
        assert res_a1["owner_operator_id"] == str(staff_a_id)

        # Tokens authenticate to their respective worker_id.
        auth_a = worker_ops.authenticate(c, res_a1["token"])
        assert auth_a == res_a1["worker_id"]
        auth_b = worker_ops.authenticate(c, res_b["token"])
        assert auth_b == res_b["worker_id"]

        # Re-pairing with rotate=True invalidates old token and issues a fresh one.
        # The worker row exists by now (the agent registers on boot): this used to crash with KeyError: 0.
        c.execute(
            """INSERT INTO worker (id, worker_class, arch, boot_id, capacity_slots, state, last_seen_at, host_os, owner_operator_id)
               VALUES (%s, 'desktop-windows-amd64', 'amd64', 'boot-1', 5, 'online', now(), 'windows', %s)
               ON CONFLICT (id) DO NOTHING""",
            (res_a1["worker_id"], staff_a_id),
        )
        res_a2 = machines_service.pair_self(
            c,
            ctx_a,
            hostname="SHARED-PC.local",
            arch="x86_64",
            os_name="windows",
            rotate=True,
        )
        assert res_a2["worker_id"] == res_a1["worker_id"]
        assert res_a2["token"] != res_a1["token"]
        assert worker_ops.authenticate(c, res_a1["token"]) is None
        auth_a2 = worker_ops.authenticate(c, res_a2["token"])
        assert auth_a2 == res_a2["worker_id"]

        # Audit log records machine.pair_self without leaking any plaintext token.
        audit_rows = c.execute(
            "SELECT * FROM audit_event WHERE action = 'machine.pair_self' AND actor_id = %s",
            (staff_a_id,),
        ).fetchall()
        assert len(audit_rows) >= 2
        for row in audit_rows:
            serialized = str(row["details"])
            assert res_a1["token"] not in serialized
            assert res_a2["token"] not in serialized


def test_auto_detect_executables(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "empty_local"))
    monkeypatch.setattr("profilehub.desktop_client._install_search_dirs", lambda: [])
    eng = tmp_path / ".dev" / "engines"
    files = [
        eng / "aliasmode-chromium-159" / "extracted" / "aliasmode-chromium-159.0" / "chrome.exe",
        eng / "aliasmode-firefox-159" / "extracted" / "aliasmode.exe",
        eng / "chromaphore-158" / "extracted" / "chrome.exe",
        eng / "fpc-148-windows" / "ungoogled" / "chrome.exe",
    ]
    for f in files:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"")

    found = auto_detect_executables(tmp_path)
    assert found["aliasmode_chromium"] == str(files[0])
    assert found["aliasmode_firefox"] == str(files[1])
    assert found["chromaphore_chromium"] == str(files[2])
    assert found["fingerprint_chromium"] == str(files[3])


def test_local_origin_guard_and_cookie_rewrite() -> None:
    local = "http://127.0.0.1:51234"
    assert is_allowed_local_origin(None, local) is True
    assert is_allowed_local_origin("http://127.0.0.1:51234", local) is True
    assert is_allowed_local_origin("http://127.0.0.1:9999", local) is False
    assert is_allowed_local_origin("https://evil.example", local) is False

    rewritten = _rewrite_set_cookie_for_http("ph_session=abc; Path=/; HttpOnly; Secure; SameSite=Lax")
    assert "Secure" not in rewritten
    assert "ph_session=abc" in rewritten
    assert "HttpOnly" in rewritten


@pytest.mark.db
def test_sync_engines_endpoint_admin_only(admin, staff) -> None:
    r_staff = staff.post("/api/v1/engines/sync", json={})
    assert r_staff.status_code == 403

    r_admin = admin.post("/api/v1/engines/sync", json={})
    assert r_admin.status_code == 200, r_admin.text
    body = r_admin.json()
    assert body["count"] >= 5
    assert len(body["synced"]) == body["count"]


def test_client_config_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    defaults_file = tmp_path / "client.defaults.json"
    defaults_file.write_text(json.dumps({"server_url": "https://default.example", "slots": 5}), encoding="utf-8")
    monkeypatch.setattr("profilehub.desktop_client.find_bundled_defaults", lambda: defaults_file)

    state_dir = tmp_path / "state"
    cfg = load_client_config(state_dir)
    assert cfg["server_url"] == "https://default.example"
    assert cfg["slots"] == 5

    saved = save_client_config(state_dir, {"server_url": "https://custom.example"})
    assert saved["server_url"] == "https://custom.example"
    assert saved["slots"] == 5


def test_desktop_config_endpoint_updates_and_validates(tmp_path: Path) -> None:
    async def _run() -> None:
        state_dir = tmp_path / "state"
        ui_dir = tmp_path / "web"
        ui_dir.mkdir()
        (ui_dir / "index.html").write_text("<html></html>", encoding="utf-8")

        manager = EmbeddedAgentManager(
            server_url="https://initial.example",
            worker_url_override=None,
            state_dir=state_dir,
            executables={},
            auto_provision=False,
        )
        app = build_proxy_app(
            manager=manager,
            local_port=19240,
            server_url="https://initial.example",
            ui_dir=ui_dir,
            ui_url=None,
        )
        async with TestClient(TestServer(app)) as client:
            bad = await client.post("/__desktop/config", json={"server_url": "ftp://invalid"})
            assert bad.status == 400

            ok = await client.post("/__desktop/config", json={"server_url": "https://updated.example/"})
            assert ok.status == 200
            body = await ok.json()
            assert body["server_url"] == "https://updated.example"
            assert app["server_base"] == "https://updated.example"
            assert load_client_config(state_dir)["server_url"] == "https://updated.example"

    asyncio.run(_run())


def test_auto_detect_executables_macos_bundles(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    eng = tmp_path / "engines"
    mac_files = [
        eng / "aliasmode-chromium-159" / "Aliasmode.app" / "Contents" / "MacOS" / "Chromium",
        eng / "aliasmode-firefox-159" / "AliasmodeFirefox.app" / "Contents" / "MacOS" / "aliasmode",
        eng / "chromaphore-158" / "Chromaphore.app" / "Contents" / "MacOS" / "Chromium",
        eng / "fpc-148-macos" / "Chromium.app" / "Contents" / "MacOS" / "Chromium",
        eng / "shardx-157" / "ShardX.app" / "Contents" / "MacOS" / "ShardX",
    ]
    for f in mac_files:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"")

    monkeypatch.setenv("PROFILEHUB_ENGINES_DIR", str(eng))
    found = auto_detect_executables(tmp_path)
    assert found["aliasmode_chromium"] == str(mac_files[0])
    assert found["aliasmode_firefox"] == str(mac_files[1])
    assert found["chromaphore_chromium"] == str(mac_files[2])
    assert found["fingerprint_chromium"] == str(mac_files[3])
    assert found["shardx_chromium"] == str(mac_files[4])


def test_find_web_dist_honors_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    custom = tmp_path / "custom_web"
    custom.mkdir()
    (custom / "index.html").write_text("<html></html>", encoding="utf-8")
    monkeypatch.setenv("PROFILEHUB_WEB_DIR", str(custom))
    assert find_web_dist(tmp_path) == custom


def test_find_web_dist_skips_vite_source_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    web = repo / "web"
    (web / "dist").mkdir(parents=True)
    (web / "index.html").write_text('<script type="module" src="/src/main.tsx"></script>', encoding="utf-8")
    (web / "package.json").write_text("{}", encoding="utf-8")
    (web / "dist" / "index.html").write_text("<html>built</html>", encoding="utf-8")
    monkeypatch.delenv("PROFILEHUB_WEB_DIR", raising=False)
    # Even when the source folder is passed through the env var, it must be rejected.
    monkeypatch.setenv("PROFILEHUB_WEB_DIR", str(web))
    assert find_web_dist(repo) == web / "dist"


def test_defaults_and_web_found_from_interpreter_after_update(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import profilehub.desktop_client as dc

    install = tmp_path / "install"
    (install / "python").mkdir(parents=True)
    (install / "app" / "web").mkdir(parents=True)
    (install / "app" / "web" / "index.html").write_text("<html></html>", encoding="utf-8")
    (install / "client.defaults.json").write_text(
        json.dumps({"server_url": "https://install.example"}), encoding="utf-8"
    )
    fake_exe = install / "python" / "pythonw.exe"
    fake_exe.write_bytes(b"")

    upd_file = tmp_path / "state" / "updates" / "current" / "profilehub" / "desktop_client.py"
    upd_file.parent.mkdir(parents=True)
    upd_file.write_text("", encoding="utf-8")

    monkeypatch.delenv("PROFILEHUB_WEB_DIR", raising=False)
    monkeypatch.setattr(dc, "__file__", str(upd_file))
    monkeypatch.setattr(sys, "executable", str(fake_exe))
    monkeypatch.chdir(tmp_path)

    found = dc.find_bundled_defaults()
    assert found == install / "client.defaults.json"
    assert dc.load_client_config(tmp_path / "state")["server_url"] == "https://install.example"
    assert dc.find_web_dist(tmp_path / "nonexistent-repo") == install / "app" / "web"


def test_proxy_api_returns_502_when_upstream_unreachable(tmp_path: Path) -> None:
    async def _run() -> None:
        ui_dir = tmp_path / "web"
        ui_dir.mkdir()
        (ui_dir / "index.html").write_text("<html></html>", encoding="utf-8")
        manager = EmbeddedAgentManager(
            server_url="http://127.0.0.1:9",
            worker_url_override=None,
            state_dir=tmp_path / "state",
            executables={},
            auto_provision=False,
        )
        app = build_proxy_app(
            manager=manager,
            local_port=19240,
            server_url="http://127.0.0.1:9",
            ui_dir=ui_dir,
            ui_url=None,
            remote_ui=False,
        )
        async with TestClient(TestServer(app)) as client:
            r = await client.get("/api/v1/auth/me")
            assert r.status == 502
            body = await r.json()
            assert body["error"]["code"] == "upstream_unreachable"

    asyncio.run(_run())


def test_client_version_and_bundle_endpoints(admin) -> None:
    vr = admin.get("/api/v1/client/version")
    assert vr.status_code == 200
    meta = vr.json()
    assert len(meta["version"]) == 16
    assert len(meta["sha256"]) == 64

    br = admin.get(meta["bundle_url"])
    assert br.status_code == 200
    assert hashlib.sha256(br.content).hexdigest() == meta["sha256"]
    with zipfile.ZipFile(io.BytesIO(br.content)) as z:
        assert "profilehub/__init__.py" in z.namelist()
        assert "profilehub/desktop_client.py" in z.namelist()


def test_check_and_apply_client_update_verifies_sha256_and_skips_repeat(tmp_path: Path) -> None:
    bundle = client_update.get_bundle()
    payload = {"bytes": bundle.data, "sha": bundle.sha256, "ver": bundle.version}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/api/v1/client/version":
                body = json.dumps({
                    "version": payload["ver"],
                    "sha256": payload["sha"],
                    "size": len(payload["bytes"]),
                    "bundle_url": "/api/v1/client/bundle.zip",
                }).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
            elif self.path == "/api/v1/client/bundle.zip":
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.end_headers()
                self.wfile.write(payload["bytes"])
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, *_args) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        state_dir = tmp_path / "client_state"
        res1 = check_and_apply_client_update(f"http://127.0.0.1:{port}", state_dir)
        assert res1["updated"] is True
        assert res1["version"] == bundle.version
        v1_dir = state_dir / "updates" / "versions" / bundle.version
        assert (v1_dir / "profilehub" / "__init__.py").is_file()
        assert json.loads((state_dir / "updates" / "active.json").read_text(encoding="utf-8"))["version"] == bundle.version
        assert current_client_version(state_dir) == bundle.version

        # Second check with same version skips download
        res2 = check_and_apply_client_update(f"http://127.0.0.1:{port}", state_dir)
        assert res2["updated"] is False
        assert res2["version"] == bundle.version

        # A newer version lands in its own folder; the running (old) one is never touched.
        payload["ver"] = "secondversion0001"
        res3 = check_and_apply_client_update(f"http://127.0.0.1:{port}", state_dir)
        assert res3["updated"] is True
        assert (v1_dir / "profilehub" / "__init__.py").is_file()
        assert (state_dir / "updates" / "versions" / "secondversion0001" / "profilehub" / "__init__.py").is_file()
        assert current_client_version(state_dir) == "secondversion0001"
        assert active_update_dir(state_dir) == state_dir / "updates" / "versions" / "secondversion0001"

        # Corrupted SHA-256 must be rejected
        payload["sha"] = "0" * 64
        payload["ver"] = "badversion123456"
        with pytest.raises(ValueError, match="SHA-256"):
            check_and_apply_client_update(f"http://127.0.0.1:{port}", state_dir)
    finally:
        server.shutdown()
        server.server_close()


def test_internal_layout_discovery_icon_defaults_and_web(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from profilehub.desktop_client import find_app_icon, find_bundled_defaults, find_web_dist

    root = tmp_path / "ProfileHub"
    internal = root / "_internal"
    (internal / "app" / "web").mkdir(parents=True)
    (internal / "app" / "web" / "index.html").write_text("<html></html>", encoding="utf-8")
    (internal / "AppIcon.ico").write_bytes(b"ico")
    (internal / "client.defaults.json").write_text('{"server_url": "https://example.test"}', encoding="utf-8")

    monkeypatch.delenv("PROFILEHUB_WEB_DIR", raising=False)
    monkeypatch.setattr("profilehub.desktop_client._install_search_dirs", lambda: [root])
    monkeypatch.setattr("profilehub.desktop_client.detect_repo_root", lambda: None)

    assert find_app_icon() == internal / "AppIcon.ico"
    assert find_bundled_defaults() == internal / "client.defaults.json"
    assert find_web_dist(None) is not None


def test_parse_proxy_text_accepts_socks5_and_sock5_variants() -> None:
    from profilehub.services.proxies import parse_proxy_text

    p1 = parse_proxy_text("socks5://203.0.113.10:1080:user1:pass1")
    assert p1 == {"protocol": "socks5", "host": "203.0.113.10", "port": 1080, "username": "user1", "password": "pass1"}
    p2 = parse_proxy_text("sock5://user2:pass2@203.0.113.11:1081")
    assert p2 == {"protocol": "socks5", "host": "203.0.113.11", "port": 1081, "username": "user2", "password": "pass2"}


def test_worker_daemon_auto_stops_when_browser_exits(tmp_path: Path) -> None:
    import time
    from types import SimpleNamespace
    from profilehub.agent.clock import ClockMap
    from profilehub.agent.config import WorkerConfig
    from profilehub.agent.journal import Journal
    from profilehub.agent.worker import Running, WorkerDaemon

    cfg = WorkerConfig(
        worker_id="w-exit",
        worker_class="desktop-windows-amd64",
        arch="amd64",
        coordinator_url="http://127.0.0.1:18081",
        token_file=tmp_path / "tok",
        state_dir=tmp_path / "state",
        backend="native",
        checkpoint_every_s=300,
    )
    rid = uuid.uuid4()
    pid = uuid.uuid4()

    class FakeBackend:
        def has_exited(self, _h) -> bool:
            return True

    daemon = WorkerDaemon(
        cfg,
        SimpleNamespace(),
        FakeBackend(),
        clock=ClockMap(lambda: (time.time(), "b1"), samples=1),
        journal=Journal(tmp_path / "j"),
    )
    daemon.agent.runtimes[rid] = SimpleNamespace(fenced_reason=None)
    daemon.running[rid] = Running(
        grant=SimpleNamespace(runtime_id=rid, profile_id=pid, fencing_token=1, worker_boot_id="b1"),
        material={},
        base_full_rev=0,
        last_checkpoint=10**9,
        started_at=0.0,
    )
    stopped: list[uuid.UUID] = []
    daemon.on_stop = lambda r: stopped.append(r) or {"state": "ready"}  # type: ignore[method-assign]

    stop_ev = threading.Event()
    th = threading.Thread(target=daemon._checkpoints, args=(stop_ev,), daemon=True)
    th.start()
    try:
        deadline = time.monotonic() + 5.0
        while not stopped and time.monotonic() < deadline:
            time.sleep(0.1)
    finally:
        stop_ev.set()
        th.join(timeout=3.0)
    assert stopped == [rid]



def test_auto_detect_ignores_unverified_stale_shardx_engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stale_dir = tmp_path / "ProfileHub" / "engine" / "158.0.8127.36"
    stale_exe = stale_dir / "ShardX-Windows" / "chrome.exe"
    stale_exe.parent.mkdir(parents=True, exist_ok=True)
    stale_exe.write_bytes(b"stale")
    (stale_dir / "engine.json").write_text(
        json.dumps({"engine": "shardx_chromium", "version": "158.0.8127.36", "archive_sha256": "0" * 64, "arch": "amd64"}),
        encoding="utf-8",
    )

    empty_engines = tmp_path / "empty_engines"
    empty_engines.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("PROFILEHUB_ENGINE_DIR", str(tmp_path / "ProfileHub" / "engine"))
    monkeypatch.setenv("PROFILEHUB_ENGINES_DIR", str(empty_engines))
    monkeypatch.setattr("profilehub.desktop_client._install_search_dirs", lambda: [])

    found = auto_detect_executables(tmp_path / "empty-repo")
    assert "shardx_chromium" not in found


def test_provision_extra_engines_installs_shardx_when_missing_from_digests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace
    from profilehub.agent.config import WorkerConfig

    old_exe = tmp_path / "old.exe"
    old_exe.write_bytes(b"old")
    new_exe = tmp_path / "new" / "chrome.exe"
    new_exe.parent.mkdir(parents=True, exist_ok=True)
    new_exe.write_bytes(b"new")

    mgr = EmbeddedAgentManager(
        server_url="http://127.0.0.1:8080",
        worker_url_override=None,
        state_dir=tmp_path / "state",
        executables={"shardx_chromium": str(old_exe)},
        auto_provision=True,
    )
    cfg = WorkerConfig(
        worker_id="w-test",
        worker_class="desktop-windows-amd64",
        arch="amd64",
        coordinator_url="http://127.0.0.1:8080",
        token_file=tmp_path / "tok",
        state_dir=tmp_path / "state",
        backend="native",
        executables={"shardx_chromium": str(old_exe)},
    )

    state = {"installed": False}
    reported: list[dict[str, str]] = []

    class FakeBackend:
        def image_digests(self) -> dict[str, str]:
            d = {"aliasmode_chromium": "native:159:sha256:abc"}
            if state["installed"]:
                d["shardx_chromium"] = "native:158:sha256:def"
            return d

        def cpu_count(self) -> int:
            return 4

    class FakeCoord:
        def report_images(self, worker_id: str, digests: dict[str, str], slots: int, cpus: int) -> None:
            reported.append(dict(digests))

    def fake_ensure_engine(**_kw) -> Path:
        state["installed"] = True
        return new_exe

    monkeypatch.setattr("profilehub.engines.provision.installed_verified", lambda: None)
    monkeypatch.setattr("profilehub.engines.provision.bundled_executable", lambda: None)
    monkeypatch.setattr("profilehub.engines.provision.ensure_engine", fake_ensure_engine)
    monkeypatch.setattr("profilehub.desktop_client.fetch_server_engine_items", lambda *_a, **_kw: [])
    monkeypatch.setattr("profilehub.desktop_client.auto_detect_executables", lambda *_a, **_kw: {})

    mgr._provision_extra_engines([], "tok", cfg, FakeCoord(), FakeBackend(), threading.Event())
    assert state["installed"] is True
    assert mgr.executables["shardx_chromium"] == str(new_exe)
    assert reported and "shardx_chromium" in reported[-1]



def test_aliasmode_cdn_item_and_auth_header_not_sent_to_external_cdn(tmp_path: Path) -> None:
    from profilehub.desktop_client import aliasmode_cdn_item, provision_server_engine_item

    item = aliasmode_cdn_item("windows", "amd64")
    assert item is not None
    assert item["engine"] == "aliasmode_chromium"
    assert item["sha256"] == "eb6eb8dc1f11d728f7e4546fefd3433e23e367878c203ab4f2099a41d113b9c3"
    assert str(item["download_url"]).startswith("https://github.com/aliasmode/aliasmode-chromium/releases/")

    archive = tmp_path / "aliasmode.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("aliasmode-chromium-159.0.8154.34-windows-x64/chrome.exe", b"MZ-aliasmode")
    data = archive.read_bytes()
    sha = hashlib.sha256(data).hexdigest()

    seen_auth: list[str | None] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            seen_auth.append(self.headers.get("Authorization"))
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_args) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        ext_item = {
            "engine": "aliasmode_chromium",
            "version": "159.0.8154.34",
            "folder": "aliasmode-chromium-159",
            "sha256": sha,
            "download_url": f"http://127.0.0.1:{port}/aliasmode.zip",
        }
        provision_server_engine_item("https://control-plane.example", "secret-token", ext_item, tmp_path / "engines")
        assert seen_auth == [None]
    finally:
        server.shutdown()
        server.server_close()


def test_provision_extra_engines_prioritizes_aliasmode_before_shardx(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from profilehub.agent.config import WorkerConfig

    mgr = EmbeddedAgentManager(
        server_url="http://127.0.0.1:8080",
        worker_url_override=None,
        state_dir=tmp_path / "state",
        executables={},
        auto_provision=True,
    )
    cfg = WorkerConfig(
        worker_id="w-prio",
        worker_class="desktop-windows-amd64",
        arch="amd64",
        coordinator_url="http://127.0.0.1:8080",
        token_file=tmp_path / "tok",
        state_dir=tmp_path / "state",
        backend="native",
        executables={},
    )

    order: list[str] = []
    state = {"aliasmode": False, "firefox": False, "shardx": False}

    class FakeBackend:
        def image_digests(self) -> dict[str, str]:
            d: dict[str, str] = {}
            if state["aliasmode"]:
                d["aliasmode_chromium"] = "native:159:sha256:aaa"
            if state["firefox"]:
                d["aliasmode_firefox"] = "native:159:sha256:fff"
            if state["shardx"]:
                d["shardx_chromium"] = "native:158:sha256:bbb"
            return d

        def cpu_count(self) -> int:
            return 4

    class FakeCoord:
        def report_images(self, worker_id: str, digests: dict[str, str], slots: int, cpus: int) -> None:
            return

    def fake_provision_item(_srv, _tok, item, _root, _stop=None, **_kw) -> None:
        eng = str(item["engine"])
        order.append(eng)
        if eng == "aliasmode_chromium":
            state["aliasmode"] = True
        elif eng == "aliasmode_firefox":
            state["firefox"] = True

    def fake_ensure_engine(**_kw) -> Path:
        order.append("shardx_chromium")
        state["shardx"] = True
        p = tmp_path / "shardx" / "chrome.exe"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"s")
        return p

    monkeypatch.setattr("profilehub.desktop_client.provision_server_engine_item", fake_provision_item)
    monkeypatch.setattr("profilehub.desktop_client.fetch_server_engine_items", lambda *_a, **_kw: [])
    monkeypatch.setattr("profilehub.desktop_client.auto_detect_executables", lambda *_a, **_kw: {})
    monkeypatch.setattr("profilehub.engines.provision.installed_verified", lambda: None)
    monkeypatch.setattr("profilehub.engines.provision.bundled_executable", lambda: None)
    monkeypatch.setattr("profilehub.engines.provision.ensure_engine", fake_ensure_engine)
    mgr._provision_extra_engines([], "tok", cfg, FakeCoord(), FakeBackend(), threading.Event())
    assert order == ["aliasmode_chromium", "aliasmode_firefox", "shardx_chromium"]



def test_macos_cdn_items_and_intel_compat() -> None:
    from profilehub.desktop_client import aliasmode_cdn_item, aliasmode_firefox_cdn_item
    from profilehub.engines.aliasmode_chromium import AliasmodeChromiumProvider
    from profilehub.engines.aliasmode_firefox import AliasmodeFirefoxProvider
    from profilehub.engines.contract import IdentityRequest, WorkerClass

    for os_name, arch in (("macos", "arm64"), ("macos", "amd64")):
        c_item = aliasmode_cdn_item(os_name, arch)
        f_item = aliasmode_firefox_cdn_item(os_name, arch)
        assert c_item is not None and len(str(c_item["sha256"])) == 64
        assert f_item is not None and len(str(f_item["sha256"])) == 64

    for provider in (AliasmodeChromiumProvider(), AliasmodeFirefoxProvider()):
        ident = provider.generate_identity(
            IdentityRequest(target_os="macos", locale="en-US", timezone="America/New_York", seed=4242)
        )
        assert provider.check_compat(ident, WorkerClass("m-arm", "arm64", "macos")).level == "ok"
        assert provider.check_compat(ident, WorkerClass("m-x64", "amd64", "macos")).level == "ok"


def test_provision_engine_item_preserves_zip_symlinks_and_rejects_escape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from profilehub.desktop_client import provision_server_engine_item

    def _serve_zip(zbytes: bytes) -> tuple[ThreadingHTTPServer, int]:
        class H(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                self.send_response(200)
                self.send_header("Content-Length", str(len(zbytes)))
                self.end_headers()
                self.wfile.write(zbytes)

            def log_message(self, *_args) -> None:
                return

        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv, srv.server_address[1]

    # 1. Valid relative symlink inside archive
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Chromium.app/Contents/Resources/real.txt", b"ok")
        sym = zipfile.ZipInfo("Chromium.app/Contents/Resources/link.txt")
        sym.create_system = 3
        sym.external_attr = (0o120777 & 0xFFFF) << 16
        z.writestr(sym, b"real.txt")
    data = buf.getvalue()
    sha = hashlib.sha256(data).hexdigest()

    links: list[tuple[str, Path]] = []
    monkeypatch.setattr("profilehub.desktop_client.os.symlink", lambda src, dst: links.append((str(src), Path(dst))))
    srv, port = _serve_zip(data)
    try:
        provision_server_engine_item(
            "https://cp.example",
            "tok",
            {"engine": "aliasmode_chromium", "version": "159", "folder": "mac-sym", "sha256": sha, "download_url": f"http://127.0.0.1:{port}/a.zip"},
            tmp_path / "engines",
        )
        assert len(links) == 1 and links[0][0] == "real.txt" and links[0][1].name == "link.txt"
    finally:
        srv.shutdown()
        srv.server_close()

    # 2. Escaping symlink must be rejected
    bad_buf = io.BytesIO()
    with zipfile.ZipFile(bad_buf, "w") as z:
        bad_sym = zipfile.ZipInfo("Chromium.app/Contents/evil")
        bad_sym.create_system = 3
        bad_sym.external_attr = (0o120777 & 0xFFFF) << 16
        z.writestr(bad_sym, b"../../../../etc/passwd")
    bad_data = bad_buf.getvalue()
    bad_sha = hashlib.sha256(bad_data).hexdigest()

    srv2, port2 = _serve_zip(bad_data)
    try:
        with pytest.raises(ValueError, match="Symlink"):
            provision_server_engine_item(
                "https://cp.example",
                "tok",
                {"engine": "aliasmode_chromium", "version": "159", "folder": "mac-bad", "sha256": bad_sha, "download_url": f"http://127.0.0.1:{port2}/b.zip"},
                tmp_path / "engines",
            )
    finally:
        srv2.shutdown()
        srv2.server_close()


def test_build_client_macos_portable_zip_has_unix_exec_bits_and_no_usr_bin_python(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    scripts_dir = Path(__file__).resolve().parents[2] / "scripts"
    sys.path.insert(0, str(scripts_dir))
    import build_client_macos as bcm

    assert "/usr/bin/python3" not in bcm.INSTALL_COMMAND
    assert "2489be68bae32f95" in bcm.INSTALL_COMMAND
    assert "dcac14758f65167c" in bcm.INSTALL_COMMAND

    monkeypatch.setattr(bcm, "BUILD", tmp_path / "build")
    out_zip = bcm.build_portable_installer("https://profilehub.example.com")
    with zipfile.ZipFile(out_zip, "r") as z:
        assert z.testzip() is None
        for name in ("ProfileHub-macOS/Install-ProfileHub-macOS.command", "ProfileHub-macOS/Uninstall-ProfileHub-macOS.command"):
            info = z.getinfo(name)
            assert info.create_system == 3
            assert (info.external_attr >> 16) == 0o100755
        assert "ProfileHub-macOS/HUONG_DAN_TEST_MACOS.md" in z.namelist()


def test_desktop_client_progress_snapshot_and_callback(tmp_path: Path) -> None:
    from profilehub.desktop_client import EmbeddedAgentManager, provision_server_engine_item

    mgr = EmbeddedAgentManager(
        server_url="http://127.0.0.1:8080",
        worker_url_override=None,
        state_dir=tmp_path / "state",
        executables={},
        auto_provision=False,
    )
    snap = mgr.snapshot()
    assert "progress_pct" in snap and snap["progress_pct"] is None
    assert "progress_label" in snap and snap["progress_label"] is None

    archive = tmp_path / "src.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("aliasmode-chromium-159.0.8154.34-windows-x64/chrome.exe", b"MZ-progress")
    data = archive.read_bytes()
    sha = hashlib.sha256(data).hexdigest()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_args) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    events: list[tuple[int, int, str]] = []
    try:
        item = {
            "engine": "aliasmode_chromium",
            "version": "159",
            "folder": "aliasmode-chromium-159",
            "sha256": sha,
            "download_url": "/eng.zip",
        }
        provision_server_engine_item(
            f"http://127.0.0.1:{port}",
            "tok",
            item,
            tmp_path / "engines",
            progress_cb=lambda done, total, phase: events.append((done, total, phase)),
        )
        phases = [e[2] for e in events]
        assert "download" in phases and "unpack" in phases
        assert events[0][0] == len(data) and events[0][1] == len(data)
    finally:
        server.shutdown()
        server.server_close()


def test_internal_layout_discovery_icon_defaults_and_web(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from profilehub.desktop_client import find_app_icon, find_bundled_defaults, find_web_dist

    root = tmp_path / "ProfileHub"
    internal = root / "_internal"
    (internal / "app" / "web").mkdir(parents=True)
    (internal / "app" / "web" / "index.html").write_text("<html></html>", encoding="utf-8")
    (internal / "AppIcon.ico").write_bytes(b"ico")
    (internal / "client.defaults.json").write_text('{"server_url": "https://example.test"}', encoding="utf-8")

    monkeypatch.delenv("PROFILEHUB_WEB_DIR", raising=False)
    monkeypatch.setattr("profilehub.desktop_client._install_search_dirs", lambda: [root])
    monkeypatch.setattr("profilehub.desktop_client.detect_repo_root", lambda: None)

    assert find_app_icon() == internal / "AppIcon.ico"
    assert find_bundled_defaults() == internal / "client.defaults.json"
    assert find_web_dist(None) is not None


def test_parse_proxy_text_accepts_socks5_and_sock5_variants() -> None:
    from profilehub.services.proxies import parse_proxy_text

    p1 = parse_proxy_text("socks5://203.0.113.10:1080:user1:pass1")
    assert p1 == {"protocol": "socks5", "host": "203.0.113.10", "port": 1080, "username": "user1", "password": "pass1"}
    p2 = parse_proxy_text("sock5://user2:pass2@203.0.113.11:1081")
    assert p2 == {"protocol": "socks5", "host": "203.0.113.11", "port": 1081, "username": "user2", "password": "pass2"}


def test_worker_daemon_auto_stops_when_browser_exits(tmp_path: Path) -> None:
    import time
    from types import SimpleNamespace
    from profilehub.agent.clock import ClockMap
    from profilehub.agent.config import WorkerConfig
    from profilehub.agent.journal import Journal
    from profilehub.agent.worker import Running, WorkerDaemon

    cfg = WorkerConfig(
        worker_id="w-exit",
        worker_class="desktop-windows-amd64",
        arch="amd64",
        coordinator_url="http://127.0.0.1:18081",
        token_file=tmp_path / "tok",
        state_dir=tmp_path / "state",
        backend="native",
        checkpoint_every_s=300,
    )
    rid = uuid.uuid4()
    pid = uuid.uuid4()

    class FakeBackend:
        def has_exited(self, _h) -> bool:
            return True

    daemon = WorkerDaemon(
        cfg,
        SimpleNamespace(),
        FakeBackend(),
        clock=ClockMap(lambda: (time.time(), "b1"), samples=1),
        journal=Journal(tmp_path / "j"),
    )
    daemon.agent.runtimes[rid] = SimpleNamespace(fenced_reason=None)
    daemon.running[rid] = Running(
        grant=SimpleNamespace(runtime_id=rid, profile_id=pid, fencing_token=1, worker_boot_id="b1"),
        material={},
        base_full_rev=0,
        last_checkpoint=10**9,
        started_at=0.0,
    )
    stopped: list[uuid.UUID] = []
    daemon.on_stop = lambda r: stopped.append(r) or {"state": "ready"}  # type: ignore[method-assign]

    stop_ev = threading.Event()
    th = threading.Thread(target=daemon._checkpoints, args=(stop_ev,), daemon=True)
    th.start()
    try:
        deadline = time.monotonic() + 5.0
        while not stopped and time.monotonic() < deadline:
            time.sleep(0.1)
    finally:
        stop_ev.set()
        th.join(timeout=3.0)
    assert stopped == [rid]



def test_auto_detect_ignores_unverified_stale_shardx_engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stale_dir = tmp_path / "ProfileHub" / "engine" / "158.0.8127.36"
    stale_exe = stale_dir / "ShardX-Windows" / "chrome.exe"
    stale_exe.parent.mkdir(parents=True, exist_ok=True)
    stale_exe.write_bytes(b"stale")
    (stale_dir / "engine.json").write_text(
        json.dumps({"engine": "shardx_chromium", "version": "158.0.8127.36", "archive_sha256": "0" * 64, "arch": "amd64"}),
        encoding="utf-8",
    )

    empty_engines = tmp_path / "empty_engines"
    empty_engines.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("PROFILEHUB_ENGINE_DIR", str(tmp_path / "ProfileHub" / "engine"))
    monkeypatch.setenv("PROFILEHUB_ENGINES_DIR", str(empty_engines))
    monkeypatch.setattr("profilehub.desktop_client._install_search_dirs", lambda: [])

    found = auto_detect_executables(tmp_path / "empty-repo")
    assert "shardx_chromium" not in found


def test_provision_extra_engines_installs_shardx_when_missing_from_digests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace
    from profilehub.agent.config import WorkerConfig

    old_exe = tmp_path / "old.exe"
    old_exe.write_bytes(b"old")
    new_exe = tmp_path / "new" / "chrome.exe"
    new_exe.parent.mkdir(parents=True, exist_ok=True)
    new_exe.write_bytes(b"new")

    mgr = EmbeddedAgentManager(
        server_url="http://127.0.0.1:8080",
        worker_url_override=None,
        state_dir=tmp_path / "state",
        executables={"shardx_chromium": str(old_exe)},
        auto_provision=True,
    )
    cfg = WorkerConfig(
        worker_id="w-test",
        worker_class="desktop-windows-amd64",
        arch="amd64",
        coordinator_url="http://127.0.0.1:8080",
        token_file=tmp_path / "tok",
        state_dir=tmp_path / "state",
        backend="native",
        executables={"shardx_chromium": str(old_exe)},
    )

    state = {"installed": False}
    reported: list[dict[str, str]] = []

    class FakeBackend:
        def image_digests(self) -> dict[str, str]:
            d = {"aliasmode_chromium": "native:159:sha256:abc"}
            if state["installed"]:
                d["shardx_chromium"] = "native:158:sha256:def"
            return d

        def cpu_count(self) -> int:
            return 4

    class FakeCoord:
        def report_images(self, worker_id: str, digests: dict[str, str], slots: int, cpus: int) -> None:
            reported.append(dict(digests))

    def fake_ensure_engine(**_kw) -> Path:
        state["installed"] = True
        return new_exe

    monkeypatch.setattr("profilehub.engines.provision.installed_verified", lambda: None)
    monkeypatch.setattr("profilehub.engines.provision.bundled_executable", lambda: None)
    monkeypatch.setattr("profilehub.engines.provision.ensure_engine", fake_ensure_engine)
    monkeypatch.setattr("profilehub.desktop_client.fetch_server_engine_items", lambda *_a, **_kw: [])
    monkeypatch.setattr("profilehub.desktop_client.auto_detect_executables", lambda *_a, **_kw: {})

    mgr._provision_extra_engines([], "tok", cfg, FakeCoord(), FakeBackend(), threading.Event())
    assert state["installed"] is True
    assert mgr.executables["shardx_chromium"] == str(new_exe)
    assert reported and "shardx_chromium" in reported[-1]



def test_aliasmode_cdn_item_and_auth_header_not_sent_to_external_cdn(tmp_path: Path) -> None:
    from profilehub.desktop_client import aliasmode_cdn_item, provision_server_engine_item

    item = aliasmode_cdn_item("windows", "amd64")
    assert item is not None
    assert item["engine"] == "aliasmode_chromium"
    assert item["sha256"] == "eb6eb8dc1f11d728f7e4546fefd3433e23e367878c203ab4f2099a41d113b9c3"
    assert str(item["download_url"]).startswith("https://github.com/aliasmode/aliasmode-chromium/releases/")

    archive = tmp_path / "aliasmode.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("aliasmode-chromium-159.0.8154.34-windows-x64/chrome.exe", b"MZ-aliasmode")
    data = archive.read_bytes()
    sha = hashlib.sha256(data).hexdigest()

    seen_auth: list[str | None] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            seen_auth.append(self.headers.get("Authorization"))
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_args) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        ext_item = {
            "engine": "aliasmode_chromium",
            "version": "159.0.8154.34",
            "folder": "aliasmode-chromium-159",
            "sha256": sha,
            "download_url": f"http://127.0.0.1:{port}/aliasmode.zip",
        }
        provision_server_engine_item("https://control-plane.example", "secret-token", ext_item, tmp_path / "engines")
        assert seen_auth == [None]
    finally:
        server.shutdown()
        server.server_close()


def test_provision_extra_engines_prioritizes_aliasmode_before_shardx(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from profilehub.agent.config import WorkerConfig

    mgr = EmbeddedAgentManager(
        server_url="http://127.0.0.1:8080",
        worker_url_override=None,
        state_dir=tmp_path / "state",
        executables={},
        auto_provision=True,
    )
    cfg = WorkerConfig(
        worker_id="w-prio",
        worker_class="desktop-windows-amd64",
        arch="amd64",
        coordinator_url="http://127.0.0.1:8080",
        token_file=tmp_path / "tok",
        state_dir=tmp_path / "state",
        backend="native",
        executables={},
    )

    order: list[str] = []
    state = {"aliasmode": False, "firefox": False, "shardx": False}

    class FakeBackend:
        def image_digests(self) -> dict[str, str]:
            d: dict[str, str] = {}
            if state["aliasmode"]:
                d["aliasmode_chromium"] = "native:159:sha256:aaa"
            if state["firefox"]:
                d["aliasmode_firefox"] = "native:159:sha256:fff"
            if state["shardx"]:
                d["shardx_chromium"] = "native:158:sha256:bbb"
            return d

        def cpu_count(self) -> int:
            return 4

    class FakeCoord:
        def report_images(self, worker_id: str, digests: dict[str, str], slots: int, cpus: int) -> None:
            return

    def fake_provision_item(_srv, _tok, item, _root, _stop=None, **_kw) -> None:
        eng = str(item["engine"])
        order.append(eng)
        if eng == "aliasmode_chromium":
            state["aliasmode"] = True
        elif eng == "aliasmode_firefox":
            state["firefox"] = True

    def fake_ensure_engine(**_kw) -> Path:
        order.append("shardx_chromium")
        state["shardx"] = True
        p = tmp_path / "shardx" / "chrome.exe"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"s")
        return p

    monkeypatch.setattr("profilehub.desktop_client.provision_server_engine_item", fake_provision_item)
    monkeypatch.setattr("profilehub.desktop_client.fetch_server_engine_items", lambda *_a, **_kw: [])
    monkeypatch.setattr("profilehub.desktop_client.auto_detect_executables", lambda *_a, **_kw: {})
    monkeypatch.setattr("profilehub.engines.provision.installed_verified", lambda: None)
    monkeypatch.setattr("profilehub.engines.provision.bundled_executable", lambda: None)
    monkeypatch.setattr("profilehub.engines.provision.ensure_engine", fake_ensure_engine)
    mgr._provision_extra_engines([], "tok", cfg, FakeCoord(), FakeBackend(), threading.Event())
    assert order == ["aliasmode_chromium", "aliasmode_firefox", "shardx_chromium"]



def test_macos_cdn_items_and_intel_compat() -> None:
    from profilehub.desktop_client import aliasmode_cdn_item, aliasmode_firefox_cdn_item
    from profilehub.engines.aliasmode_chromium import AliasmodeChromiumProvider
    from profilehub.engines.aliasmode_firefox import AliasmodeFirefoxProvider
    from profilehub.engines.contract import IdentityRequest, WorkerClass

    for os_name, arch in (("macos", "arm64"), ("macos", "amd64")):
        c_item = aliasmode_cdn_item(os_name, arch)
        f_item = aliasmode_firefox_cdn_item(os_name, arch)
        assert c_item is not None and len(str(c_item["sha256"])) == 64
        assert f_item is not None and len(str(f_item["sha256"])) == 64

    for provider in (AliasmodeChromiumProvider(), AliasmodeFirefoxProvider()):
        ident = provider.generate_identity(
            IdentityRequest(target_os="macos", locale="en-US", timezone="America/New_York", seed=4242)
        )
        assert provider.check_compat(ident, WorkerClass("m-arm", "arm64", "macos")).level == "ok"
        assert provider.check_compat(ident, WorkerClass("m-x64", "amd64", "macos")).level == "ok"


def test_provision_engine_item_preserves_zip_symlinks_and_rejects_escape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from profilehub.desktop_client import provision_server_engine_item

    def _serve_zip(zbytes: bytes) -> tuple[ThreadingHTTPServer, int]:
        class H(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                self.send_response(200)
                self.send_header("Content-Length", str(len(zbytes)))
                self.end_headers()
                self.wfile.write(zbytes)

            def log_message(self, *_args) -> None:
                return

        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv, srv.server_address[1]

    # 1. Valid relative symlink inside archive
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Chromium.app/Contents/Resources/real.txt", b"ok")
        sym = zipfile.ZipInfo("Chromium.app/Contents/Resources/link.txt")
        sym.create_system = 3
        sym.external_attr = (0o120777 & 0xFFFF) << 16
        z.writestr(sym, b"real.txt")
    data = buf.getvalue()
    sha = hashlib.sha256(data).hexdigest()

    links: list[tuple[str, Path]] = []
    monkeypatch.setattr("profilehub.desktop_client.os.symlink", lambda src, dst: links.append((str(src), Path(dst))))
    srv, port = _serve_zip(data)
    try:
        provision_server_engine_item(
            "https://cp.example",
            "tok",
            {"engine": "aliasmode_chromium", "version": "159", "folder": "mac-sym", "sha256": sha, "download_url": f"http://127.0.0.1:{port}/a.zip"},
            tmp_path / "engines",
        )
        assert len(links) == 1 and links[0][0] == "real.txt" and links[0][1].name == "link.txt"
    finally:
        srv.shutdown()
        srv.server_close()

    # 2. Escaping symlink must be rejected
    bad_buf = io.BytesIO()
    with zipfile.ZipFile(bad_buf, "w") as z:
        bad_sym = zipfile.ZipInfo("Chromium.app/Contents/evil")
        bad_sym.create_system = 3
        bad_sym.external_attr = (0o120777 & 0xFFFF) << 16
        z.writestr(bad_sym, b"../../../../etc/passwd")
    bad_data = bad_buf.getvalue()
    bad_sha = hashlib.sha256(bad_data).hexdigest()

    srv2, port2 = _serve_zip(bad_data)
    try:
        with pytest.raises(ValueError, match="Symlink"):
            provision_server_engine_item(
                "https://cp.example",
                "tok",
                {"engine": "aliasmode_chromium", "version": "159", "folder": "mac-bad", "sha256": bad_sha, "download_url": f"http://127.0.0.1:{port2}/b.zip"},
                tmp_path / "engines",
            )
    finally:
        srv2.shutdown()
        srv2.server_close()


def test_build_client_macos_portable_zip_has_unix_exec_bits_and_no_usr_bin_python(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    scripts_dir = Path(__file__).resolve().parents[2] / "scripts"
    sys.path.insert(0, str(scripts_dir))
    import build_client_macos as bcm

    assert "/usr/bin/python3" not in bcm.INSTALL_COMMAND
    assert "2489be68bae32f95" in bcm.INSTALL_COMMAND
    assert "dcac14758f65167c" in bcm.INSTALL_COMMAND

    monkeypatch.setattr(bcm, "BUILD", tmp_path / "build")
    out_zip = bcm.build_portable_installer("https://profilehub.example.com")
    with zipfile.ZipFile(out_zip, "r") as z:
        assert z.testzip() is None
        for name in ("ProfileHub-macOS/Install-ProfileHub-macOS.command", "ProfileHub-macOS/Uninstall-ProfileHub-macOS.command"):
            info = z.getinfo(name)
            assert info.create_system == 3
            assert (info.external_attr >> 16) == 0o100755
        assert "ProfileHub-macOS/HUONG_DAN_TEST_MACOS.md" in z.namelist()


@pytest.mark.db
def test_client_engines_endpoints_require_login_and_list_archives(app, admin, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    eng_root = tmp_path / "engines"
    folder = eng_root / "aliasmode-chromium-159"
    folder.mkdir(parents=True)
    archive = folder / "aliasmode-chromium-159.0.8154.34-windows-x64.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("aliasmode-chromium-159.0.8154.34-windows-x64/chrome.exe", b"MZ")
    monkeypatch.setenv("PROFILEHUB_ENGINES_DIR", str(eng_root))

    anon = TestClient(app, base_url="https://testserver")
    assert anon.get("/api/v1/client/engines?os=windows&arch=amd64").status_code == 401
    assert anon.get("/api/v1/client/engines/aliasmode_chromium?os=windows&arch=amd64").status_code == 401

    r = admin.get("/api/v1/client/engines?os=windows&arch=amd64")
    assert r.status_code == 200, r.text
    items = {i["engine"]: i for i in r.json()["items"]}
    item = items["aliasmode_chromium"]
    assert item["folder"] == "aliasmode-chromium-159"
    assert item["sha256"] == hashlib.sha256(archive.read_bytes()).hexdigest()

    dl = admin.get(item["download_url"])
    assert dl.status_code == 200
    assert hashlib.sha256(dl.content).hexdigest() == item["sha256"]
    assert admin.get("/api/v1/client/engines/nope?os=windows&arch=amd64").status_code == 404


def test_provision_server_engine_item_verifies_and_unpacks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from profilehub.desktop_client import provision_server_engine_item

    archive = tmp_path / "src.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("aliasmode-chromium-159.0.8154.34-windows-x64/chrome.exe", b"MZ-test")
    data = archive.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    state = {"sha": sha}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            if self.headers.get("Authorization") != "Bearer tok":
                self.send_response(401)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_args) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{port}"
        item = {"engine": "aliasmode_chromium", "version": "159", "folder": "aliasmode-chromium-159",
                "sha256": state["sha"], "download_url": "/x"}
        root = tmp_path / "engines"
        provision_server_engine_item(base, "tok", item, root)
        assert (root / "aliasmode-chromium-159" / "extracted" / "aliasmode-chromium-159.0.8154.34-windows-x64" / "chrome.exe").is_file()
        monkeypatch.setenv("PROFILEHUB_ENGINES_DIR", str(root))
        monkeypatch.setattr("profilehub.desktop_client.detect_repo_root", lambda: None)
        found = auto_detect_executables(None)
        assert found["aliasmode_chromium"].endswith("chrome.exe")  # the layout auto-detection globs for

        # Already installed with the same digest: no second download needed (server now refuses).
        provision_server_engine_item("http://127.0.0.1:9", "tok", item, root)

        # A wrong digest is rejected and leaves nothing half-installed.
        bad = dict(item, folder="aliasmode-bad", sha256="0" * 64)
        with pytest.raises(ValueError, match="SHA-256"):
            provision_server_engine_item(base, "tok", bad, root)
        assert not (root / "aliasmode-bad" / "extracted").exists()
        assert not list(root.glob(".dl-*"))
    finally:
        server.shutdown()
        server.server_close()


def test_internal_layout_discovery_icon_defaults_and_web(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from profilehub.desktop_client import find_app_icon, find_bundled_defaults, find_web_dist

    root = tmp_path / "ProfileHub"
    internal = root / "_internal"
    (internal / "app" / "web").mkdir(parents=True)
    (internal / "app" / "web" / "index.html").write_text("<html></html>", encoding="utf-8")
    (internal / "AppIcon.ico").write_bytes(b"ico")
    (internal / "client.defaults.json").write_text('{"server_url": "https://example.test"}', encoding="utf-8")

    monkeypatch.delenv("PROFILEHUB_WEB_DIR", raising=False)
    monkeypatch.setattr("profilehub.desktop_client._install_search_dirs", lambda: [root])
    monkeypatch.setattr("profilehub.desktop_client.detect_repo_root", lambda: None)

    assert find_app_icon() == internal / "AppIcon.ico"
    assert find_bundled_defaults() == internal / "client.defaults.json"
    assert find_web_dist(None) is not None


def test_parse_proxy_text_accepts_socks5_and_sock5_variants() -> None:
    from profilehub.services.proxies import parse_proxy_text

    p1 = parse_proxy_text("socks5://203.0.113.10:1080:user1:pass1")
    assert p1 == {"protocol": "socks5", "host": "203.0.113.10", "port": 1080, "username": "user1", "password": "pass1"}
    p2 = parse_proxy_text("sock5://user2:pass2@203.0.113.11:1081")
    assert p2 == {"protocol": "socks5", "host": "203.0.113.11", "port": 1081, "username": "user2", "password": "pass2"}


def test_worker_daemon_auto_stops_when_browser_exits(tmp_path: Path) -> None:
    import time
    from types import SimpleNamespace
    from profilehub.agent.clock import ClockMap
    from profilehub.agent.config import WorkerConfig
    from profilehub.agent.journal import Journal
    from profilehub.agent.worker import Running, WorkerDaemon

    cfg = WorkerConfig(
        worker_id="w-exit",
        worker_class="desktop-windows-amd64",
        arch="amd64",
        coordinator_url="http://127.0.0.1:18081",
        token_file=tmp_path / "tok",
        state_dir=tmp_path / "state",
        backend="native",
        checkpoint_every_s=300,
    )
    rid = uuid.uuid4()
    pid = uuid.uuid4()

    class FakeBackend:
        def has_exited(self, _h) -> bool:
            return True

    daemon = WorkerDaemon(
        cfg,
        SimpleNamespace(),
        FakeBackend(),
        clock=ClockMap(lambda: (time.time(), "b1"), samples=1),
        journal=Journal(tmp_path / "j"),
    )
    daemon.agent.runtimes[rid] = SimpleNamespace(fenced_reason=None)
    daemon.running[rid] = Running(
        grant=SimpleNamespace(runtime_id=rid, profile_id=pid, fencing_token=1, worker_boot_id="b1"),
        material={},
        base_full_rev=0,
        last_checkpoint=10**9,
        started_at=0.0,
    )
    stopped: list[uuid.UUID] = []
    daemon.on_stop = lambda r: stopped.append(r) or {"state": "ready"}  # type: ignore[method-assign]

    stop_ev = threading.Event()
    th = threading.Thread(target=daemon._checkpoints, args=(stop_ev,), daemon=True)
    th.start()
    try:
        deadline = time.monotonic() + 5.0
        while not stopped and time.monotonic() < deadline:
            time.sleep(0.1)
    finally:
        stop_ev.set()
        th.join(timeout=3.0)
    assert stopped == [rid]



def test_auto_detect_ignores_unverified_stale_shardx_engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stale_dir = tmp_path / "ProfileHub" / "engine" / "158.0.8127.36"
    stale_exe = stale_dir / "ShardX-Windows" / "chrome.exe"
    stale_exe.parent.mkdir(parents=True, exist_ok=True)
    stale_exe.write_bytes(b"stale")
    (stale_dir / "engine.json").write_text(
        json.dumps({"engine": "shardx_chromium", "version": "158.0.8127.36", "archive_sha256": "0" * 64, "arch": "amd64"}),
        encoding="utf-8",
    )

    empty_engines = tmp_path / "empty_engines"
    empty_engines.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("PROFILEHUB_ENGINE_DIR", str(tmp_path / "ProfileHub" / "engine"))
    monkeypatch.setenv("PROFILEHUB_ENGINES_DIR", str(empty_engines))
    monkeypatch.setattr("profilehub.desktop_client._install_search_dirs", lambda: [])

    found = auto_detect_executables(tmp_path / "empty-repo")
    assert "shardx_chromium" not in found


def test_provision_extra_engines_installs_shardx_when_missing_from_digests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace
    from profilehub.agent.config import WorkerConfig

    old_exe = tmp_path / "old.exe"
    old_exe.write_bytes(b"old")
    new_exe = tmp_path / "new" / "chrome.exe"
    new_exe.parent.mkdir(parents=True, exist_ok=True)
    new_exe.write_bytes(b"new")

    mgr = EmbeddedAgentManager(
        server_url="http://127.0.0.1:8080",
        worker_url_override=None,
        state_dir=tmp_path / "state",
        executables={"shardx_chromium": str(old_exe)},
        auto_provision=True,
    )
    cfg = WorkerConfig(
        worker_id="w-test",
        worker_class="desktop-windows-amd64",
        arch="amd64",
        coordinator_url="http://127.0.0.1:8080",
        token_file=tmp_path / "tok",
        state_dir=tmp_path / "state",
        backend="native",
        executables={"shardx_chromium": str(old_exe)},
    )

    state = {"installed": False}
    reported: list[dict[str, str]] = []

    class FakeBackend:
        def image_digests(self) -> dict[str, str]:
            d = {"aliasmode_chromium": "native:159:sha256:abc"}
            if state["installed"]:
                d["shardx_chromium"] = "native:158:sha256:def"
            return d

        def cpu_count(self) -> int:
            return 4

    class FakeCoord:
        def report_images(self, worker_id: str, digests: dict[str, str], slots: int, cpus: int) -> None:
            reported.append(dict(digests))

    def fake_ensure_engine(**_kw) -> Path:
        state["installed"] = True
        return new_exe

    monkeypatch.setattr("profilehub.engines.provision.installed_verified", lambda: None)
    monkeypatch.setattr("profilehub.engines.provision.bundled_executable", lambda: None)
    monkeypatch.setattr("profilehub.engines.provision.ensure_engine", fake_ensure_engine)
    monkeypatch.setattr("profilehub.desktop_client.fetch_server_engine_items", lambda *_a, **_kw: [])
    monkeypatch.setattr("profilehub.desktop_client.auto_detect_executables", lambda *_a, **_kw: {})

    mgr._provision_extra_engines([], "tok", cfg, FakeCoord(), FakeBackend(), threading.Event())
    assert state["installed"] is True
    assert mgr.executables["shardx_chromium"] == str(new_exe)
    assert reported and "shardx_chromium" in reported[-1]



def test_aliasmode_cdn_item_and_auth_header_not_sent_to_external_cdn(tmp_path: Path) -> None:
    from profilehub.desktop_client import aliasmode_cdn_item, provision_server_engine_item

    item = aliasmode_cdn_item("windows", "amd64")
    assert item is not None
    assert item["engine"] == "aliasmode_chromium"
    assert item["sha256"] == "eb6eb8dc1f11d728f7e4546fefd3433e23e367878c203ab4f2099a41d113b9c3"
    assert str(item["download_url"]).startswith("https://github.com/aliasmode/aliasmode-chromium/releases/")

    archive = tmp_path / "aliasmode.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("aliasmode-chromium-159.0.8154.34-windows-x64/chrome.exe", b"MZ-aliasmode")
    data = archive.read_bytes()
    sha = hashlib.sha256(data).hexdigest()

    seen_auth: list[str | None] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            seen_auth.append(self.headers.get("Authorization"))
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_args) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        ext_item = {
            "engine": "aliasmode_chromium",
            "version": "159.0.8154.34",
            "folder": "aliasmode-chromium-159",
            "sha256": sha,
            "download_url": f"http://127.0.0.1:{port}/aliasmode.zip",
        }
        provision_server_engine_item("https://control-plane.example", "secret-token", ext_item, tmp_path / "engines")
        assert seen_auth == [None]
    finally:
        server.shutdown()
        server.server_close()


def test_provision_extra_engines_prioritizes_aliasmode_before_shardx(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from profilehub.agent.config import WorkerConfig

    mgr = EmbeddedAgentManager(
        server_url="http://127.0.0.1:8080",
        worker_url_override=None,
        state_dir=tmp_path / "state",
        executables={},
        auto_provision=True,
    )
    cfg = WorkerConfig(
        worker_id="w-prio",
        worker_class="desktop-windows-amd64",
        arch="amd64",
        coordinator_url="http://127.0.0.1:8080",
        token_file=tmp_path / "tok",
        state_dir=tmp_path / "state",
        backend="native",
        executables={},
    )

    order: list[str] = []
    state = {"aliasmode": False, "firefox": False, "shardx": False}

    class FakeBackend:
        def image_digests(self) -> dict[str, str]:
            d: dict[str, str] = {}
            if state["aliasmode"]:
                d["aliasmode_chromium"] = "native:159:sha256:aaa"
            if state["firefox"]:
                d["aliasmode_firefox"] = "native:159:sha256:fff"
            if state["shardx"]:
                d["shardx_chromium"] = "native:158:sha256:bbb"
            return d

        def cpu_count(self) -> int:
            return 4

    class FakeCoord:
        def report_images(self, worker_id: str, digests: dict[str, str], slots: int, cpus: int) -> None:
            return

    def fake_provision_item(_srv, _tok, item, _root, _stop=None, **_kw) -> None:
        eng = str(item["engine"])
        order.append(eng)
        if eng == "aliasmode_chromium":
            state["aliasmode"] = True
        elif eng == "aliasmode_firefox":
            state["firefox"] = True

    def fake_ensure_engine(**_kw) -> Path:
        order.append("shardx_chromium")
        state["shardx"] = True
        p = tmp_path / "shardx" / "chrome.exe"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"s")
        return p

    monkeypatch.setattr("profilehub.desktop_client.provision_server_engine_item", fake_provision_item)
    monkeypatch.setattr("profilehub.desktop_client.fetch_server_engine_items", lambda *_a, **_kw: [])
    monkeypatch.setattr("profilehub.desktop_client.auto_detect_executables", lambda *_a, **_kw: {})
    monkeypatch.setattr("profilehub.engines.provision.installed_verified", lambda: None)
    monkeypatch.setattr("profilehub.engines.provision.bundled_executable", lambda: None)
    monkeypatch.setattr("profilehub.engines.provision.ensure_engine", fake_ensure_engine)
    mgr._provision_extra_engines([], "tok", cfg, FakeCoord(), FakeBackend(), threading.Event())
    assert order == ["aliasmode_chromium", "aliasmode_firefox", "shardx_chromium"]



def test_macos_cdn_items_and_intel_compat() -> None:
    from profilehub.desktop_client import aliasmode_cdn_item, aliasmode_firefox_cdn_item
    from profilehub.engines.aliasmode_chromium import AliasmodeChromiumProvider
    from profilehub.engines.aliasmode_firefox import AliasmodeFirefoxProvider
    from profilehub.engines.contract import IdentityRequest, WorkerClass

    for os_name, arch in (("macos", "arm64"), ("macos", "amd64")):
        c_item = aliasmode_cdn_item(os_name, arch)
        f_item = aliasmode_firefox_cdn_item(os_name, arch)
        assert c_item is not None and len(str(c_item["sha256"])) == 64
        assert f_item is not None and len(str(f_item["sha256"])) == 64

    for provider in (AliasmodeChromiumProvider(), AliasmodeFirefoxProvider()):
        ident = provider.generate_identity(
            IdentityRequest(target_os="macos", locale="en-US", timezone="America/New_York", seed=4242)
        )
        assert provider.check_compat(ident, WorkerClass("m-arm", "arm64", "macos")).level == "ok"
        assert provider.check_compat(ident, WorkerClass("m-x64", "amd64", "macos")).level == "ok"


def test_provision_engine_item_preserves_zip_symlinks_and_rejects_escape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from profilehub.desktop_client import provision_server_engine_item

    def _serve_zip(zbytes: bytes) -> tuple[ThreadingHTTPServer, int]:
        class H(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                self.send_response(200)
                self.send_header("Content-Length", str(len(zbytes)))
                self.end_headers()
                self.wfile.write(zbytes)

            def log_message(self, *_args) -> None:
                return

        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv, srv.server_address[1]

    # 1. Valid relative symlink inside archive
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Chromium.app/Contents/Resources/real.txt", b"ok")
        sym = zipfile.ZipInfo("Chromium.app/Contents/Resources/link.txt")
        sym.create_system = 3
        sym.external_attr = (0o120777 & 0xFFFF) << 16
        z.writestr(sym, b"real.txt")
    data = buf.getvalue()
    sha = hashlib.sha256(data).hexdigest()

    links: list[tuple[str, Path]] = []
    monkeypatch.setattr("profilehub.desktop_client.os.symlink", lambda src, dst: links.append((str(src), Path(dst))))
    srv, port = _serve_zip(data)
    try:
        provision_server_engine_item(
            "https://cp.example",
            "tok",
            {"engine": "aliasmode_chromium", "version": "159", "folder": "mac-sym", "sha256": sha, "download_url": f"http://127.0.0.1:{port}/a.zip"},
            tmp_path / "engines",
        )
        assert len(links) == 1 and links[0][0] == "real.txt" and links[0][1].name == "link.txt"
    finally:
        srv.shutdown()
        srv.server_close()

    # 2. Escaping symlink must be rejected
    bad_buf = io.BytesIO()
    with zipfile.ZipFile(bad_buf, "w") as z:
        bad_sym = zipfile.ZipInfo("Chromium.app/Contents/evil")
        bad_sym.create_system = 3
        bad_sym.external_attr = (0o120777 & 0xFFFF) << 16
        z.writestr(bad_sym, b"../../../../etc/passwd")
    bad_data = bad_buf.getvalue()
    bad_sha = hashlib.sha256(bad_data).hexdigest()

    srv2, port2 = _serve_zip(bad_data)
    try:
        with pytest.raises(ValueError, match="Symlink"):
            provision_server_engine_item(
                "https://cp.example",
                "tok",
                {"engine": "aliasmode_chromium", "version": "159", "folder": "mac-bad", "sha256": bad_sha, "download_url": f"http://127.0.0.1:{port2}/b.zip"},
                tmp_path / "engines",
            )
    finally:
        srv2.shutdown()
        srv2.server_close()


def test_build_client_macos_portable_zip_has_unix_exec_bits_and_no_usr_bin_python(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    scripts_dir = Path(__file__).resolve().parents[2] / "scripts"
    sys.path.insert(0, str(scripts_dir))
    import build_client_macos as bcm

    assert "/usr/bin/python3" not in bcm.INSTALL_COMMAND
    assert "2489be68bae32f95" in bcm.INSTALL_COMMAND
    assert "dcac14758f65167c" in bcm.INSTALL_COMMAND

    monkeypatch.setattr(bcm, "BUILD", tmp_path / "build")
    out_zip = bcm.build_portable_installer("https://profilehub.example.com")
    with zipfile.ZipFile(out_zip, "r") as z:
        assert z.testzip() is None
        for name in ("ProfileHub-macOS/Install-ProfileHub-macOS.command", "ProfileHub-macOS/Uninstall-ProfileHub-macOS.command"):
            info = z.getinfo(name)
            assert info.create_system == 3
            assert (info.external_attr >> 16) == 0o100755
        assert "ProfileHub-macOS/HUONG_DAN_TEST_MACOS.md" in z.namelist()


def test_desktop_client_progress_snapshot_and_callback(tmp_path: Path) -> None:
    from profilehub.desktop_client import EmbeddedAgentManager, provision_server_engine_item

    mgr = EmbeddedAgentManager(
        server_url="http://127.0.0.1:8080",
        worker_url_override=None,
        state_dir=tmp_path / "state",
        executables={},
        auto_provision=False,
    )
    snap = mgr.snapshot()
    assert "progress_pct" in snap and snap["progress_pct"] is None
    assert "progress_label" in snap and snap["progress_label"] is None

    archive = tmp_path / "src.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("aliasmode-chromium-159.0.8154.34-windows-x64/chrome.exe", b"MZ-progress")
    data = archive.read_bytes()
    sha = hashlib.sha256(data).hexdigest()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_args) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    events: list[tuple[int, int, str]] = []
    try:
        item = {
            "engine": "aliasmode_chromium",
            "version": "159",
            "folder": "aliasmode-chromium-159",
            "sha256": sha,
            "download_url": "/eng.zip",
        }
        provision_server_engine_item(
            f"http://127.0.0.1:{port}",
            "tok",
            item,
            tmp_path / "engines",
            progress_cb=lambda done, total, phase: events.append((done, total, phase)),
        )
        phases = [e[2] for e in events]
        assert "download" in phases and "unpack" in phases
        assert events[0][0] == len(data) and events[0][1] == len(data)
    finally:
        server.shutdown()
        server.server_close()


def test_internal_layout_discovery_icon_defaults_and_web(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from profilehub.desktop_client import find_app_icon, find_bundled_defaults, find_web_dist

    root = tmp_path / "ProfileHub"
    internal = root / "_internal"
    (internal / "app" / "web").mkdir(parents=True)
    (internal / "app" / "web" / "index.html").write_text("<html></html>", encoding="utf-8")
    (internal / "AppIcon.ico").write_bytes(b"ico")
    (internal / "client.defaults.json").write_text('{"server_url": "https://example.test"}', encoding="utf-8")

    monkeypatch.delenv("PROFILEHUB_WEB_DIR", raising=False)
    monkeypatch.setattr("profilehub.desktop_client._install_search_dirs", lambda: [root])
    monkeypatch.setattr("profilehub.desktop_client.detect_repo_root", lambda: None)

    assert find_app_icon() == internal / "AppIcon.ico"
    assert find_bundled_defaults() == internal / "client.defaults.json"
    assert find_web_dist(None) is not None


def test_parse_proxy_text_accepts_socks5_and_sock5_variants() -> None:
    from profilehub.services.proxies import parse_proxy_text

    p1 = parse_proxy_text("socks5://203.0.113.10:1080:user1:pass1")
    assert p1 == {"protocol": "socks5", "host": "203.0.113.10", "port": 1080, "username": "user1", "password": "pass1"}
    p2 = parse_proxy_text("sock5://user2:pass2@203.0.113.11:1081")
    assert p2 == {"protocol": "socks5", "host": "203.0.113.11", "port": 1081, "username": "user2", "password": "pass2"}


def test_worker_daemon_auto_stops_when_browser_exits(tmp_path: Path) -> None:
    import time
    from types import SimpleNamespace
    from profilehub.agent.clock import ClockMap
    from profilehub.agent.config import WorkerConfig
    from profilehub.agent.journal import Journal
    from profilehub.agent.worker import Running, WorkerDaemon

    cfg = WorkerConfig(
        worker_id="w-exit",
        worker_class="desktop-windows-amd64",
        arch="amd64",
        coordinator_url="http://127.0.0.1:18081",
        token_file=tmp_path / "tok",
        state_dir=tmp_path / "state",
        backend="native",
        checkpoint_every_s=300,
    )
    rid = uuid.uuid4()
    pid = uuid.uuid4()

    class FakeBackend:
        def has_exited(self, _h) -> bool:
            return True

    daemon = WorkerDaemon(
        cfg,
        SimpleNamespace(),
        FakeBackend(),
        clock=ClockMap(lambda: (time.time(), "b1"), samples=1),
        journal=Journal(tmp_path / "j"),
    )
    daemon.agent.runtimes[rid] = SimpleNamespace(fenced_reason=None)
    daemon.running[rid] = Running(
        grant=SimpleNamespace(runtime_id=rid, profile_id=pid, fencing_token=1, worker_boot_id="b1"),
        material={},
        base_full_rev=0,
        last_checkpoint=10**9,
        started_at=0.0,
    )
    stopped: list[uuid.UUID] = []
    daemon.on_stop = lambda r: stopped.append(r) or {"state": "ready"}  # type: ignore[method-assign]

    stop_ev = threading.Event()
    th = threading.Thread(target=daemon._checkpoints, args=(stop_ev,), daemon=True)
    th.start()
    try:
        deadline = time.monotonic() + 5.0
        while not stopped and time.monotonic() < deadline:
            time.sleep(0.1)
    finally:
        stop_ev.set()
        th.join(timeout=3.0)
    assert stopped == [rid]



def test_auto_detect_ignores_unverified_stale_shardx_engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stale_dir = tmp_path / "ProfileHub" / "engine" / "158.0.8127.36"
    stale_exe = stale_dir / "ShardX-Windows" / "chrome.exe"
    stale_exe.parent.mkdir(parents=True, exist_ok=True)
    stale_exe.write_bytes(b"stale")
    (stale_dir / "engine.json").write_text(
        json.dumps({"engine": "shardx_chromium", "version": "158.0.8127.36", "archive_sha256": "0" * 64, "arch": "amd64"}),
        encoding="utf-8",
    )

    empty_engines = tmp_path / "empty_engines"
    empty_engines.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("PROFILEHUB_ENGINE_DIR", str(tmp_path / "ProfileHub" / "engine"))
    monkeypatch.setenv("PROFILEHUB_ENGINES_DIR", str(empty_engines))
    monkeypatch.setattr("profilehub.desktop_client._install_search_dirs", lambda: [])

    found = auto_detect_executables(tmp_path / "empty-repo")
    assert "shardx_chromium" not in found


def test_provision_extra_engines_installs_shardx_when_missing_from_digests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace
    from profilehub.agent.config import WorkerConfig

    old_exe = tmp_path / "old.exe"
    old_exe.write_bytes(b"old")
    new_exe = tmp_path / "new" / "chrome.exe"
    new_exe.parent.mkdir(parents=True, exist_ok=True)
    new_exe.write_bytes(b"new")

    mgr = EmbeddedAgentManager(
        server_url="http://127.0.0.1:8080",
        worker_url_override=None,
        state_dir=tmp_path / "state",
        executables={"shardx_chromium": str(old_exe)},
        auto_provision=True,
    )
    cfg = WorkerConfig(
        worker_id="w-test",
        worker_class="desktop-windows-amd64",
        arch="amd64",
        coordinator_url="http://127.0.0.1:8080",
        token_file=tmp_path / "tok",
        state_dir=tmp_path / "state",
        backend="native",
        executables={"shardx_chromium": str(old_exe)},
    )

    state = {"installed": False}
    reported: list[dict[str, str]] = []

    class FakeBackend:
        def image_digests(self) -> dict[str, str]:
            d = {"aliasmode_chromium": "native:159:sha256:abc"}
            if state["installed"]:
                d["shardx_chromium"] = "native:158:sha256:def"
            return d

        def cpu_count(self) -> int:
            return 4

    class FakeCoord:
        def report_images(self, worker_id: str, digests: dict[str, str], slots: int, cpus: int) -> None:
            reported.append(dict(digests))

    def fake_ensure_engine(**_kw) -> Path:
        state["installed"] = True
        return new_exe

    monkeypatch.setattr("profilehub.engines.provision.installed_verified", lambda: None)
    monkeypatch.setattr("profilehub.engines.provision.bundled_executable", lambda: None)
    monkeypatch.setattr("profilehub.engines.provision.ensure_engine", fake_ensure_engine)
    monkeypatch.setattr("profilehub.desktop_client.fetch_server_engine_items", lambda *_a, **_kw: [])
    monkeypatch.setattr("profilehub.desktop_client.auto_detect_executables", lambda *_a, **_kw: {})

    mgr._provision_extra_engines([], "tok", cfg, FakeCoord(), FakeBackend(), threading.Event())
    assert state["installed"] is True
    assert mgr.executables["shardx_chromium"] == str(new_exe)
    assert reported and "shardx_chromium" in reported[-1]



def test_aliasmode_cdn_item_and_auth_header_not_sent_to_external_cdn(tmp_path: Path) -> None:
    from profilehub.desktop_client import aliasmode_cdn_item, provision_server_engine_item

    item = aliasmode_cdn_item("windows", "amd64")
    assert item is not None
    assert item["engine"] == "aliasmode_chromium"
    assert item["sha256"] == "eb6eb8dc1f11d728f7e4546fefd3433e23e367878c203ab4f2099a41d113b9c3"
    assert str(item["download_url"]).startswith("https://github.com/aliasmode/aliasmode-chromium/releases/")

    archive = tmp_path / "aliasmode.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("aliasmode-chromium-159.0.8154.34-windows-x64/chrome.exe", b"MZ-aliasmode")
    data = archive.read_bytes()
    sha = hashlib.sha256(data).hexdigest()

    seen_auth: list[str | None] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            seen_auth.append(self.headers.get("Authorization"))
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_args) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        ext_item = {
            "engine": "aliasmode_chromium",
            "version": "159.0.8154.34",
            "folder": "aliasmode-chromium-159",
            "sha256": sha,
            "download_url": f"http://127.0.0.1:{port}/aliasmode.zip",
        }
        provision_server_engine_item("https://control-plane.example", "secret-token", ext_item, tmp_path / "engines")
        assert seen_auth == [None]
    finally:
        server.shutdown()
        server.server_close()


def test_provision_extra_engines_prioritizes_aliasmode_before_shardx(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from profilehub.agent.config import WorkerConfig

    mgr = EmbeddedAgentManager(
        server_url="http://127.0.0.1:8080",
        worker_url_override=None,
        state_dir=tmp_path / "state",
        executables={},
        auto_provision=True,
    )
    cfg = WorkerConfig(
        worker_id="w-prio",
        worker_class="desktop-windows-amd64",
        arch="amd64",
        coordinator_url="http://127.0.0.1:8080",
        token_file=tmp_path / "tok",
        state_dir=tmp_path / "state",
        backend="native",
        executables={},
    )

    order: list[str] = []
    state = {"aliasmode": False, "firefox": False, "shardx": False}

    class FakeBackend:
        def image_digests(self) -> dict[str, str]:
            d: dict[str, str] = {}
            if state["aliasmode"]:
                d["aliasmode_chromium"] = "native:159:sha256:aaa"
            if state["firefox"]:
                d["aliasmode_firefox"] = "native:159:sha256:fff"
            if state["shardx"]:
                d["shardx_chromium"] = "native:158:sha256:bbb"
            return d

        def cpu_count(self) -> int:
            return 4

    class FakeCoord:
        def report_images(self, worker_id: str, digests: dict[str, str], slots: int, cpus: int) -> None:
            return

    def fake_provision_item(_srv, _tok, item, _root, _stop=None, **_kw) -> None:
        eng = str(item["engine"])
        order.append(eng)
        if eng == "aliasmode_chromium":
            state["aliasmode"] = True
        elif eng == "aliasmode_firefox":
            state["firefox"] = True

    def fake_ensure_engine(**_kw) -> Path:
        order.append("shardx_chromium")
        state["shardx"] = True
        p = tmp_path / "shardx" / "chrome.exe"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"s")
        return p

    monkeypatch.setattr("profilehub.desktop_client.provision_server_engine_item", fake_provision_item)
    monkeypatch.setattr("profilehub.desktop_client.fetch_server_engine_items", lambda *_a, **_kw: [])
    monkeypatch.setattr("profilehub.desktop_client.auto_detect_executables", lambda *_a, **_kw: {})
    monkeypatch.setattr("profilehub.engines.provision.installed_verified", lambda: None)
    monkeypatch.setattr("profilehub.engines.provision.bundled_executable", lambda: None)
    monkeypatch.setattr("profilehub.engines.provision.ensure_engine", fake_ensure_engine)
    mgr._provision_extra_engines([], "tok", cfg, FakeCoord(), FakeBackend(), threading.Event())
    assert order == ["aliasmode_chromium", "aliasmode_firefox", "shardx_chromium"]



def test_macos_cdn_items_and_intel_compat() -> None:
    from profilehub.desktop_client import aliasmode_cdn_item, aliasmode_firefox_cdn_item
    from profilehub.engines.aliasmode_chromium import AliasmodeChromiumProvider
    from profilehub.engines.aliasmode_firefox import AliasmodeFirefoxProvider
    from profilehub.engines.contract import IdentityRequest, WorkerClass

    for os_name, arch in (("macos", "arm64"), ("macos", "amd64")):
        c_item = aliasmode_cdn_item(os_name, arch)
        f_item = aliasmode_firefox_cdn_item(os_name, arch)
        assert c_item is not None and len(str(c_item["sha256"])) == 64
        assert f_item is not None and len(str(f_item["sha256"])) == 64

    for provider in (AliasmodeChromiumProvider(), AliasmodeFirefoxProvider()):
        ident = provider.generate_identity(
            IdentityRequest(target_os="macos", locale="en-US", timezone="America/New_York", seed=4242)
        )
        assert provider.check_compat(ident, WorkerClass("m-arm", "arm64", "macos")).level == "ok"
        assert provider.check_compat(ident, WorkerClass("m-x64", "amd64", "macos")).level == "ok"


def test_provision_engine_item_preserves_zip_symlinks_and_rejects_escape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from profilehub.desktop_client import provision_server_engine_item

    def _serve_zip(zbytes: bytes) -> tuple[ThreadingHTTPServer, int]:
        class H(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                self.send_response(200)
                self.send_header("Content-Length", str(len(zbytes)))
                self.end_headers()
                self.wfile.write(zbytes)

            def log_message(self, *_args) -> None:
                return

        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv, srv.server_address[1]

    # 1. Valid relative symlink inside archive
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Chromium.app/Contents/Resources/real.txt", b"ok")
        sym = zipfile.ZipInfo("Chromium.app/Contents/Resources/link.txt")
        sym.create_system = 3
        sym.external_attr = (0o120777 & 0xFFFF) << 16
        z.writestr(sym, b"real.txt")
    data = buf.getvalue()
    sha = hashlib.sha256(data).hexdigest()

    links: list[tuple[str, Path]] = []
    monkeypatch.setattr("profilehub.desktop_client.os.symlink", lambda src, dst: links.append((str(src), Path(dst))))
    srv, port = _serve_zip(data)
    try:
        provision_server_engine_item(
            "https://cp.example",
            "tok",
            {"engine": "aliasmode_chromium", "version": "159", "folder": "mac-sym", "sha256": sha, "download_url": f"http://127.0.0.1:{port}/a.zip"},
            tmp_path / "engines",
        )
        assert len(links) == 1 and links[0][0] == "real.txt" and links[0][1].name == "link.txt"
    finally:
        srv.shutdown()
        srv.server_close()

    # 2. Escaping symlink must be rejected
    bad_buf = io.BytesIO()
    with zipfile.ZipFile(bad_buf, "w") as z:
        bad_sym = zipfile.ZipInfo("Chromium.app/Contents/evil")
        bad_sym.create_system = 3
        bad_sym.external_attr = (0o120777 & 0xFFFF) << 16
        z.writestr(bad_sym, b"../../../../etc/passwd")
    bad_data = bad_buf.getvalue()
    bad_sha = hashlib.sha256(bad_data).hexdigest()

    srv2, port2 = _serve_zip(bad_data)
    try:
        with pytest.raises(ValueError, match="Symlink"):
            provision_server_engine_item(
                "https://cp.example",
                "tok",
                {"engine": "aliasmode_chromium", "version": "159", "folder": "mac-bad", "sha256": bad_sha, "download_url": f"http://127.0.0.1:{port2}/b.zip"},
                tmp_path / "engines",
            )
    finally:
        srv2.shutdown()
        srv2.server_close()


def test_build_client_macos_portable_zip_has_unix_exec_bits_and_no_usr_bin_python(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    scripts_dir = Path(__file__).resolve().parents[2] / "scripts"
    sys.path.insert(0, str(scripts_dir))
    import build_client_macos as bcm

    assert "/usr/bin/python3" not in bcm.INSTALL_COMMAND
    assert "2489be68bae32f95" in bcm.INSTALL_COMMAND
    assert "dcac14758f65167c" in bcm.INSTALL_COMMAND

    monkeypatch.setattr(bcm, "BUILD", tmp_path / "build")
    out_zip = bcm.build_portable_installer("https://profilehub.example.com")
    with zipfile.ZipFile(out_zip, "r") as z:
        assert z.testzip() is None
        for name in ("ProfileHub-macOS/Install-ProfileHub-macOS.command", "ProfileHub-macOS/Uninstall-ProfileHub-macOS.command"):
            info = z.getinfo(name)
            assert info.create_system == 3
            assert (info.external_attr >> 16) == 0o100755
        assert "ProfileHub-macOS/HUONG_DAN_TEST_MACOS.md" in z.namelist()


@pytest.mark.db
def test_reap_expired_online_runtimes_enqueues_stop(database) -> None:
    ws = database["workspace_id"]
    with _tx(database) as c:
        op_id = _make_op(c, ws, "admin", "ReapAdmin")
        wid = f"w-reap-{uuid.uuid4().hex[:6]}"
        c.execute(
            """INSERT INTO worker (id, worker_class, arch, boot_id, capacity_slots, state, last_seen_at, host_os, owner_operator_id)
               VALUES (%s, 'desktop-windows-amd64', 'amd64', 'boot-1', 5, 'online', now(), 'windows', %s)""",
            (wid, op_id),
        )
        pid = c.execute(
            """INSERT INTO browser_profile (workspace_id, name, engine, engine_build_id, target_os, identity_request, created_by, runtime_mode, home_worker_id)
               VALUES (%s, %s, 'aliasmode_chromium', 'aliasmode_chromium@159.0.8154.34+a1', 'windows', '{}'::jsonb, %s, 'desktop', %s)
               RETURNING id""",
            (ws, f"reap-{uuid.uuid4().hex[:6]}", op_id, wid),
        ).fetchone()["id"]
        rt_id = uuid.uuid4()
        c.execute(
            """INSERT INTO runtime (id, profile_id, worker_id, worker_boot_id, fencing_token, state, base_session_rev, requested_by)
               VALUES (%s, %s, %s, 'boot-1', 1, 'unknown', 0, %s)""",
            (rt_id, pid, wid, op_id),
        )
        c.execute(
            """INSERT INTO profile_lease (profile_id, lease_kind, fencing_token, runtime_id, worker_id, worker_boot_id, state, expires_at)
               VALUES (%s, 'runtime', 1, %s, %s, 'boot-1', 'expired', now() - interval '1 minute')""",
            (pid, rt_id, wid),
        )
        reaped = placement.reap_expired_online_runtimes(c)
        assert rt_id in reaped
        cmd = c.execute(
            "SELECT kind, worker_id FROM worker_command WHERE runtime_id = %s AND kind = 'stop'",
            (rt_id,),
        ).fetchone()
        assert cmd is not None
        assert cmd["worker_id"] == wid
        # Idempotent: does not enqueue duplicate stop while unacked
        assert rt_id not in placement.reap_expired_online_runtimes(c)


def test_http_coordinator_and_presigned_store_fallback_without_httpx(monkeypatch: pytest.MonkeyPatch) -> None:
    from profilehub.coordinator.client import HttpCoordinator, _RequestsHttpClient
    from profilehub.coordinator.store import PresignedStore, _RequestsStoreClient

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            if self.path == "/worker/v1/register":
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"ok": true}')
            else:
                self.send_response(404)
                self.end_headers()

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/blob":
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"hello-blob")
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, *_args) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        monkeypatch.setitem(sys.modules, "httpx", None)
        coord = HttpCoordinator(f"http://127.0.0.1:{port}", "tok")
        assert isinstance(coord._http, _RequestsHttpClient)
        coord.register_worker("w-fallback", "desktop-windows-amd64", "amd64", "boot-1", "inst-1", host_os="windows")

        with PresignedStore(lambda _key: {"get": {"url": f"http://127.0.0.1:{port}/blob", "headers": {}}}) as st:
            assert isinstance(st._http, _RequestsStoreClient)
            assert st.get("k1") == b"hello-blob"
    finally:
        server.shutdown()
        server.server_close()


def test_internal_layout_discovery_icon_defaults_and_web(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from profilehub.desktop_client import find_app_icon, find_bundled_defaults, find_web_dist

    root = tmp_path / "ProfileHub"
    internal = root / "_internal"
    (internal / "app" / "web").mkdir(parents=True)
    (internal / "app" / "web" / "index.html").write_text("<html></html>", encoding="utf-8")
    (internal / "AppIcon.ico").write_bytes(b"ico")
    (internal / "client.defaults.json").write_text('{"server_url": "https://example.test"}', encoding="utf-8")

    monkeypatch.delenv("PROFILEHUB_WEB_DIR", raising=False)
    monkeypatch.setattr("profilehub.desktop_client._install_search_dirs", lambda: [root])
    monkeypatch.setattr("profilehub.desktop_client.detect_repo_root", lambda: None)

    assert find_app_icon() == internal / "AppIcon.ico"
    assert find_bundled_defaults() == internal / "client.defaults.json"
    assert find_web_dist(None) is not None


def test_parse_proxy_text_accepts_socks5_and_sock5_variants() -> None:
    from profilehub.services.proxies import parse_proxy_text

    p1 = parse_proxy_text("socks5://203.0.113.10:1080:user1:pass1")
    assert p1 == {"protocol": "socks5", "host": "203.0.113.10", "port": 1080, "username": "user1", "password": "pass1"}
    p2 = parse_proxy_text("sock5://user2:pass2@203.0.113.11:1081")
    assert p2 == {"protocol": "socks5", "host": "203.0.113.11", "port": 1081, "username": "user2", "password": "pass2"}


def test_worker_daemon_auto_stops_when_browser_exits(tmp_path: Path) -> None:
    import time
    from types import SimpleNamespace
    from profilehub.agent.clock import ClockMap
    from profilehub.agent.config import WorkerConfig
    from profilehub.agent.journal import Journal
    from profilehub.agent.worker import Running, WorkerDaemon

    cfg = WorkerConfig(
        worker_id="w-exit",
        worker_class="desktop-windows-amd64",
        arch="amd64",
        coordinator_url="http://127.0.0.1:18081",
        token_file=tmp_path / "tok",
        state_dir=tmp_path / "state",
        backend="native",
        checkpoint_every_s=300,
    )
    rid = uuid.uuid4()
    pid = uuid.uuid4()

    class FakeBackend:
        def has_exited(self, _h) -> bool:
            return True

    daemon = WorkerDaemon(
        cfg,
        SimpleNamespace(),
        FakeBackend(),
        clock=ClockMap(lambda: (time.time(), "b1"), samples=1),
        journal=Journal(tmp_path / "j"),
    )
    daemon.agent.runtimes[rid] = SimpleNamespace(fenced_reason=None)
    daemon.running[rid] = Running(
        grant=SimpleNamespace(runtime_id=rid, profile_id=pid, fencing_token=1, worker_boot_id="b1"),
        material={},
        base_full_rev=0,
        last_checkpoint=10**9,
        started_at=0.0,
    )
    stopped: list[uuid.UUID] = []
    daemon.on_stop = lambda r: stopped.append(r) or {"state": "ready"}  # type: ignore[method-assign]

    stop_ev = threading.Event()
    th = threading.Thread(target=daemon._checkpoints, args=(stop_ev,), daemon=True)
    th.start()
    try:
        deadline = time.monotonic() + 5.0
        while not stopped and time.monotonic() < deadline:
            time.sleep(0.1)
    finally:
        stop_ev.set()
        th.join(timeout=3.0)
    assert stopped == [rid]



def test_auto_detect_ignores_unverified_stale_shardx_engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stale_dir = tmp_path / "ProfileHub" / "engine" / "158.0.8127.36"
    stale_exe = stale_dir / "ShardX-Windows" / "chrome.exe"
    stale_exe.parent.mkdir(parents=True, exist_ok=True)
    stale_exe.write_bytes(b"stale")
    (stale_dir / "engine.json").write_text(
        json.dumps({"engine": "shardx_chromium", "version": "158.0.8127.36", "archive_sha256": "0" * 64, "arch": "amd64"}),
        encoding="utf-8",
    )

    empty_engines = tmp_path / "empty_engines"
    empty_engines.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("PROFILEHUB_ENGINE_DIR", str(tmp_path / "ProfileHub" / "engine"))
    monkeypatch.setenv("PROFILEHUB_ENGINES_DIR", str(empty_engines))
    monkeypatch.setattr("profilehub.desktop_client._install_search_dirs", lambda: [])

    found = auto_detect_executables(tmp_path / "empty-repo")
    assert "shardx_chromium" not in found


def test_provision_extra_engines_installs_shardx_when_missing_from_digests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace
    from profilehub.agent.config import WorkerConfig

    old_exe = tmp_path / "old.exe"
    old_exe.write_bytes(b"old")
    new_exe = tmp_path / "new" / "chrome.exe"
    new_exe.parent.mkdir(parents=True, exist_ok=True)
    new_exe.write_bytes(b"new")

    mgr = EmbeddedAgentManager(
        server_url="http://127.0.0.1:8080",
        worker_url_override=None,
        state_dir=tmp_path / "state",
        executables={"shardx_chromium": str(old_exe)},
        auto_provision=True,
    )
    cfg = WorkerConfig(
        worker_id="w-test",
        worker_class="desktop-windows-amd64",
        arch="amd64",
        coordinator_url="http://127.0.0.1:8080",
        token_file=tmp_path / "tok",
        state_dir=tmp_path / "state",
        backend="native",
        executables={"shardx_chromium": str(old_exe)},
    )

    state = {"installed": False}
    reported: list[dict[str, str]] = []

    class FakeBackend:
        def image_digests(self) -> dict[str, str]:
            d = {"aliasmode_chromium": "native:159:sha256:abc"}
            if state["installed"]:
                d["shardx_chromium"] = "native:158:sha256:def"
            return d

        def cpu_count(self) -> int:
            return 4

    class FakeCoord:
        def report_images(self, worker_id: str, digests: dict[str, str], slots: int, cpus: int) -> None:
            reported.append(dict(digests))

    def fake_ensure_engine(**_kw) -> Path:
        state["installed"] = True
        return new_exe

    monkeypatch.setattr("profilehub.engines.provision.installed_verified", lambda: None)
    monkeypatch.setattr("profilehub.engines.provision.bundled_executable", lambda: None)
    monkeypatch.setattr("profilehub.engines.provision.ensure_engine", fake_ensure_engine)
    monkeypatch.setattr("profilehub.desktop_client.fetch_server_engine_items", lambda *_a, **_kw: [])
    monkeypatch.setattr("profilehub.desktop_client.auto_detect_executables", lambda *_a, **_kw: {})

    mgr._provision_extra_engines([], "tok", cfg, FakeCoord(), FakeBackend(), threading.Event())
    assert state["installed"] is True
    assert mgr.executables["shardx_chromium"] == str(new_exe)
    assert reported and "shardx_chromium" in reported[-1]



def test_aliasmode_cdn_item_and_auth_header_not_sent_to_external_cdn(tmp_path: Path) -> None:
    from profilehub.desktop_client import aliasmode_cdn_item, provision_server_engine_item

    item = aliasmode_cdn_item("windows", "amd64")
    assert item is not None
    assert item["engine"] == "aliasmode_chromium"
    assert item["sha256"] == "eb6eb8dc1f11d728f7e4546fefd3433e23e367878c203ab4f2099a41d113b9c3"
    assert str(item["download_url"]).startswith("https://github.com/aliasmode/aliasmode-chromium/releases/")

    archive = tmp_path / "aliasmode.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("aliasmode-chromium-159.0.8154.34-windows-x64/chrome.exe", b"MZ-aliasmode")
    data = archive.read_bytes()
    sha = hashlib.sha256(data).hexdigest()

    seen_auth: list[str | None] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            seen_auth.append(self.headers.get("Authorization"))
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_args) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        ext_item = {
            "engine": "aliasmode_chromium",
            "version": "159.0.8154.34",
            "folder": "aliasmode-chromium-159",
            "sha256": sha,
            "download_url": f"http://127.0.0.1:{port}/aliasmode.zip",
        }
        provision_server_engine_item("https://control-plane.example", "secret-token", ext_item, tmp_path / "engines")
        assert seen_auth == [None]
    finally:
        server.shutdown()
        server.server_close()


def test_provision_extra_engines_prioritizes_aliasmode_before_shardx(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from profilehub.agent.config import WorkerConfig

    mgr = EmbeddedAgentManager(
        server_url="http://127.0.0.1:8080",
        worker_url_override=None,
        state_dir=tmp_path / "state",
        executables={},
        auto_provision=True,
    )
    cfg = WorkerConfig(
        worker_id="w-prio",
        worker_class="desktop-windows-amd64",
        arch="amd64",
        coordinator_url="http://127.0.0.1:8080",
        token_file=tmp_path / "tok",
        state_dir=tmp_path / "state",
        backend="native",
        executables={},
    )

    order: list[str] = []
    state = {"aliasmode": False, "firefox": False, "shardx": False}

    class FakeBackend:
        def image_digests(self) -> dict[str, str]:
            d: dict[str, str] = {}
            if state["aliasmode"]:
                d["aliasmode_chromium"] = "native:159:sha256:aaa"
            if state["firefox"]:
                d["aliasmode_firefox"] = "native:159:sha256:fff"
            if state["shardx"]:
                d["shardx_chromium"] = "native:158:sha256:bbb"
            return d

        def cpu_count(self) -> int:
            return 4

    class FakeCoord:
        def report_images(self, worker_id: str, digests: dict[str, str], slots: int, cpus: int) -> None:
            return

    def fake_provision_item(_srv, _tok, item, _root, _stop=None, **_kw) -> None:
        eng = str(item["engine"])
        order.append(eng)
        if eng == "aliasmode_chromium":
            state["aliasmode"] = True
        elif eng == "aliasmode_firefox":
            state["firefox"] = True

    def fake_ensure_engine(**_kw) -> Path:
        order.append("shardx_chromium")
        state["shardx"] = True
        p = tmp_path / "shardx" / "chrome.exe"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"s")
        return p

    monkeypatch.setattr("profilehub.desktop_client.provision_server_engine_item", fake_provision_item)
    monkeypatch.setattr("profilehub.desktop_client.fetch_server_engine_items", lambda *_a, **_kw: [])
    monkeypatch.setattr("profilehub.desktop_client.auto_detect_executables", lambda *_a, **_kw: {})
    monkeypatch.setattr("profilehub.engines.provision.installed_verified", lambda: None)
    monkeypatch.setattr("profilehub.engines.provision.bundled_executable", lambda: None)
    monkeypatch.setattr("profilehub.engines.provision.ensure_engine", fake_ensure_engine)
    mgr._provision_extra_engines([], "tok", cfg, FakeCoord(), FakeBackend(), threading.Event())
    assert order == ["aliasmode_chromium", "aliasmode_firefox", "shardx_chromium"]



def test_macos_cdn_items_and_intel_compat() -> None:
    from profilehub.desktop_client import aliasmode_cdn_item, aliasmode_firefox_cdn_item
    from profilehub.engines.aliasmode_chromium import AliasmodeChromiumProvider
    from profilehub.engines.aliasmode_firefox import AliasmodeFirefoxProvider
    from profilehub.engines.contract import IdentityRequest, WorkerClass

    for os_name, arch in (("macos", "arm64"), ("macos", "amd64")):
        c_item = aliasmode_cdn_item(os_name, arch)
        f_item = aliasmode_firefox_cdn_item(os_name, arch)
        assert c_item is not None and len(str(c_item["sha256"])) == 64
        assert f_item is not None and len(str(f_item["sha256"])) == 64

    for provider in (AliasmodeChromiumProvider(), AliasmodeFirefoxProvider()):
        ident = provider.generate_identity(
            IdentityRequest(target_os="macos", locale="en-US", timezone="America/New_York", seed=4242)
        )
        assert provider.check_compat(ident, WorkerClass("m-arm", "arm64", "macos")).level == "ok"
        assert provider.check_compat(ident, WorkerClass("m-x64", "amd64", "macos")).level == "ok"


def test_provision_engine_item_preserves_zip_symlinks_and_rejects_escape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from profilehub.desktop_client import provision_server_engine_item

    def _serve_zip(zbytes: bytes) -> tuple[ThreadingHTTPServer, int]:
        class H(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                self.send_response(200)
                self.send_header("Content-Length", str(len(zbytes)))
                self.end_headers()
                self.wfile.write(zbytes)

            def log_message(self, *_args) -> None:
                return

        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv, srv.server_address[1]

    # 1. Valid relative symlink inside archive
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Chromium.app/Contents/Resources/real.txt", b"ok")
        sym = zipfile.ZipInfo("Chromium.app/Contents/Resources/link.txt")
        sym.create_system = 3
        sym.external_attr = (0o120777 & 0xFFFF) << 16
        z.writestr(sym, b"real.txt")
    data = buf.getvalue()
    sha = hashlib.sha256(data).hexdigest()

    links: list[tuple[str, Path]] = []
    monkeypatch.setattr("profilehub.desktop_client.os.symlink", lambda src, dst: links.append((str(src), Path(dst))))
    srv, port = _serve_zip(data)
    try:
        provision_server_engine_item(
            "https://cp.example",
            "tok",
            {"engine": "aliasmode_chromium", "version": "159", "folder": "mac-sym", "sha256": sha, "download_url": f"http://127.0.0.1:{port}/a.zip"},
            tmp_path / "engines",
        )
        assert len(links) == 1 and links[0][0] == "real.txt" and links[0][1].name == "link.txt"
    finally:
        srv.shutdown()
        srv.server_close()

    # 2. Escaping symlink must be rejected
    bad_buf = io.BytesIO()
    with zipfile.ZipFile(bad_buf, "w") as z:
        bad_sym = zipfile.ZipInfo("Chromium.app/Contents/evil")
        bad_sym.create_system = 3
        bad_sym.external_attr = (0o120777 & 0xFFFF) << 16
        z.writestr(bad_sym, b"../../../../etc/passwd")
    bad_data = bad_buf.getvalue()
    bad_sha = hashlib.sha256(bad_data).hexdigest()

    srv2, port2 = _serve_zip(bad_data)
    try:
        with pytest.raises(ValueError, match="Symlink"):
            provision_server_engine_item(
                "https://cp.example",
                "tok",
                {"engine": "aliasmode_chromium", "version": "159", "folder": "mac-bad", "sha256": bad_sha, "download_url": f"http://127.0.0.1:{port2}/b.zip"},
                tmp_path / "engines",
            )
    finally:
        srv2.shutdown()
        srv2.server_close()


def test_build_client_macos_portable_zip_has_unix_exec_bits_and_no_usr_bin_python(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    scripts_dir = Path(__file__).resolve().parents[2] / "scripts"
    sys.path.insert(0, str(scripts_dir))
    import build_client_macos as bcm

    assert "/usr/bin/python3" not in bcm.INSTALL_COMMAND
    assert "2489be68bae32f95" in bcm.INSTALL_COMMAND
    assert "dcac14758f65167c" in bcm.INSTALL_COMMAND

    monkeypatch.setattr(bcm, "BUILD", tmp_path / "build")
    out_zip = bcm.build_portable_installer("https://profilehub.example.com")
    with zipfile.ZipFile(out_zip, "r") as z:
        assert z.testzip() is None
        for name in ("ProfileHub-macOS/Install-ProfileHub-macOS.command", "ProfileHub-macOS/Uninstall-ProfileHub-macOS.command"):
            info = z.getinfo(name)
            assert info.create_system == 3
            assert (info.external_attr >> 16) == 0o100755
        assert "ProfileHub-macOS/HUONG_DAN_TEST_MACOS.md" in z.namelist()


def test_desktop_client_progress_snapshot_and_callback(tmp_path: Path) -> None:
    from profilehub.desktop_client import EmbeddedAgentManager, provision_server_engine_item

    mgr = EmbeddedAgentManager(
        server_url="http://127.0.0.1:8080",
        worker_url_override=None,
        state_dir=tmp_path / "state",
        executables={},
        auto_provision=False,
    )
    snap = mgr.snapshot()
    assert "progress_pct" in snap and snap["progress_pct"] is None
    assert "progress_label" in snap and snap["progress_label"] is None

    archive = tmp_path / "src.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("aliasmode-chromium-159.0.8154.34-windows-x64/chrome.exe", b"MZ-progress")
    data = archive.read_bytes()
    sha = hashlib.sha256(data).hexdigest()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_args) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    events: list[tuple[int, int, str]] = []
    try:
        item = {
            "engine": "aliasmode_chromium",
            "version": "159",
            "folder": "aliasmode-chromium-159",
            "sha256": sha,
            "download_url": "/eng.zip",
        }
        provision_server_engine_item(
            f"http://127.0.0.1:{port}",
            "tok",
            item,
            tmp_path / "engines",
            progress_cb=lambda done, total, phase: events.append((done, total, phase)),
        )
        phases = [e[2] for e in events]
        assert "download" in phases and "unpack" in phases
        assert events[0][0] == len(data) and events[0][1] == len(data)
    finally:
        server.shutdown()
        server.server_close()


def test_internal_layout_discovery_icon_defaults_and_web(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from profilehub.desktop_client import find_app_icon, find_bundled_defaults, find_web_dist

    root = tmp_path / "ProfileHub"
    internal = root / "_internal"
    (internal / "app" / "web").mkdir(parents=True)
    (internal / "app" / "web" / "index.html").write_text("<html></html>", encoding="utf-8")
    (internal / "AppIcon.ico").write_bytes(b"ico")
    (internal / "client.defaults.json").write_text('{"server_url": "https://example.test"}', encoding="utf-8")

    monkeypatch.delenv("PROFILEHUB_WEB_DIR", raising=False)
    monkeypatch.setattr("profilehub.desktop_client._install_search_dirs", lambda: [root])
    monkeypatch.setattr("profilehub.desktop_client.detect_repo_root", lambda: None)

    assert find_app_icon() == internal / "AppIcon.ico"
    assert find_bundled_defaults() == internal / "client.defaults.json"
    assert find_web_dist(None) is not None


def test_parse_proxy_text_accepts_socks5_and_sock5_variants() -> None:
    from profilehub.services.proxies import parse_proxy_text

    p1 = parse_proxy_text("socks5://203.0.113.10:1080:user1:pass1")
    assert p1 == {"protocol": "socks5", "host": "203.0.113.10", "port": 1080, "username": "user1", "password": "pass1"}
    p2 = parse_proxy_text("sock5://user2:pass2@203.0.113.11:1081")
    assert p2 == {"protocol": "socks5", "host": "203.0.113.11", "port": 1081, "username": "user2", "password": "pass2"}


def test_worker_daemon_auto_stops_when_browser_exits(tmp_path: Path) -> None:
    import time
    from types import SimpleNamespace
    from profilehub.agent.clock import ClockMap
    from profilehub.agent.config import WorkerConfig
    from profilehub.agent.journal import Journal
    from profilehub.agent.worker import Running, WorkerDaemon

    cfg = WorkerConfig(
        worker_id="w-exit",
        worker_class="desktop-windows-amd64",
        arch="amd64",
        coordinator_url="http://127.0.0.1:18081",
        token_file=tmp_path / "tok",
        state_dir=tmp_path / "state",
        backend="native",
        checkpoint_every_s=300,
    )
    rid = uuid.uuid4()
    pid = uuid.uuid4()

    class FakeBackend:
        def has_exited(self, _h) -> bool:
            return True

    daemon = WorkerDaemon(
        cfg,
        SimpleNamespace(),
        FakeBackend(),
        clock=ClockMap(lambda: (time.time(), "b1"), samples=1),
        journal=Journal(tmp_path / "j"),
    )
    daemon.agent.runtimes[rid] = SimpleNamespace(fenced_reason=None)
    daemon.running[rid] = Running(
        grant=SimpleNamespace(runtime_id=rid, profile_id=pid, fencing_token=1, worker_boot_id="b1"),
        material={},
        base_full_rev=0,
        last_checkpoint=10**9,
        started_at=0.0,
    )
    stopped: list[uuid.UUID] = []
    daemon.on_stop = lambda r: stopped.append(r) or {"state": "ready"}  # type: ignore[method-assign]

    stop_ev = threading.Event()
    th = threading.Thread(target=daemon._checkpoints, args=(stop_ev,), daemon=True)
    th.start()
    try:
        deadline = time.monotonic() + 5.0
        while not stopped and time.monotonic() < deadline:
            time.sleep(0.1)
    finally:
        stop_ev.set()
        th.join(timeout=3.0)
    assert stopped == [rid]


def test_auto_detect_ignores_unverified_stale_shardx_engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stale_dir = tmp_path / "ProfileHub" / "engine" / "158.0.8127.36"
    stale_exe = stale_dir / "ShardX-Windows" / "chrome.exe"
    stale_exe.parent.mkdir(parents=True, exist_ok=True)
    stale_exe.write_bytes(b"stale")
    (stale_dir / "engine.json").write_text(
        json.dumps({"engine": "shardx_chromium", "version": "158.0.8127.36", "archive_sha256": "0" * 64, "arch": "amd64"}),
        encoding="utf-8",
    )

    empty_engines = tmp_path / "empty_engines"
    empty_engines.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("PROFILEHUB_ENGINE_DIR", str(tmp_path / "ProfileHub" / "engine"))
    monkeypatch.setenv("PROFILEHUB_ENGINES_DIR", str(empty_engines))
    monkeypatch.setattr("profilehub.desktop_client._install_search_dirs", lambda: [])

    found = auto_detect_executables(tmp_path / "empty-repo")
    assert "shardx_chromium" not in found


def test_provision_extra_engines_installs_shardx_when_missing_from_digests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace
    from profilehub.agent.config import WorkerConfig

    old_exe = tmp_path / "old.exe"
    old_exe.write_bytes(b"old")
    new_exe = tmp_path / "new" / "chrome.exe"
    new_exe.parent.mkdir(parents=True, exist_ok=True)
    new_exe.write_bytes(b"new")

    mgr = EmbeddedAgentManager(
        server_url="http://127.0.0.1:8080",
        worker_url_override=None,
        state_dir=tmp_path / "state",
        executables={"shardx_chromium": str(old_exe)},
        auto_provision=True,
    )
    cfg = WorkerConfig(
        worker_id="w-test",
        worker_class="desktop-windows-amd64",
        arch="amd64",
        coordinator_url="http://127.0.0.1:8080",
        token_file=tmp_path / "tok",
        state_dir=tmp_path / "state",
        backend="native",
        executables={"shardx_chromium": str(old_exe)},
    )

    state = {"installed": False}
    reported: list[dict[str, str]] = []

    class FakeBackend:
        def image_digests(self) -> dict[str, str]:
            d = {"aliasmode_chromium": "native:159:sha256:abc"}
            if state["installed"]:
                d["shardx_chromium"] = "native:158:sha256:def"
            return d

        def cpu_count(self) -> int:
            return 4

    class FakeCoord:
        def report_images(self, worker_id: str, digests: dict[str, str], slots: int, cpus: int) -> None:
            reported.append(dict(digests))

    def fake_ensure_engine(**_kw) -> Path:
        state["installed"] = True
        return new_exe

    monkeypatch.setattr("profilehub.engines.provision.installed_verified", lambda: None)
    monkeypatch.setattr("profilehub.engines.provision.bundled_executable", lambda: None)
    monkeypatch.setattr("profilehub.engines.provision.ensure_engine", fake_ensure_engine)
    monkeypatch.setattr("profilehub.desktop_client.fetch_server_engine_items", lambda *_a, **_kw: [])
    monkeypatch.setattr("profilehub.desktop_client.auto_detect_executables", lambda *_a, **_kw: {})

    mgr._provision_extra_engines([], "tok", cfg, FakeCoord(), FakeBackend(), threading.Event())
    assert state["installed"] is True
    assert mgr.executables["shardx_chromium"] == str(new_exe)
    assert reported and "shardx_chromium" in reported[-1]


def test_aliasmode_cdn_item_and_auth_header_not_sent_to_external_cdn(tmp_path: Path) -> None:
    from profilehub.desktop_client import aliasmode_cdn_item, provision_server_engine_item

    item = aliasmode_cdn_item("windows", "amd64")
    assert item is not None
    assert item["engine"] == "aliasmode_chromium"
    assert item["sha256"] == "eb6eb8dc1f11d728f7e4546fefd3433e23e367878c203ab4f2099a41d113b9c3"
    assert str(item["download_url"]).startswith("https://github.com/aliasmode/aliasmode-chromium/releases/")

    archive = tmp_path / "aliasmode.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("aliasmode-chromium-159.0.8154.34-windows-x64/chrome.exe", b"MZ-aliasmode")
    data = archive.read_bytes()
    sha = hashlib.sha256(data).hexdigest()

    seen_auth: list[str | None] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            seen_auth.append(self.headers.get("Authorization"))
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_args) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        ext_item = {
            "engine": "aliasmode_chromium",
            "version": "159.0.8154.34",
            "folder": "aliasmode-chromium-159",
            "sha256": sha,
            "download_url": f"http://127.0.0.1:{port}/aliasmode.zip",
        }
        provision_server_engine_item("https://control-plane.example", "secret-token", ext_item, tmp_path / "engines")
        assert seen_auth == [None]
    finally:
        server.shutdown()
        server.server_close()


def test_provision_extra_engines_prioritizes_aliasmode_before_shardx(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from profilehub.agent.config import WorkerConfig

    mgr = EmbeddedAgentManager(
        server_url="http://127.0.0.1:8080",
        worker_url_override=None,
        state_dir=tmp_path / "state",
        executables={},
        auto_provision=True,
    )
    cfg = WorkerConfig(
        worker_id="w-prio",
        worker_class="desktop-windows-amd64",
        arch="amd64",
        coordinator_url="http://127.0.0.1:8080",
        token_file=tmp_path / "tok",
        state_dir=tmp_path / "state",
        backend="native",
        executables={},
    )

    order: list[str] = []
    state = {"aliasmode": False, "firefox": False, "shardx": False}

    class FakeBackend:
        def image_digests(self) -> dict[str, str]:
            d: dict[str, str] = {}
            if state["aliasmode"]:
                d["aliasmode_chromium"] = "native:159:sha256:aaa"
            if state["firefox"]:
                d["aliasmode_firefox"] = "native:159:sha256:fff"
            if state["shardx"]:
                d["shardx_chromium"] = "native:158:sha256:bbb"
            return d

        def cpu_count(self) -> int:
            return 4

    class FakeCoord:
        def report_images(self, worker_id: str, digests: dict[str, str], slots: int, cpus: int) -> None:
            return

    def fake_provision_item(_srv, _tok, item, _root, _stop=None, **_kw) -> None:
        eng = str(item["engine"])
        order.append(eng)
        if eng == "aliasmode_chromium":
            state["aliasmode"] = True
        elif eng == "aliasmode_firefox":
            state["firefox"] = True

    def fake_ensure_engine(**_kw) -> Path:
        order.append("shardx_chromium")
        state["shardx"] = True
        p = tmp_path / "shardx" / "chrome.exe"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"s")
        return p

    monkeypatch.setattr("profilehub.desktop_client.provision_server_engine_item", fake_provision_item)
    monkeypatch.setattr("profilehub.desktop_client.fetch_server_engine_items", lambda *_a, **_kw: [])
    monkeypatch.setattr("profilehub.desktop_client.auto_detect_executables", lambda *_a, **_kw: {})
    monkeypatch.setattr("profilehub.engines.provision.installed_verified", lambda: None)
    monkeypatch.setattr("profilehub.engines.provision.bundled_executable", lambda: None)
    monkeypatch.setattr("profilehub.engines.provision.ensure_engine", fake_ensure_engine)
    mgr._provision_extra_engines([], "tok", cfg, FakeCoord(), FakeBackend(), threading.Event())
    assert order == ["aliasmode_chromium", "aliasmode_firefox", "shardx_chromium"]


def test_macos_cdn_items_and_intel_compat() -> None:
    from profilehub.desktop_client import aliasmode_cdn_item, aliasmode_firefox_cdn_item
    from profilehub.engines.aliasmode_chromium import AliasmodeChromiumProvider
    from profilehub.engines.aliasmode_firefox import AliasmodeFirefoxProvider
    from profilehub.engines.contract import IdentityRequest, WorkerClass

    for os_name, arch in (("macos", "arm64"), ("macos", "amd64")):
        c_item = aliasmode_cdn_item(os_name, arch)
        f_item = aliasmode_firefox_cdn_item(os_name, arch)
        assert c_item is not None and len(str(c_item["sha256"])) == 64
        assert f_item is not None and len(str(f_item["sha256"])) == 64

    for provider in (AliasmodeChromiumProvider(), AliasmodeFirefoxProvider()):
        ident = provider.generate_identity(
            IdentityRequest(target_os="macos", locale="en-US", timezone="America/New_York", seed=4242)
        )
        assert provider.check_compat(ident, WorkerClass("m-arm", "arm64", "macos")).level == "ok"
        assert provider.check_compat(ident, WorkerClass("m-x64", "amd64", "macos")).level == "ok"


def test_provision_engine_item_preserves_zip_symlinks_and_rejects_escape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from profilehub.desktop_client import provision_server_engine_item

    def _serve_zip(zbytes: bytes) -> tuple[ThreadingHTTPServer, int]:
        class H(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                self.send_response(200)
                self.send_header("Content-Length", str(len(zbytes)))
                self.end_headers()
                self.wfile.write(zbytes)

            def log_message(self, *_args) -> None:
                return

        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv, srv.server_address[1]

    # 1. Valid relative symlink inside archive
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Chromium.app/Contents/Resources/real.txt", b"ok")
        sym = zipfile.ZipInfo("Chromium.app/Contents/Resources/link.txt")
        sym.create_system = 3
        sym.external_attr = (0o120777 & 0xFFFF) << 16
        z.writestr(sym, b"real.txt")
    data = buf.getvalue()
    sha = hashlib.sha256(data).hexdigest()

    links: list[tuple[str, Path]] = []
    monkeypatch.setattr("profilehub.desktop_client.os.symlink", lambda src, dst: links.append((str(src), Path(dst))))
    srv, port = _serve_zip(data)
    try:
        provision_server_engine_item(
            "https://cp.example",
            "tok",
            {"engine": "aliasmode_chromium", "version": "159", "folder": "mac-sym", "sha256": sha, "download_url": f"http://127.0.0.1:{port}/a.zip"},
            tmp_path / "engines",
        )
        assert len(links) == 1 and links[0][0] == "real.txt" and links[0][1].name == "link.txt"
    finally:
        srv.shutdown()
        srv.server_close()

    # 2. Escaping symlink must be rejected
    bad_buf = io.BytesIO()
    with zipfile.ZipFile(bad_buf, "w") as z:
        bad_sym = zipfile.ZipInfo("Chromium.app/Contents/evil")
        bad_sym.create_system = 3
        bad_sym.external_attr = (0o120777 & 0xFFFF) << 16
        z.writestr(bad_sym, b"../../../../etc/passwd")
    bad_data = bad_buf.getvalue()
    bad_sha = hashlib.sha256(bad_data).hexdigest()

    srv2, port2 = _serve_zip(bad_data)
    try:
        with pytest.raises(ValueError, match="Symlink"):
            provision_server_engine_item(
                "https://cp.example",
                "tok",
                {"engine": "aliasmode_chromium", "version": "159", "folder": "mac-bad", "sha256": bad_sha, "download_url": f"http://127.0.0.1:{port2}/b.zip"},
                tmp_path / "engines",
            )
    finally:
        srv2.shutdown()
        srv2.server_close()


def test_build_client_macos_portable_zip_has_unix_exec_bits_and_no_usr_bin_python(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    scripts_dir = Path(__file__).resolve().parents[2] / "scripts"
    sys.path.insert(0, str(scripts_dir))
    import build_client_macos as bcm

    assert "/usr/bin/python3" not in bcm.INSTALL_COMMAND
    assert "2489be68bae32f95" in bcm.INSTALL_COMMAND
    assert "dcac14758f65167c" in bcm.INSTALL_COMMAND

    monkeypatch.setattr(bcm, "BUILD", tmp_path / "build")
    out_zip = bcm.build_portable_installer("https://profilehub.example.com")
    with zipfile.ZipFile(out_zip, "r") as z:
        assert z.testzip() is None
        for name in ("ProfileHub-macOS/Install-ProfileHub-macOS.command", "ProfileHub-macOS/Uninstall-ProfileHub-macOS.command"):
            info = z.getinfo(name)
            assert info.create_system == 3
            assert (info.external_attr >> 16) == 0o100755
        assert "ProfileHub-macOS/HUONG_DAN_TEST_MACOS.md" in z.namelist()
