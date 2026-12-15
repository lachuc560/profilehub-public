"""Cookie import / export and moving a desktop profile (D3, ADR-006)."""

from __future__ import annotations

import contextlib
import json
import sys
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg.rows import dict_row

from profilehub.services import cookies as C
from profilehub.services.common import ServiceError

sys.path.insert(0, str(Path(__file__).parent))
from test_desktop import desktop  # noqa: E402
from test_placement import open_, operator, ready_profile, stop_proof, worker  # noqa: E402

FPC = __import__("profilehub.engines.fingerprint_chromium", fromlist=["BUILD"]).BUILD.id


# --- parsing ------------------------------------------------------------------------


def test_the_usual_cookie_exports_all_parse_to_one_shape():
    playwright = [{"name": "sid", "value": "a", "domain": ".example.com", "path": "/", "expires": 1893456000,
                   "httpOnly": True, "secure": True, "sameSite": "Lax"}]
    edit_this = [{"name": "sid", "value": "a", "domain": ".example.com", "path": "/", "expirationDate": 1893456000.5,
                  "hostOnly": False, "httpOnly": True, "secure": True, "sameSite": "no_restriction", "session": False}]
    netscape = "# Netscape HTTP Cookie File\n#HttpOnly_.example.com\tTRUE\t/\tTRUE\t1893456000\tsid\ta\n"
    storage_state = json.dumps({"cookies": playwright, "origins": []})
    for text in (json.dumps(playwright), json.dumps(edit_this), netscape, storage_state):
        [c] = C.parse_cookies(text)
        assert (c["name"], c["value"], c["domain"], c["path"], c["httpOnly"], c["secure"]) == (
            "sid", "a", ".example.com", "/", True, True)
        assert c["expires"] > 1893455999
    [s] = C.parse_cookies(json.dumps([{"name": "x", "value": "1", "domain": "a.test", "session": True,
                                        "sameSite": "no_restriction"}]))
    assert s["expires"] == -1 and s["sameSite"] == "Lax"  # SameSite=None needs Secure
    dup = C.parse_cookies(json.dumps([{"name": "x", "value": "1", "domain": "a.test"},
                                      {"name": "x", "value": "2", "domain": "a.test"}]))
    assert [d["value"] for d in dup] == ["2"]


@pytest.mark.parametrize("text,code", [
    ("", "cookies_empty"), ("[]", "cookies_empty"), ("{not json", "cookies_bad_format"),
    (json.dumps([{"name": "x", "value": "1", "domain": "bad domain"}]), "cookies_bad_format"),
    (json.dumps([{"name": "", "value": "1", "domain": "a.test"}]), "cookies_bad_format"),
    (json.dumps([{"name": "x", "domain": "a.test", "path": "nope"}]), "cookies_bad_format"),
    (json.dumps([{"name": f"c{i}", "value": "1", "domain": "a.test"} for i in range(5001)]), "cookies_too_many"),
    ("a\tb\tc\n", "cookies_bad_format"),
])
def test_bad_cookie_files_are_refused_with_a_reason(text, code):
    with pytest.raises(ServiceError) as e:
        C.parse_cookies(text)
    assert e.value.code == code


# --- import, launch, transfer (real Postgres) ---------------------------------------


@pytest.fixture(scope="module")
def tx(database):
    @contextlib.contextmanager
    def _tx():
        with psycopg.connect(database["url"], row_factory=dict_row) as conn, conn.transaction():
            yield conn

    return _tx


@pytest.mark.db
def test_imported_cookies_stay_in_the_vault_until_a_launch_reaches_running(admin, staff, tx, database):
    pid = ready_profile(tx, database["workspace_id"], FPC)
    secret = f"v-{uuid.uuid4().hex}"
    body = {"text": json.dumps([{"name": "imp", "value": secret, "domain": ".shop.test"}])}
    r = admin.post(f"/api/v1/profiles/{pid}/cookies/import", json=body)
    assert r.status_code == 201, r.text
    assert r.json()["count"] == 1 and r.json()["domains"] == ["shop.test"]
    assert staff.post(f"/api/v1/profiles/{pid}/cookies/import", json=body).status_code in (403, 404)
    assert [i["count"] for i in admin.get(f"/api/v1/profiles/{pid}/cookies/imports").json()["imports"]] == [1]
    with tx() as c:
        assert secret not in json.dumps(c.execute("SELECT * FROM cookie_import WHERE profile_id = %s",
                                                  (pid,)).fetchall(), default=str)
        assert secret not in json.dumps(c.execute("SELECT details FROM audit_event WHERE profile_id = %s",
                                                  (pid,)).fetchall(), default=str)
    worker(tx, images=("fingerprint_chromium",))
    rid = open_(tx, pid, operator(tx, database["workspace_id"]))["runtime"]["id"]
    with tx() as c:
        got = C.pending_for_launch(c, pid, rid, database["key"])
    assert [g["value"] for g in got] == [secret]
    with tx() as c:  # what core.activate does once that launch runs
        c.execute("UPDATE cookie_import SET applied_at = now() WHERE runtime_id = %s", (rid,))
        assert C.pending_for_launch(c, pid, rid, database["key"]) == []


