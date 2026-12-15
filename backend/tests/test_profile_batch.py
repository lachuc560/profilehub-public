"""Many profiles at once (POST /profiles/batch): all or none, one proxy and
one device per profile, same checks and audit as a single create."""

from __future__ import annotations

import uuid

import psycopg
import pytest

from profilehub.engines import devices as D

pytestmark = pytest.mark.db


def _batch(names, proxies=None, **shared):
    items = [{"name": n} for n in names]
    for item, line in zip(items, proxies or [], strict=False):
        item["proxy_text"] = line
    return {"engine": "camoufox", "target_os": "windows", "locale": "en-US", "timezone": "America/New_York",
            "proxy_country": "US", "items": items, **shared}


def _count(database, prefix):
    with psycopg.connect(database["url"]) as c:
        return c.execute("SELECT count(*) FROM browser_profile WHERE name LIKE %s", (prefix + "%",)).fetchone()[0]


def test_a_batch_creates_each_profile_with_its_own_proxy_and_device(admin, database):
    p = f"batch-{uuid.uuid4().hex[:6]}"
    lines = [f"198.51.100.{n}:8000:user{n}:pw-{n}-secret" for n in range(101, 104)]
    r = admin.post("/api/v1/profiles/batch", json=_batch([f"{p} 001", f"{p} 002", f"{p} 003"], lines))
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["count"] == 3 and [x["name"] for x in out["created"]] == [f"{p} 001", f"{p} 002", f"{p} 003"]
    details = [admin.get(f"/api/v1/profiles/{x['id']}").json() for x in out["created"]]
    assert len({d["proxy"]["id"] for d in details}) == 3
    assert all(d["state"] == "maintenance" for d in details)
    for d in details:
        dev = d["identity_request"]["device"]
        assert D.normalize("camoufox", "windows", dev) == dev
    assert "secret" not in r.text
    with psycopg.connect(database["url"]) as c:
        row = c.execute("SELECT details FROM audit_event WHERE action = 'profile.batch_create' "
                        "ORDER BY id DESC LIMIT 1").fetchone()
        assert row[0]["count"] == 3
        assert c.execute("SELECT count(*) FROM proxy WHERE host LIKE '198.51.100.10%%' AND expected_country = 'US'"
                         ).fetchone()[0] == 3


def test_one_bad_item_creates_nothing_and_names_the_profile(admin, database):
    p = f"bad-{uuid.uuid4().hex[:6]}"
    lines = ["198.51.100.121:8000", "not a proxy line", "198.51.100.123:8000"]
    r = admin.post("/api/v1/profiles/batch", json=_batch([f"{p} 1", f"{p} 2", f"{p} 3"], lines))
    assert r.status_code == 400, r.text
    err = r.json()["error"]
    assert err["index"] == 2 and err["message"].startswith(f"Profile 2 ({p} 2)")
    assert _count(database, p) == 0
    with psycopg.connect(database["url"]) as c:
        assert c.execute("SELECT count(*) FROM proxy WHERE host = '198.51.100.121'").fetchone()[0] == 0


def test_names_must_be_unique_in_the_batch_and_staff_creates_private_batch(admin, staff, database):
    p = f"dup-{uuid.uuid4().hex[:6]}"
    r = admin.post("/api/v1/profiles/batch", json=_batch([f"{p} a", f"{p} A"]))
    assert r.status_code == 400 and r.json()["error"]["code"] == "batch_duplicate_name"
    assert _count(database, p) == 0
    r = staff.post("/api/v1/profiles/batch", json={**_batch([f"{p} s"]), "group_id": str(uuid.uuid4())})
    assert r.status_code == 201, r.text
    created = staff.get(f"/api/v1/profiles/{r.json()['created'][0]['id']}").json()
    assert created["assignee"]["id"] == str(staff.id)
    assert created["group"] is None
    assert created["self_owned"] is True


def test_items_may_bring_their_own_location_and_device(admin, database):
    p = f"own-{uuid.uuid4().hex[:6]}"
    dev = {"kind": "office", "screen": {"width": 1920, "height": 1080}, "cores": 8, "gpu": "intel", "os_version": None}
    body = _batch([f"{p} 1", f"{p} 2"])
    body["items"][1].update({"locale": "vi-VN", "timezone": "Asia/Ho_Chi_Minh",
                             "geolocation": {"latitude": 10.77, "longitude": 106.7, "accuracy": 1000},
                             "device": dev})
    r = admin.post("/api/v1/profiles/batch", json=body)
    assert r.status_code == 201, r.text
    second = admin.get(f"/api/v1/profiles/{r.json()['created'][1]['id']}").json()["identity_request"]
    assert second["timezone"] == "Asia/Ho_Chi_Minh" and second["locale"] == "vi-VN"
    assert second["device"] == dev
    first = admin.get(f"/api/v1/profiles/{r.json()['created'][0]['id']}").json()["identity_request"]
    assert first["timezone"] == "America/New_York" and first["geolocation"] is None


