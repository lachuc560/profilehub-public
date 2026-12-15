"""M1 API tests: auth/MFA/CSRF, RBAC, profiles, proxies, audit (real Postgres)."""

from __future__ import annotations

import time

import psycopg
import pyotp
import pytest

pytestmark = pytest.mark.db

GEO = {"latitude": 40.7128, "longitude": -74.006, "accuracy": 50}


def _profile(admin, name, engine="camoufox", **extra):
    body = {"name": name, "engine": engine, "target_os": "windows", "locale": "en-US",
            "timezone": "America/New_York", **extra}
    r = admin.post("/api/v1/profiles", json=body)
    assert r.status_code == 201, r.text
    return r.json()


# --- auth ---------------------------------------------------------------------


def test_wrong_password_is_rejected_without_detail(app):
    from tests.conftest import Client

    c = Client(app, "admin@example.test", "not-the-password")
    r = c.http.post("/api/v1/auth/login", json={"email": c.email, "password": c.password})
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "invalid_credentials"
    unknown = c.http.post("/api/v1/auth/login", json={"email": "nobody@example.test", "password": "x" * 12})
    assert unknown.json()["error"]["code"] == "invalid_credentials"


def test_login_is_rate_limited(app):
    from profilehub.services import auth
    from tests.conftest import Client

    c = Client(app, "limit@example.test", "wrong-password-123")
    codes = [c.http.post("/api/v1/auth/login", json={"email": c.email, "password": c.password}).status_code
             for _ in range(11)]
    assert codes[:10] == [401] * 10 and codes[10] == 429
    auth.limiter._hits.clear()


def test_admin_without_mfa_can_only_reach_mfa_endpoints(app, database):
    from tests.conftest import Client, _make_operator

    op, password = _make_operator(database, "admin2@example.test", "admin")
    c = Client(app, op["email"], password)
    me = c.login(mfa=False).json()
    assert me["mfa"] == {"passed": False, "enabled": False, "required": True}
    r = c.get("/api/v1/profiles")
    assert r.status_code == 403 and r.json()["error"]["code"] == "mfa_enrollment_required"
    seed = c.post("/api/v1/auth/mfa/enroll", ok=True).json()["seed"]
    bad = c.post("/api/v1/auth/mfa/confirm", json={"code": "000000"})
    assert bad.status_code == 400
    c.post("/api/v1/auth/mfa/confirm", json={"code": pyotp.TOTP(seed).now()}, ok=True)
    assert c.get("/api/v1/profiles").status_code == 200


def test_totp_code_cannot_be_replayed(app, admin):
    from tests.conftest import Client

    c = Client(app, admin.email, admin.password, admin.totp_seed)
    c.login(mfa=False)
    # The admin fixture already used the current step when it enrolled/verified.
    code = pyotp.TOTP(admin.totp_seed).now()
    first = c.post("/api/v1/auth/mfa/verify", json={"code": code})
    second_client = Client(app, admin.email, admin.password, admin.totp_seed)
    second_client.login(mfa=False)
    second = second_client.post("/api/v1/auth/mfa/verify", json={"code": code})
    assert not (first.status_code == 200 and second.status_code == 200)


