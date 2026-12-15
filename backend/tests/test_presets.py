"""Marketplace presets: one call gives a profile the machine and place of that market."""

from __future__ import annotations

import pytest

from profilehub.services import presets

pytestmark = pytest.mark.db


def _profile(admin, body):
    return admin.post("/api/v1/profiles", json=body)


def test_catalog_lists_the_markets_with_sane_values(admin):
    items = admin.get("/api/v1/presets").json()["items"]
    ids = {i["id"] for i in items}
    assert {"ebay-us", "etsy-us", "poshmark-us", "facebook-vn", "facebook-us"} <= ids
    for item in items:
        assert item["target_os"] in ("windows", "macos", "linux")
        assert item["device_kind"] in ("laptop", "office", "highend")
        assert item["start_urls"] and item["start_urls"][0].startswith("https://")
        assert item["platform_version"]  # client hints need a concrete OS version
    vn = next(i for i in items if i["id"] == "facebook-vn")
    assert vn["locale"] == "vi-VN" and vn["timezone"] == "Asia/Ho_Chi_Minh"


def test_one_call_creates_a_profile_with_the_preset(admin):
    r = _profile(admin, {"name": "preset-ebay", "engine": "fingerprint_chromium", "preset": "ebay-us"})
    assert r.status_code == 201, r.text
    body = r.json()
    req = body["identity_request"]
    assert req["target_os"] == "windows"
    assert req["locale"] == "en-US" and req["timezone"] == "America/New_York"
    assert body["tags"] == ["ebay", "us"]
    assert body["start_urls"][0] == "https://www.ebay.com/"
    assert req["device"]["kind"] == "office"


def test_the_form_wins_over_the_preset(admin):
    r = _profile(admin, {"name": "preset-override", "engine": "fingerprint_chromium", "preset": "ebay-us",
                         "locale": "en-GB", "timezone": "Europe/London"})
    assert r.status_code == 201, r.text
    req = r.json()["identity_request"]
    assert req["locale"] == "en-GB" and req["timezone"] == "Europe/London"


def test_unknown_preset_is_a_clear_error(admin):
    r = _profile(admin, {"name": "preset-bad", "engine": "fingerprint_chromium", "preset": "myspace"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "preset_not_found"


def test_batch_of_five_for_one_market(admin):
    body = {"engine": "fingerprint_chromium", "preset": "poshmark-us", "group_id": None,
            "items": [{"name": f"pm-{i}"} for i in range(5)]}
    r = admin.post("/api/v1/profiles/batch", json=body)
    assert r.status_code == 201, r.text
    created = [admin.get(f"/api/v1/profiles/{c['id']}").json() for c in r.json()["created"]]
    assert len(created) == 5
    assert {c["identity_request"]["locale"] for c in created} == {"en-US"}
    seeds = {c["fingerprint"]["seed"] for c in created}
    assert len(seeds) == 5  # one persona each, never shared
    devices = {c["identity_request"]["device"]["kind"] for c in created}
    assert devices == {"laptop"}


def test_preset_requires_a_known_platform_version():
    # a version the catalog does not allow is dropped, not forced (the device keeps a real one)
    assert presets.get("ebay-us").platform_version in ("10.0.0", "15.0.0", "19.0.0")