# --- Trang mở sẵn (start URLs) -------------------------------------------------------


def test_start_urls_are_checked_stored_and_editable(admin, database):
    from profilehub.services.common import ServiceError
    from profilehub.services.profiles import check_start_urls

    assert check_start_urls(["facebook.com", " https://business.facebook.com/ ", "facebook.com", ""]) == [
        "https://facebook.com", "https://business.facebook.com/"]
    for bad in (["javascript:alert(1)"], ["ftp://x.test"], ["https://user:pw@x.test"], [f"x{i}.test" for i in range(11)]):
        with pytest.raises(ServiceError):
            check_start_urls(bad)
    p = f"start-{uuid.uuid4().hex[:6]}"
    r = admin.post("/api/v1/profiles/batch", json=_batch([f"{p} 1"], start_urls=["facebook.com"]))
    assert r.status_code == 201, r.text
    pid = r.json()["created"][0]["id"]
    assert admin.get(f"/api/v1/profiles/{pid}").json()["start_urls"] == ["https://facebook.com"]
    r = admin.patch(f"/api/v1/profiles/{pid}", json={"start_urls": ["https://www.facebook.com/pages", "news.test"]})
    assert r.status_code == 200, r.text
    assert r.json()["start_urls"] == ["https://www.facebook.com/pages", "https://news.test"]
    r = admin.patch(f"/api/v1/profiles/{pid}", json={"start_urls": ["https://a:b@x.test"]})
    assert r.status_code == 400 and r.json()["error"]["code"] == "bad_start_url"


def test_the_runner_opens_start_pages_that_are_not_already_open():
    import asyncio

    from profilehub.runtime.runner import open_start_tabs

    class Page:
        def __init__(self, url="about:blank"):
            self.url = url

        def is_closed(self):
            return False

        async def goto(self, url, **_):
            self.url = url

    class Ctx:
        def __init__(self, urls):
            self.pages = [Page(u) for u in urls]

        async def new_page(self):
            self.pages.append(Page())
            return self.pages[-1]

    ctx = Ctx(["https://facebook.com/"])  # restored from the last session
    n = asyncio.run(open_start_tabs(ctx, ["https://facebook.com", "https://news.test", "ftp://no.test"]))
    assert n == 1 and [p.url for p in ctx.pages] == ["https://facebook.com/", "https://news.test"]
    blank = Ctx(["about:blank"])  # first start: the blank tab is used first
    assert asyncio.run(open_start_tabs(blank, ["https://a.test", "https://b.test"])) == 2
    assert [p.url for p in blank.pages] == ["https://a.test", "https://b.test"]


def test_a_paused_engine_refuses_new_profiles_with_its_reason(admin, database):
    from profilehub.cli import PAUSED_FOR_NEW, sync_engine_builds

    try:
        with psycopg.connect(database["url"]) as c:
            sync_engine_builds(c)  # the product default: Camoufox paused for new profiles
        r = admin.post("/api/v1/profiles", json={"name": f"paused-{uuid.uuid4().hex[:6]}", "engine": "camoufox",
                                                 "target_os": "windows", "locale": "en-US",
                                                 "timezone": "America/New_York"})
        assert r.status_code == 400 and r.json()["error"]["code"] == "engine_unavailable"
        assert "WebGL" in r.json()["error"]["message"] and "camoufox" in PAUSED_FOR_NEW
        meta = {e["engine"]: e for e in admin.get("/api/v1/meta").json()["engines"]}
        assert meta["camoufox"]["enabled_for_new"] is False and meta["fingerprint_chromium"]["enabled_for_new"]
        r = admin.post("/api/v1/profiles", json={"name": f"fpc-{uuid.uuid4().hex[:6]}", "engine": "fingerprint_chromium",
                                                 "target_os": "windows", "locale": "en-US",
                                                 "timezone": "America/New_York"})
        assert r.status_code == 201, r.text
    finally:
        with psycopg.connect(database["url"]) as c:
            sync_engine_builds(c, paused={})