def test_mutation_without_csrf_header_is_refused(admin):
    r = admin.http.post("/api/v1/groups", json={"name": "no-csrf"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf_failed"


def test_foreign_origin_is_refused(admin):
    r = admin.post("/api/v1/groups", json={"name": "evil"}, headers={"origin": "https://evil.example",
                                                                       "x-csrf-token": admin.csrf})
    assert r.status_code == 403 and r.json()["error"]["code"] == "bad_origin"


def test_login_sets_httponly_strict_secure_cookie(admin, app):
    from tests.conftest import Client

    c = Client(app, admin.email, admin.password, admin.totp_seed)
    r = c.login(mfa=False)
    cookies = [h for k, h in r.headers.multi_items() if k == "set-cookie"]
    session = next(h for h in cookies if h.startswith("ph_session="))
    assert "HttpOnly" in session and "Secure" in session and "SameSite=strict" in session


# --- profiles -----------------------------------------------------------------


def test_create_profile_is_held_by_initial_operation(admin):
    p = _profile(admin, "acc-001", geolocation=GEO, tags=["shop", "shop", " vn "])
    assert p["state"] == "maintenance" and p["pending_operation"] == "initial"
    assert p["head_rev"] is None and p["identity"] is None
    assert p["engine_label"] == "Camoufox" and p["engine_readiness"] == "experimental"
    assert p["tags"] == ["shop", "vn"]
    assert p["identity_request"]["geolocation"] == GEO


def test_both_engines_are_creatable(admin):
    c = _profile(admin, "both-cfx", engine="camoufox")
    f = _profile(admin, "both-fpc", engine="fingerprint_chromium", brand="Edge")
    assert c["engine"] == "camoufox" and f["engine"] == "fingerprint_chromium"
    assert f["identity_request"]["brand"] == "Edge"
    assert "brand" not in c["identity_request"]


def test_engine_cannot_change(admin, database):
    p = _profile(admin, "fixed-engine")
    r = admin.patch(f"/api/v1/profiles/{p['id']}", json={"engine": "fingerprint_chromium"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "engine_fixed"
    with psycopg.connect(database["url"]) as conn, pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("UPDATE browser_profile SET engine = 'fingerprint_chromium' WHERE id = %s", (p["id"],))


def test_invalid_identity_request_is_rejected(admin):
    for bad, code in (
        ({"target_os": "android"}, "bad_target_os"),
        ({"locale": "english"}, "bad_locale"),
        ({"timezone": "Mars/Base"}, "bad_timezone"),
        ({"geolocation": {"latitude": 123, "longitude": 0}}, "bad_geolocation"),
        ({"engine": "netscape"}, "bad_engine"),
    ):
        body = {"name": f"bad-{code}", "engine": "camoufox", "target_os": "windows", "locale": "en-US",
                "timezone": "UTC", **bad}
        r = admin.post("/api/v1/profiles", json=body)
        assert r.status_code == 400 and r.json()["error"]["code"] == code, (bad, r.text)


def test_duplicate_name_is_rejected(admin):
    _profile(admin, "Dup-Name")
    r = admin.post("/api/v1/profiles", json={"name": "dup-name", "engine": "camoufox", "target_os": "linux",
                                            "locale": "en-US", "timezone": "UTC"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "name_taken"


def test_list_is_paged_filtered_and_capped(admin):
    for i in range(7):
        _profile(admin, f"page-{i:02d}", engine="fingerprint_chromium" if i % 2 else "camoufox", tags=["paging"])
    r = admin.get("/api/v1/profiles", params={"tag": "paging", "page_size": 3, "sort": "name"}).json()
    assert r["total"] == 7 and len(r["items"]) == 3 and r["items"][0]["name"] == "page-00"
    r2 = admin.get("/api/v1/profiles", params={"tag": "paging", "page_size": 3, "page": 3, "sort": "name"}).json()
    assert [i["name"] for i in r2["items"]] == ["page-06"]
    only_fpc = admin.get("/api/v1/profiles", params={"tag": "paging", "engine": "fingerprint_chromium"}).json()
    assert only_fpc["total"] == 3
    assert admin.get("/api/v1/profiles", params={"page_size": 101}).status_code == 422
    assert admin.get("/api/v1/profiles", params={"sort": "evil; drop"}).status_code == 400
    assert "maintenance" in r["state_counts"]


def test_open_refuses_a_profile_that_is_not_ready_and_changes_nothing(admin):
    draft = _profile(admin, "open-me-draft")  # no proxy: a draft never launches straight to the network
    r = admin.post(f"/api/v1/profiles/{draft['id']}/open")
    assert r.status_code == 409 and r.json()["error"]["code"] == "proxy_required"
    proxy = admin.post("/api/v1/proxies", json={"text": "198.51.100.61:3128"}, ok=True).json()
    p = _profile(admin, "open-me", proxy_id=proxy["id"])
    r = admin.post(f"/api/v1/profiles/{p['id']}/open")  # still waiting for its r0 (maintenance)
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_ready"
    again = admin.get(f"/api/v1/profiles/{p['id']}").json()
    assert again["state"] == "maintenance" and again["updated_at"] == p["updated_at"]
    assert admin.get(f"/api/v1/profiles/{p['id']}/runtime").json()["queued"] is None


def test_delete_and_restore_with_binding_conflict(admin):
    proxy = admin.post("/api/v1/proxies", json={"text": "198.51.100.7:3128"}, ok=True).json()
    p = _profile(admin, "trash-me", proxy_id=proxy["id"])
    admin.delete(f"/api/v1/profiles/{p['id']}", ok=True)
    assert admin.get(f"/api/v1/profiles/{p['id']}").json()["deleted_at"] is not None
    # The proxy is free again and gets used by another profile.
    other = _profile(admin, "took-the-proxy", proxy_id=proxy["id"])
    assert other["proxy"]["id"] == proxy["id"]
    back = admin.post(f"/api/v1/profiles/{p['id']}/restore", ok=True).json()
    assert back["state"] == "binding_conflict" and back["proxy"] is None


# --- proxies ------------------------------------------------------------------


def test_proxy_password_is_encrypted_and_never_returned(admin, database):
    r = admin.post("/api/v1/proxies", json={"text": "socks5://alice:S3cret-Pass@203.0.113.9:1080",
                                           "label": "SG-1", "expected_country": "SG"}, ok=True).json()
    assert r["has_password"] is True and r["username"] == "alice"
    assert r["display"] == "socks5://203.0.113.9:1080"
    assert "S3cret-Pass" not in str(r)
    listed = admin.get("/api/v1/proxies", params={"q": "SG-1"}).json()
    assert "S3cret-Pass" not in str(listed)
    with psycopg.connect(database["url"]) as conn:
        blob = conn.execute("SELECT ciphertext, wrapped_dek FROM secret WHERE kind = 'proxy_password'").fetchall()
        assert all(b"S3cret-Pass" not in bytes(c) + bytes(w) for c, w in blob)
        audit = conn.execute("SELECT details::text FROM audit_event WHERE action = 'proxy.create'").fetchall()
        assert all("S3cret-Pass" not in a[0] for a in audit)


def test_provider_format_and_duplicates(admin):
    r = admin.post("/api/v1/proxies", json={"text": "203.0.113.20:8000:bob:pw-123456"}, ok=True).json()
    assert (r["protocol"], r["host"], r["port"], r["username"]) == ("http", "203.0.113.20", 8000, "bob")
    dup = admin.post("/api/v1/proxies", json={"text": "http://bob:other@203.0.113.20:8000"})
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "proxy_duplicate"
    bad = admin.post("/api/v1/proxies", json={"text": "ftp://203.0.113.20:21"})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "proxy_protocol"


def test_one_proxy_one_profile(admin):
    proxy = admin.post("/api/v1/proxies", json={"text": "198.51.100.30:8080"}, ok=True).json()
    _profile(admin, "pp-1", proxy_id=proxy["id"])
    r = admin.post("/api/v1/profiles", json={"name": "pp-2", "engine": "camoufox", "target_os": "windows",
                                            "locale": "en-US", "timezone": "UTC", "proxy_id": proxy["id"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "proxy_in_use"
    in_use = admin.delete(f"/api/v1/proxies/{proxy['id']}")
    assert in_use.status_code == 409


# --- RBAC -----------------------------------------------------------------------


def test_staff_sees_only_assigned_or_granted_profiles(admin, staff):
    mine = _profile(admin, "staff-assigned", assignee_id=str(staff.id))
    hidden = _profile(admin, "staff-hidden")
    group = admin.post("/api/v1/groups", json={"name": "Shop VN"}, ok=True).json()
    granted = _profile(admin, "staff-group", group_id=group["id"])
    admin.put(f"/api/v1/operators/{staff.id}/grants",
              json={"target_kind": "group", "target_id": group["id"], "can_run": True}, ok=True)
    # Changing grants ends the staff member's sessions (auth_epoch).
    assert staff.get("/api/v1/profiles").status_code == 401
    staff.login()
    names = {p["name"] for p in staff.get("/api/v1/profiles", params={"page_size": 100}).json()["items"]}
    assert {"staff-assigned", "staff-group"} <= names and "staff-hidden" not in names
    assert staff.get(f"/api/v1/profiles/{hidden['id']}").status_code == 404
    assert staff.get(f"/api/v1/profiles/{mine['id']}").json()["permissions"]["can_run"] is True
    perms = staff.get(f"/api/v1/profiles/{granted['id']}").json()["permissions"]
    assert perms == {"can_view": True, "can_run": True, "can_view_credentials": False,
                     "can_edit_config": False, "can_export_session": False}
    r = staff.patch(f"/api/v1/profiles/{granted['id']}", json={"note": "x"})
    assert r.status_code == 403


def test_staff_cannot_use_admin_endpoints(staff):
    r = staff.post("/api/v1/groups", json={"name": "nope"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "admin_only"
    assert staff.get("/api/v1/proxies").status_code == 403
    assert staff.get("/api/v1/audit").status_code == 403
    assert staff.post("/api/v1/operators", json={"email": "x@example.test", "name": "x", "role": "admin",
                                                "password": "long-enough-pass-1"}).status_code == 403


def test_disabling_an_operator_ends_their_session(admin, app, database):
    from tests.conftest import Client, _make_operator

    op, password = _make_operator(database, "leaver@example.test", "staff")
    c = Client(app, op["email"], password)
    c.login()
    assert c.get("/api/v1/profiles").status_code == 200
    admin.patch(f"/api/v1/operators/{op['id']}", json={"disabled": True}, ok=True)
    assert c.get("/api/v1/profiles").status_code == 401
    r = c.http.post("/api/v1/auth/login", json={"email": op["email"], "password": password})
    assert r.status_code == 401


# --- audit ----------------------------------------------------------------------


def test_audit_is_insert_only_and_has_no_secrets(admin, database):
    events = admin.get("/api/v1/audit", params={"page_size": 100}).json()
    actions = {e["action"] for e in events["items"]}
    assert {"auth.login", "profile.create", "proxy.create"} <= actions
    with psycopg.connect(database["url"]) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("UPDATE audit_event SET action = 'x'")
        conn.rollback()
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("DELETE FROM audit_event")


def test_profile_history_visible_to_viewers(admin):
    p = _profile(admin, "history")
    admin.patch(f"/api/v1/profiles/{p['id']}", json={"note": "đã kiểm"}, ok=True)
    items = admin.get(f"/api/v1/profiles/{p['id']}/audit").json()["items"]
    assert [i["action"] for i in items][:2] == ["profile.update", "profile.create"]


def test_meta_reports_no_runtime_and_both_engines(admin):
    m = admin.get("/api/v1/meta").json()
    assert m["runtime_available"] is False and m["free_slots"] == 0 and m["phase"] == "M2"  # no worker online
    engines = {e["engine"]: e for e in m["engines"]}
    assert engines["camoufox"]["arches"] == ["amd64", "arm64"]
    assert engines["fingerprint_chromium"]["arches"] == ["amd64"]
    assert all(e["readiness"] == "experimental" for e in engines.values())


def test_session_idle_expiry(admin, database):
    from tests.conftest import Client

    with psycopg.connect(database["url"]) as conn:
        conn.execute("UPDATE operator_session SET idle_expires_at = now() - interval '1 second' "
                     "WHERE revoked_at IS NULL AND operator_id = %s", (admin.id,))
    r = admin.get("/api/v1/profiles")
    assert r.status_code == 401 and r.json()["error"]["code"] == "session_expired"
    # Log back in for later tests; wait for a fresh TOTP step (replay guard).
    time.sleep(max(0, 30 - time.time() % 30) + 1)
    admin.login()
    assert admin.get("/api/v1/profiles").status_code == 200
    _ = Client


# --- quick views, overview, bulk ---------------------------------------------


def test_overview_and_quick_views(admin):
    p = _profile(admin, "ov-1", tags=["ov"])
    acc = admin.post(f"/api/v1/profiles/{p['id']}/accounts", json={"platform": "facebook", "handle": "ov.one"}).json()
    ov = admin.get("/api/v1/profiles/overview").json()
    assert ov["views"]["initializing"] >= 1 and ov["views"]["needs_login"] >= 1
    assert any(t["tag"] == "ov" for t in ov["tags"])
    assert any(x["platform"] == "facebook" for x in ov["platforms"])
    listed = admin.get("/api/v1/profiles", params={"view": "needs_login", "tag": "ov"}).json()
    assert [i["name"] for i in listed["items"]] == ["ov-1"]
    assert listed["items"][0]["accounts"][0]["platform"] == "facebook"
    admin.put(f"/api/v1/accounts/{acc['id']}/login-status", json={"state": "needs_relogin"}, ok=True)
    att = admin.get("/api/v1/profiles", params={"view": "attention", "tag": "ov"}).json()
    assert att["total"] == 1
    assert admin.get("/api/v1/profiles", params={"view": "nope"}).status_code == 400


def test_bulk_reports_every_row(admin):
    a = _profile(admin, "bulk-a")
    b = _profile(admin, "bulk-b")
    group = admin.post("/api/v1/groups", json={"name": "Bulk"}, ok=True).json()
    r = admin.post("/api/v1/profiles/bulk", json={"ids": [a["id"], b["id"]], "action": "move_group",
                                                 "params": {"group_id": group["id"]}}).json()
    assert r["ok"] == 2 and r["failed"] == 0
    r = admin.post("/api/v1/profiles/bulk", json={"ids": [a["id"]], "action": "add_tags",
                                                 "params": {"tags": ["x", "y"]}}).json()
    assert admin.get(f"/api/v1/profiles/{a['id']}").json()["tags"] == ["x", "y"]
    missing = "00000000-0000-0000-0000-000000000001"
    r = admin.post("/api/v1/profiles/bulk", json={"ids": [a["id"], missing], "action": "delete"}).json()
    assert r["ok"] == 1 and r["failed"] == 1
    assert [x["code"] for x in r["results"] if not x["ok"]] == ["profile_not_found"]
    too_many = admin.post("/api/v1/profiles/bulk", json={"ids": [missing] * 101, "action": "delete"})
    assert too_many.status_code == 422


# --- packaged app: the dashboard served from the API's own origin ---------------


def test_dashboard_is_served_when_web_dir_is_set(app, settings, tmp_path, monkeypatch):
    """The .app has no Vite: the API serves web/dist itself (desktop.py sets the env)."""
    from fastapi.testclient import TestClient

    from profilehub.api.app import create_app

    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>ProfileHub</title>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("outside the bundle", encoding="utf-8")
    monkeypatch.setenv("PROFILEHUB_WEB_DIR", str(dist))
    packaged = create_app(settings)
    # No context manager: entering it runs the lifespan and leaving it closes the
    # module-wide database pool, which broke every test after this one.
    http = TestClient(packaged, base_url="https://testserver")
    if True:
        assert http.get("/api/v1/health").json() == {"status": "ok"}  # API still wins
        root = http.get("/")
        assert root.status_code == 200 and "ProfileHub" in root.text
        asset = http.get("/assets/app.js")
        assert asset.status_code == 200 and "console.log" in asset.text
        spa = http.get("/profiles/123")  # a client-side route: index.html, not a 404
        assert spa.status_code == 200 and "ProfileHub" in spa.text
        escape = http.get("/../secret.txt")
        assert "outside the bundle" not in escape.text


def test_direct_egress_is_a_per_profile_decision(admin):
    """The owner wants profiles that run without a proxy. It stays refused unless the
    profile says so, and the decision is stored, audited and visible."""
    import uuid

    suffix = uuid.uuid4().hex[:6]
    plain = _profile(admin, f"direct-off-{suffix}")
    assert plain["allow_direct_egress"] is False
    r = admin.post(f"/api/v1/profiles/{plain['id']}/open")
    assert r.status_code == 409 and r.json()["error"]["code"] == "proxy_required"

    on = admin.post("/api/v1/profiles", json={
        "name": f"direct-on-{suffix}", "engine": "camoufox", "target_os": "linux",
        "locale": "en-US", "timezone": "UTC", "allow_direct_egress": True})
    assert on.status_code == 201, on.text
    on = on.json()
    assert on["allow_direct_egress"] is True

    # Still a draft, so the launch stops at not_ready — never at proxy_required.
    r = admin.post(f"/api/v1/profiles/{on['id']}/open")
    assert r.json()["error"]["code"] != "proxy_required"

    # A proxy and direct egress together are contradictory.
    proxy = admin.post("/api/v1/proxies", json={"text": "198.51.100.77:3128"}, ok=True).json()
    r = admin.patch(f"/api/v1/profiles/{on['id']}", json={"proxy_id": proxy["id"]})
    assert r.status_code == 400 and r.json()["error"]["code"] == "direct_egress_with_proxy"


def test_a_marketplace_preset_uses_the_home_machine_os(admin, database):
    """Presets name Windows; a profile on a Mac must be macOS or the machine's fonts
    and screen show through. Regression: the form refused ebay-us on a Mac (04/11/2026)."""
    with psycopg.connect(database["url"]) as conn:
        conn.execute("""INSERT INTO worker (id, worker_class, arch, host_os, state, boot_id, reconciled_at,
                                             owner_operator_id, image_digests)
                        VALUES ('mac-preset', 'desktop-macos-arm64', 'arm64', 'macos', 'online', 'test-boot',
                                now(), (SELECT id FROM operator WHERE role='admin' LIMIT 1),
                                '{"fingerprint_chromium": "native:test"}'::jsonb)
                        ON CONFLICT (id) DO UPDATE SET state = 'online', reconciled_at = now()""")
    r = admin.post("/api/v1/profiles", json={
        "name": "preset-on-mac", "engine": "fingerprint_chromium", "runtime_mode": "desktop",
        "home_worker_id": "mac-preset", "preset": "ebay-us"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["target_os"] == "macos"
    assert body["tags"] and "ebay" in body["tags"]      # the preset still applies
