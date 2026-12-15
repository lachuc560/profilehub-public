"""Vault API (IMPLEMENTATION_PLAN §4.1) against a real Postgres."""

from __future__ import annotations

import psycopg
import pyotp
import pytest

pytestmark = pytest.mark.db

SEED = "JBSWY3DPEHPK3PXP"  # RFC 6238 style test seed, not a real account


def _profile(admin, name, **extra):
    r = admin.post("/api/v1/profiles", json={"name": name, "engine": "camoufox", "target_os": "windows",
                                            "locale": "en-US", "timezone": "UTC", **extra})
    assert r.status_code == 201, r.text
    return r.json()


def _account(admin, profile_id, **extra):
    body = {"platform": "facebook", "handle": "shop.vn.01", "login_id": "shop01@example.test",
            "password": "Pw-Not-Real-123", "totp_seed": SEED, **extra}
    r = admin.post(f"/api/v1/profiles/{profile_id}/accounts", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_credentials_are_never_listed(admin, database):
    p = _profile(admin, "vault-1")
    acc = _account(admin, p["id"])
    assert acc["has_password"] and acc["has_totp"] and acc["login_id"] == "shop01@example.test"
    listed = admin.get(f"/api/v1/profiles/{p['id']}/accounts").json()
    assert "Pw-Not-Real-123" not in str(listed) and SEED not in str(listed)
    with psycopg.connect(database["url"]) as conn:
        rows = conn.execute("SELECT ciphertext FROM secret WHERE kind IN ('account_password', 'account_totp_seed')").fetchall()
        assert all(b"Pw-Not-Real-123" not in bytes(r[0]) and SEED.encode() not in bytes(r[0]) for r in rows)


def test_reveal_and_current_totp_for_permitted_admin(admin, database):
    p = _profile(admin, "vault-2")
    acc = _account(admin, p["id"], handle="shop.vn.02")
    r = admin.post(f"/api/v1/vault/accounts/{acc['id']}/reveal-password")
    assert r.status_code == 200 and r.json()["password"] == "Pw-Not-Real-123"
    assert r.headers["cache-control"] == "no-store"
    t = admin.get(f"/api/v1/vault/accounts/{acc['id']}/current-totp").json()
    assert t["code"] == pyotp.TOTP(SEED).now() and 0 < t["valid_for_s"] <= 30
    assert "seed" not in t
    with psycopg.connect(database["url"]) as conn:
        details = [r[0] for r in conn.execute(
            "SELECT details::text FROM audit_event WHERE action IN ('vault.reveal_password', 'vault.current_totp')").fetchall()]
    assert details and all("Pw-Not-Real-123" not in d and t["code"] not in d for d in details)


def test_reveal_needs_permission_on_that_profile_and_is_audited(admin, staff, database):
    p = _profile(admin, "vault-3", assignee_id=str(staff.id))
    acc = _account(admin, p["id"], handle="shop.vn.03")
    staff.login() if staff.get("/api/v1/profiles").status_code == 401 else None
    # Assigned (can view and run) but no can_view_credentials.
    r = staff.post(f"/api/v1/vault/accounts/{acc['id']}/reveal-password")
    assert r.status_code == 403
    with psycopg.connect(database["url"]) as conn:
        denied = conn.execute("SELECT count(*) FROM audit_event WHERE action = 'vault.reveal_password' "
                              "AND result = 'denied' AND actor_id = %s", (staff.id,)).fetchone()[0]
    assert denied >= 1


def test_vault_needs_mfa_enrolled_even_with_permission(admin, staff):
    p = _profile(admin, "vault-4")
    acc = _account(admin, p["id"], handle="shop.vn.04")
    admin.put(f"/api/v1/operators/{staff.id}/grants", json={"target_kind": "profile", "target_id": p["id"],
                                                           "can_run": True, "can_view_credentials": True}, ok=True)
    staff.login()
    r = staff.post(f"/api/v1/vault/accounts/{acc['id']}/reveal-password")
    assert r.status_code == 403 and r.json()["error"]["code"] == "mfa_enrollment_required"


def test_one_account_one_profile_and_no_rotation(admin):
    p1 = _profile(admin, "vault-5")
    p2 = _profile(admin, "vault-6")
    acc = _account(admin, p1["id"], handle="unique.handle")
    dup = admin.post(f"/api/v1/profiles/{p2['id']}/accounts", json={"platform": "facebook", "handle": "Unique.Handle"})
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "account_in_use"
    same_platform = admin.post(f"/api/v1/profiles/{p1['id']}/accounts", json={"platform": "facebook", "handle": "other"})
    assert same_platform.status_code == 409 and same_platform.json()["error"]["code"] == "platform_taken"
    admin.delete(f"/api/v1/accounts/{acc['id']}", ok=True)
    rotated = admin.post(f"/api/v1/profiles/{p1['id']}/accounts", json={"platform": "facebook", "handle": "another"})
    assert rotated.status_code == 409 and rotated.json()["error"]["code"] == "account_rotation"
    # Re-binding the same handle to the same profile is allowed.
    again = admin.post(f"/api/v1/profiles/{p1['id']}/accounts", json={"platform": "facebook", "handle": "unique.handle"})
    assert again.status_code == 201


def test_bad_totp_seed_is_rejected(admin):
    p = _profile(admin, "vault-7")
    r = admin.post(f"/api/v1/profiles/{p['id']}/accounts",
                   json={"platform": "tiktok", "handle": "x", "totp_seed": "not base32!"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "bad_totp_seed"


def test_login_status_is_an_operator_label(admin):
    p = _profile(admin, "vault-8")
    acc = _account(admin, p["id"], handle="shop.vn.08")
    admin.put(f"/api/v1/accounts/{acc['id']}/login-status", json={"state": "logged_in_by_operator"}, ok=True)
    item = admin.get(f"/api/v1/profiles/{p['id']}/accounts").json()["items"][0]
    assert item["login_status"]["state"] == "logged_in_by_operator"
    bad = admin.put(f"/api/v1/accounts/{acc['id']}/login-status", json={"state": "verified_logged_in"})
    assert bad.status_code == 400


def test_inject_is_not_available_without_a_runtime(admin):
    r = admin.post("/api/v1/runtimes/00000000-0000-0000-0000-000000000000/inject-credential")
    assert r.status_code == 503 and r.json()["error"]["code"] == "runtime_unavailable"


def test_failed_login_is_audited_even_though_the_request_fails(app, database):
    from tests.conftest import Client

    c = Client(app, "admin@example.test", "definitely-wrong-pw")
    c.http.post("/api/v1/auth/login", json={"email": c.email, "password": c.password})
    with psycopg.connect(database["url"]) as conn:
        n = conn.execute("SELECT count(*) FROM audit_event WHERE action = 'auth.login' AND result = 'denied'").fetchone()[0]
    assert n >= 1