@pytest.mark.db
def test_an_import_can_be_cancelled_before_it_is_applied(admin, tx, database):
    pid = ready_profile(tx, database["workspace_id"], FPC)
    imp = admin.post(f"/api/v1/profiles/{pid}/cookies/import",
                     json={"text": json.dumps([{"name": "a", "value": "1", "domain": "x.test"}])}, ok=True).json()
    assert admin.delete(f"/api/v1/profiles/{pid}/cookies/imports/{imp['id']}").status_code == 204
    assert admin.get(f"/api/v1/profiles/{pid}/cookies/imports").json()["imports"] == []
    assert admin.delete(f"/api/v1/profiles/{pid}/cookies/imports/{imp['id']}").status_code == 404


@pytest.mark.db
def test_export_needs_a_closed_profile_and_the_permission(admin, staff, tx, database):
    pid = ready_profile(tx, database["workspace_id"], FPC)
    assert staff.post(f"/api/v1/profiles/{pid}/cookies/export").status_code in (403, 404)
    r = admin.post(f"/api/v1/profiles/{pid}/cookies/export")  # r0 only: nothing saved yet
    assert r.status_code == 200 and r.json()["cookies"] == [] and r.headers["cache-control"] == "no-store"


@pytest.mark.db
def test_transfer_moves_a_closed_desktop_profile_to_a_machine_of_its_os(admin, tx, database):
    ws = database["workspace_id"]
    a_owner, b_owner = operator(tx, ws), operator(tx, ws)
    mac_a, mac_b = desktop(tx, a_owner), desktop(tx, b_owner)
    win = desktop(tx, b_owner, host_os="windows", arch="amd64")
    pid = ready_profile(tx, ws, FPC)
    with tx() as c:
        c.execute("UPDATE browser_profile SET runtime_mode = 'desktop', home_worker_id = %s, target_os = 'macos' "
                  "WHERE id = %s", (mac_a, pid))
    r = admin.post(f"/api/v1/profiles/{pid}/transfer", json={"worker_id": win})
    assert r.status_code == 400 and r.json()["error"]["code"] == "machine_os_mismatch"
    open_(tx, pid, a_owner)  # open on A: busy
    r = admin.post(f"/api/v1/profiles/{pid}/transfer", json={"worker_id": mac_b})
    assert r.status_code == 409 and r.json()["error"]["code"] == "profile_busy"
    with tx() as c:
        rid = c.execute("SELECT id FROM runtime WHERE profile_id = %s AND stop_confirmed_at IS NULL",
                        (pid,)).fetchone()["id"]
    assert stop_proof(tx, rid) == "ready"  # closed again (never started)
    r = admin.post(f"/api/v1/profiles/{pid}/transfer", json={"worker_id": mac_b})
    assert r.status_code == 200, r.text
    assert r.json()["home_machine"]["id"] == mac_b and r.json()["home_machine"]["owner"]["id"] == str(b_owner)
    with tx() as c:
        a = c.execute("SELECT details FROM audit_event WHERE action = 'profile.transfer' AND profile_id = %s",
                      (pid,)).fetchone()
    assert a["details"]["from"] == mac_a and a["details"]["to"] == mac_b
    from profilehub.coordinator import placement

    with pytest.raises(placement.PlacementError):
        open_(tx, pid, a_owner)  # A's machine is no longer its home
    assert open_(tx, pid, b_owner)["runtime"]["worker_id"] == mac_b


def test_a_foreign_machines_cookie_store_and_key_are_dropped(tmp_path):
    from profilehub.runtime.runner import Runner

    for rel in ("Default/Network/Cookies", "Default/Network/Cookies-journal", "Default/Preferences"):
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x")
    (tmp_path / "Local State").write_text(json.dumps({"os_crypt": {"encrypted_key": "abc"}, "browser": {"x": 1}}))
    r = Runner.__new__(Runner)
    r.profile_dir = tmp_path
    dropped = r._drop_machine_bound_store()
    assert dropped == ["Default/Network/Cookies", "Default/Network/Cookies-journal", "Local State:os_crypt"]
    assert (tmp_path / "Default/Preferences").exists()  # the rest of the profile stays
    assert json.loads((tmp_path / "Local State").read_text()) == {"browser": {"x": 1}}
