"""P1: proxy pool (import, assign, real check, replace) and fingerprint seeds.

Real Postgres, the API through TestClient, and a fake probe: no test ever opens a
socket to a proxy or to the public IP-echo services.
"""

from __future__ import annotations

import psycopg
import pytest

from profilehub.services import fingerprints, proxies, proxy_probe

pytestmark = pytest.mark.db


def _profile(admin, name, **extra):
    body = {"name": name, "engine": "fingerprint_chromium", "target_os": "windows", "locale": "vi-VN",
            "timezone": "Asia/Ho_Chi_Minh", **extra}
    r = admin.post("/api/v1/profiles", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _proxy(admin, text, **extra):
    r = admin.post("/api/v1/proxies", json={"text": text, **extra})
    assert r.status_code == 201, r.text
    return r.json()


def _fake(ok=True, ip="203.0.113.44", country="US", timezone="America/New_York", latency=120, error=None):
    def probe(protocol, host, port, username, password):  # noqa: ANN001
        return {"ok": ok, "exit_ip": ip if ok else None, "country": country if ok else None,
                "timezone": timezone if ok else None, "latency_ms": latency, "error_code": error,
                "error": None, "details": {"protocol": protocol}}
    return probe


# --- the probe itself (no network) -----------------------------------------


def test_proxy_url_hides_nothing_but_encodes_it():
    url = proxy_probe.proxy_url("socks5", "203.0.113.9", 1080, "user@x", "p:ss/w@rd")
    assert url.startswith("socks5h://")  # remote DNS: the machine's resolver never sees the host
    assert "user%40x:p%3Ass%2Fw%40rd@203.0.113.9:1080" in url


def test_exit_ip_reads_every_shape_the_services_return():
    assert proxy_probe._exit_ip({"ip": "198.51.100.1"}) == "198.51.100.1"
    assert proxy_probe._exit_ip({"origin": "198.51.100.2, 198.51.100.3"}) == "198.51.100.2, 198.51.100.3"
    assert proxy_probe._exit_ip("198.51.100.4\n") == "198.51.100.4"
    assert proxy_probe._exit_ip({"nope": 1}) is None


def test_failure_reasons_never_echo_the_proxy_credentials():
    class ProxyError(Exception):
        pass

    err = ProxyError("Cannot connect to proxy http://user:secret@203.0.113.9:1080")
    code, reason = proxy_probe._classify(err)
    assert code == "proxy_unreachable"
    assert "secret" not in reason and "203.0.113.9" not in reason


# --- import ----------------------------------------------------------------


def test_bulk_import_keeps_the_good_lines_and_names_the_bad_ones(admin):
    r = admin.post("/api/v1/proxies/bulk", json={
        "lines": ["198.51.100.10:8000:u1:p1", "socks5://u2:p2@198.51.100.11:1080",
                  "this-is-not-a-proxy", "198.51.100.10:8000:u1:p1"],
        "label_prefix": "9p", "provider": "9proxy", "kind": "residential", "rotation": "sticky",
        "expected_country": "US",
    })
    body = r.json()
    assert body["created"] == 2 and body["failed"] == 2
    good, bad = body["items"][0], body["items"][2]
    assert good["ok"] and good["proxy"]["kind"] == "residential"
    assert good["proxy"]["rotation"] == "sticky" and good["proxy"]["provider"] == "9proxy"
    assert good["proxy"]["label"] == "9p-001"
    assert bad["ok"] is False and bad["error"]["code"] == "proxy_format"
    # the 4th line is the 1st again: the duplicate rule still applies
    assert body["items"][3]["error"]["code"] == "proxy_duplicate"


def test_bulk_import_allowed_for_staff_and_isolated_on_admin_proxies(admin, staff):
    r_staff = staff.post("/api/v1/proxies/bulk", json={"lines": ["198.51.100.12:3128"]})
    assert r_staff.status_code == 200, r_staff.text
    assert r_staff.json()["created"] == 1
    staff_proxy_id = r_staff.json()["items"][0]["proxy"]["id"]

    # Staff can edit/delete their own proxy, but cannot edit/delete admin's proxy
    assert staff.patch(f"/api/v1/proxies/{staff_proxy_id}", json={"label": "Staff Proxy"}).status_code == 200
    admin_proxy = _proxy(admin, "198.51.100.13:3128")
    assert staff.patch(f"/api/v1/proxies/{admin_proxy['id']}", json={"label": "Nope"}).status_code == 403
    assert staff.delete(f"/api/v1/proxies/{admin_proxy['id']}").status_code == 403


# --- check -----------------------------------------------------------------


def test_check_records_the_exit_and_becomes_the_expected_country(admin, monkeypatch):
    proxy = _proxy(admin, "198.51.100.20:3128")
    assert proxy["last_check"] is None and "proxy_never_checked" in [w["code"] for w in proxy["warnings"]]
    monkeypatch.setattr("profilehub.services.proxies.proxy_probe.probe", _fake())
    r = admin.post(f"/api/v1/proxies/{proxy['id']}/check")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["check"]["exit_ip"] == "203.0.113.44"
    after = body["proxy"]
    assert after["last_check"]["ok"] is True and after["last_check"]["country"] == "US"
    assert after["last_check"]["latency_ms"] == 120
    assert after["expected_country"] == "US"  # a proxy with no country learns its own
    assert after["fail_streak"] == 0


def test_two_failures_mark_a_proxy_dead(admin, monkeypatch):
    proxy = _proxy(admin, "198.51.100.21:3128")
    monkeypatch.setattr("profilehub.services.proxies.proxy_probe.probe",
                        _fake(ok=False, error="proxy_timeout"))
    admin.post(f"/api/v1/proxies/{proxy['id']}/check")
    second = admin.post(f"/api/v1/proxies/{proxy['id']}/check").json()["proxy"]
    assert second["fail_streak"] == 2
    assert "proxy_dead" in [w["code"] for w in second["warnings"]]
    monkeypatch.setattr("profilehub.services.proxies.proxy_probe.probe", _fake())
    back = admin.post(f"/api/v1/proxies/{proxy['id']}/check").json()["proxy"]
    assert back["fail_streak"] == 0


def test_check_many_checks_each_one(admin, monkeypatch):
    a = _proxy(admin, "198.51.100.22:3128")
    b = _proxy(admin, "198.51.100.23:3128")
    monkeypatch.setattr("profilehub.services.proxies.proxy_probe.probe", _fake())
    body = admin.post("/api/v1/proxies/check", json={"ids": [a["id"], b["id"]]}).json()
    assert [i["ok"] for i in body["items"]] == [True, True]


# --- pairing with a profile ------------------------------------------------


def test_geo_mismatch_is_reported_on_the_profile(admin, monkeypatch):
    profile = _profile(admin, "geo-mismatch")  # vi-VN / Asia/Ho_Chi_Minh
    proxy = _proxy(admin, "198.51.100.30:3128")
    assert admin.post(f"/api/v1/profiles/{profile['id']}/proxy",
                      json={"proxy_id": proxy["id"]}).status_code == 200
    monkeypatch.setattr("profilehub.services.proxies.proxy_probe.probe", _fake())  # US / New York
    admin.post(f"/api/v1/proxies/{proxy['id']}/check")
    got = admin.get(f"/api/v1/profiles/{profile['id']}").json()["proxy"]
    codes = {w["code"] for w in got["warnings"]}
    assert {"proxy_timezone_mismatch", "proxy_language_mismatch", "proxy_region_mismatch"} <= codes
    # the same warning is on the proxy row itself, so the Proxy page shows it too
    row = admin.get(f"/api/v1/proxies/{proxy['id']}").json()
    assert row["last_check"]["timezone"] == "America/New_York"
    assert "proxy_timezone_mismatch" in {w["code"] for w in row["warnings"]}


def test_matching_geo_has_no_warning(admin, monkeypatch):
    profile = _profile(admin, "geo-match", locale="en-US", timezone="America/New_York")
    proxy = _proxy(admin, "198.51.100.31:3128")
    admin.post(f"/api/v1/profiles/{profile['id']}/proxy", json={"proxy_id": proxy["id"]}, ok=True)
    monkeypatch.setattr("profilehub.services.proxies.proxy_probe.probe", _fake())
    admin.post(f"/api/v1/proxies/{proxy['id']}/check")
    got = admin.get(f"/api/v1/profiles/{profile['id']}").json()["proxy"]
    assert got["warnings"] == []


def test_assign_hands_out_distinct_free_proxies(admin):
    profiles = [_profile(admin, f"assign-{i}") for i in range(3)]
    body = admin.post("/api/v1/proxies/assign",
                      json={"profile_ids": [p["id"] for p in profiles]}).json()
    assert body["assigned"] == 3
    used = [item["proxy"]["id"] for item in body["items"]]
    assert len(set(used)) == 3  # never the same endpoint twice
    for profile in profiles:
        got = admin.get(f"/api/v1/profiles/{profile['id']}").json()["proxy"]
        assert got is not None and got["id"] in used


def test_assign_uses_the_given_proxies_in_order(admin):
    one = _proxy(admin, "198.51.100.70:3128")
    two = _proxy(admin, "198.51.100.71:3128")
    profiles = [_profile(admin, "order-a"), _profile(admin, "order-b")]
    body = admin.post("/api/v1/proxies/assign", json={
        "profile_ids": [p["id"] for p in profiles], "proxy_ids": [two["id"], one["id"]]}).json()
    assert [i["proxy"]["id"] for i in body["items"]] == [two["id"], one["id"]]


def test_assign_refuses_a_proxy_another_profile_holds(admin):
    held = _proxy(admin, "198.51.100.72:3128")
    first = _profile(admin, "holder-a")
    admin.post(f"/api/v1/profiles/{first['id']}/proxy", json={"proxy_id": held["id"]}, ok=True)
    second = _profile(admin, "holder-b")
    body = admin.post("/api/v1/proxies/assign",
                      json={"profile_ids": [second["id"]], "proxy_ids": [held["id"]]}).json()
    # the held proxy is skipped and a free one is handed out instead
    assert body["items"][0]["proxy"]["id"] != held["id"]


def test_assign_skips_an_open_profile(admin, database):
    profile = _profile(admin, "assign-open")
    _proxy(admin, "198.51.100.50:3128")
    with psycopg.connect(database["url"]) as conn:
        conn.execute("UPDATE browser_profile SET lifecycle_state = 'running', head_session_rev = 1,"
                     " engine_locked_at = now() WHERE id = %s", (profile["id"],))
        conn.commit()
    body = admin.post("/api/v1/proxies/assign", json={"profile_ids": [profile["id"]]}).json()
    assert body["items"][0]["ok"] is False and "đóng" in body["items"][0]["error"].lower()


def test_replace_is_audited_and_refused_while_open(admin, database):
    profile = _profile(admin, "replace-me")
    old = _proxy(admin, "198.51.100.60:3128")
    new = _proxy(admin, "198.51.100.61:3128")
    admin.post(f"/api/v1/profiles/{profile['id']}/proxy", json={"proxy_id": old["id"]}, ok=True)
    r = admin.post(f"/api/v1/profiles/{profile['id']}/proxy", json={"proxy_id": new["id"]})
    assert r.status_code == 200 and r.json()["proxy"]["id"] == new["id"]
    audit = admin.get(f"/api/v1/profiles/{profile['id']}/audit").json()["items"]
    entry = next(a for a in audit if a["action"] == "proxy.replace")
    assert "xác minh" in entry["details"]["warning"]
    with psycopg.connect(database["url"]) as conn:
        conn.execute("UPDATE browser_profile SET lifecycle_state = 'running', head_session_rev = 1,"
                     " engine_locked_at = now() WHERE id = %s", (profile["id"],))
        conn.commit()
    blocked = admin.post(f"/api/v1/profiles/{profile['id']}/proxy", json={"proxy_id": old["id"]})
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "profile_open"


# --- fingerprint -----------------------------------------------------------


def test_two_profiles_never_share_a_seed(admin, database):
    a = _profile(admin, "seed-a")
    b = _profile(admin, "seed-b")
    assert a["fingerprint"]["seed"] != b["fingerprint"]["seed"]
    # what the DB guarantees, not what the test hopes
    with pytest.raises(psycopg.errors.UniqueViolation), psycopg.connect(database["url"]) as conn:
        conn.execute("UPDATE browser_profile SET fingerprint_seed = %s WHERE id = %s",
                     (a["fingerprint"]["seed"], b["id"]))


def test_seed_is_the_one_handed_to_the_engine(admin, database):
    profile = _profile(admin, "seed-in-request")
    with psycopg.connect(database["url"]) as conn:
        row = conn.execute("SELECT identity_request, fingerprint_seed FROM browser_profile WHERE id = %s",
                           (profile["id"],)).fetchone()
    assert row[0]["seed"] == row[1]


def test_fingerprint_summary_and_ua_come_from_the_identity():
    identity = {"engine": "fingerprint_chromium@148.0.7778.215+a1", "engine_build_id": "fpc-148",
                "target_os": "windows", "locale": "vi-VN", "timezone": "Asia/Ho_Chi_Minh",
                "payload": {"persona": {"seed": 1234, "platform": "windows", "platform_version": "15.0.0",
                                        "brand": "Chrome", "hardware_concurrency": 8,
                                        "timezone": "Asia/Ho_Chi_Minh", "locale": "vi-VN"},
                            "screen": {"width": 1920, "height": 1080}}}
    row = fingerprints.summary(identity, "148.0.7778.215")
    assert row["os"] == "windows" and row["cores"] == 8 and row["screen"]["width"] == 1920
    assert "Windows NT 10.0" in row["user_agent"] and "Chrome/148" in row["user_agent"]
    key = fingerprints.coarse_key(row)
    assert key == fingerprints.coarse_key({**row})
    assert fingerprints.identity_hash(identity) == fingerprints.identity_hash({**identity})


def test_publish_stores_what_the_identity_presents(admin, database):
    profile = _profile(admin, "publish-fp")
    identity = {"engine": "fingerprint_chromium@148.0.7778.215+a1",
                "engine_build_id": "fingerprint_chromium@148.0.7778.215+a1", "target_os": "windows",
                "locale": "vi-VN", "timezone": "Asia/Ho_Chi_Minh",
                "payload": {"persona": {"seed": 424242, "platform": "windows", "platform_version": "15.0.0",
                                        "brand": "Chrome", "hardware_concurrency": 4,
                                        "timezone": "Asia/Ho_Chi_Minh", "locale": "vi-VN"},
                            "screen": {"width": 1920, "height": 1080}}}
    with psycopg.connect(database["url"]) as conn:
        fingerprints.publish(conn, profile["id"], identity, "148.0.7778.215")
        conn.commit()
    got = admin.get(f"/api/v1/profiles/{profile['id']}").json()["fingerprint"]
    assert got["short"] == fingerprints.identity_hash(identity)[:12]
    assert got["specs"]["cores"] == 4 and "Windows NT 10.0" in got["specs"]["user_agent"]
    assert got["coarse_key"] == fingerprints.coarse_key(got["specs"])


def test_same_utc_offset_is_not_a_timezone_mismatch():
    # a VN exit that ip-api names Asia/Bangkok: same +07:00, so no tell for a site
    assert proxies.geo_warnings("VN", "Asia/Bangkok", "Asia/Ho_Chi_Minh", "vi-VN") == []
    assert [w["code"] for w in proxies.geo_warnings("US", "America/New_York", "Asia/Ho_Chi_Minh", "vi-VN")] \
        == ["proxy_timezone_mismatch", "proxy_language_mismatch", "proxy_region_mismatch"]


# --- automatic GEO from the measured exit ----------------------------------


def test_align_geo_takes_the_measured_exit(admin, monkeypatch):
    profile = _profile(admin, "align-me")  # vi-VN / Asia/Ho_Chi_Minh, no identity yet
    proxy = _proxy(admin, "198.51.100.80:3128")
    admin.post(f"/api/v1/profiles/{profile['id']}/proxy", json={"proxy_id": proxy["id"]}, ok=True)
    monkeypatch.setattr("profilehub.services.proxies.proxy_probe.probe", _fake())  # US / America/New_York
    admin.post(f"/api/v1/proxies/{proxy['id']}/check")
    r = admin.post(f"/api/v1/profiles/{profile['id']}/align-geo")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["identity_request"]["timezone"] == "America/New_York"
    assert body["identity_request"]["locale"] == "en-US"
    audit = admin.get(f"/api/v1/profiles/{profile['id']}/audit").json()["items"]
    entry = next(a for a in audit if a["action"] == "profile.align_geo")
    assert entry["details"]["before"]["timezone"] == "Asia/Ho_Chi_Minh"


def test_align_geo_refuses_without_a_check(admin):
    profile = _profile(admin, "align-no-check")
    proxy = _proxy(admin, "198.51.100.81:3128")
    admin.post(f"/api/v1/profiles/{profile['id']}/proxy", json={"proxy_id": proxy["id"]}, ok=True)
    r = admin.post(f"/api/v1/profiles/{profile['id']}/align-geo")
    assert r.status_code == 400 and r.json()["error"]["code"] == "proxy_check_missing"


def test_align_geo_updates_closed_profile_even_after_identity_exists(admin, database):
    profile = _profile(admin, "align-after-id")
    proxy = _proxy(admin, "198.51.100.82:3128")
    admin.post(f"/api/v1/profiles/{profile['id']}/proxy", json={"proxy_id": proxy["id"]}, ok=True)
    with psycopg.connect(database["url"]) as conn:
        conn.execute(
            """INSERT INTO proxy_check (proxy_id, via, ok, country, timezone)
               VALUES (%s, 'manual', true, 'US', 'America/New_York')""",
            (proxy["id"],),
        )
        conn.commit()
    r = admin.post(f"/api/v1/profiles/{profile['id']}/align-geo")
    assert r.status_code == 200, r.text
    assert r.json()["identity_request"]["timezone"] == "America/New_York"
    assert r.json()["identity_request"]["locale"] == "en-US"
