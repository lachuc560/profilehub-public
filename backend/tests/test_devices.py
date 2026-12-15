"""Device presets (engines/devices.py): catalog, honoured by the engines,
checked by the coordinator, CPU pinning and placement."""

from __future__ import annotations

import contextlib
import uuid
from random import Random

import psycopg
import pytest
from psycopg.rows import dict_row

from profilehub.agent.runtime_backend import cpuset
from profilehub.coordinator import core, initial, placement
from profilehub.engines import devices as D
from profilehub.engines import get_provider
from profilehub.engines.contract import IdentityRequest

ENGINES = ("camoufox", "fingerprint_chromium")
OSES = ("windows", "macos", "linux")


# --- catalog ------------------------------------------------------------------


def test_every_camoufox_gpu_and_screen_is_one_firefox_really_reports():
    """Each GPU pair has recorded WebGL parameters, each screen can be
    generated exactly, Apple Silicon never has fewer than 8 cores."""
    webgl = pytest.importorskip("camoufox.webgl")
    fp = pytest.importorskip("camoufox.fingerprints")
    from camoufox.coherence import APPLE_SILICON_CORES

    short = {"windows": "win", "macos": "mac", "linux": "lin"}
    for target_os, gpus in D.GPUS.items():
        recorded = webgl.firefox_gpus(short[target_os])
        for key, g in gpus.items():
            assert (g.vendor, g.renderer) in recorded, (target_os, key)
    gen = fp._generator()
    for target_os, kinds in D.CATALOG.items():
        for kind in kinds.values():
            for w, h, _ in kind.screens:
                assert w >= 1366 and h >= 768 or target_os == "macos" and (w, h) >= (1440, 900)
                gen.generate(browser="Firefox", os=fp._FPGEN_OS[target_os], **fp.Screen(w, w, h, h).as_conditions())
            assert all(g in D.GPUS[target_os] for g, _ in kind.gpus)
            if target_os == "macos":
                assert all(c in APPLE_SILICON_CORES for c, _ in kind.cores)


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("target_os", OSES)
def test_a_drawn_device_is_always_a_valid_one(engine, target_os):
    rng = Random(7)
    seen = set()
    for _ in range(200):
        d = D.draw(engine, target_os, rng=rng)
        assert D.normalize(engine, target_os, d) == d
        assert (d["gpu"] is None) == (engine == "fingerprint_chromium")
        assert (d["os_version"] is None) == (engine == "camoufox")
        seen.add((d["kind"], d["screen"]["width"], d["cores"]))
    assert len(seen) > 10  # random, not one device for everyone


def test_normalize_refuses_what_the_kind_or_the_fleet_does_not_have():
    good = D.draw("camoufox", "windows", "laptop", rng=Random(1))
    with pytest.raises(D.DeviceError) as e:
        D.normalize("camoufox", "windows", {**good, "screen": {"width": 3840, "height": 2160}})
    assert e.value.field == "screen"
    with pytest.raises(D.DeviceError) as e:
        D.normalize("camoufox", "windows", {**good, "gpu": "nvidia"})  # no discrete GPU in this laptop kind
    assert e.value.field == "gpu"
    with pytest.raises(D.DeviceError) as e:
        D.normalize("camoufox", "macos", {**good, "kind": "laptop", "screen": {"width": 1470, "height": 956},
                                          "cores": 4, "gpu": "apple"})
    assert e.value.field == "cores"
    hi = D.draw("camoufox", "windows", "highend", rng=Random(2))
    with pytest.raises(D.DeviceError) as e:
        D.normalize("camoufox", "windows", {**hi, "cores": 16}, max_cores=12)
    assert e.value.field == "cores" and "12" in str(e.value)
    with pytest.raises(D.DeviceError):
        D.normalize("fingerprint_chromium", "windows", {**good, "gpu": None, "os_version": "11.0.0"})
    # A GPU sent for fingerprint-chromium is not something it can pin: dropped, not stored.
    fpc = D.normalize("fingerprint_chromium", "windows", {**good, "os_version": "10.0.0"})
    assert fpc["gpu"] is None and fpc["os_version"] == "10.0.0"
    # A small fleet: random draws stay within it.
    for seed in range(50):
        assert D.draw("camoufox", "windows", max_cores=8, rng=Random(seed))["cores"] <= 8


# --- engines honour it ----------------------------------------------------------


def test_fingerprint_chromium_pins_cores_screen_and_os_version():
    p = get_provider("fingerprint_chromium")
    for seed in range(20):
        d = D.draw("fingerprint_chromium", "windows", rng=Random(seed))
        ident = p.generate_identity(IdentityRequest("windows", "vi-VN", "Asia/Ho_Chi_Minh", device=d))
        assert D.mismatch(d, ident) is None
        assert ident.payload["persona"]["hardware_concurrency"] == d["cores"]
        assert ident.payload["persona"]["platform_version"] == d["os_version"]
        assert p.expected_observation(ident)["screen.width"] == d["screen"]["width"]


def test_the_coordinator_refuses_an_identity_that_is_not_the_requested_device():
    p = get_provider("fingerprint_chromium")
    d = D.draw("fingerprint_chromium", "macos", "laptop", rng=Random(3))
    other = {**d, "cores": 14 if d["cores"] != 14 else 12}
    ident = p.generate_identity(IdentityRequest("macos", "en-US", "America/New_York", device=other))
    profile = {"engine": "fingerprint_chromium", "engine_build_id": ident.engine_build_id,
               "identity_request": {"target_os": "macos", "locale": "en-US", "timezone": "America/New_York",
                                    "device": d}}
    assert initial._matches_request(ident, profile) == "device.cores"
    profile["identity_request"]["device"] = other
    assert initial._matches_request(ident, profile) is None
    # Profiles created before device presets have none: nothing to compare.
    profile["identity_request"].pop("device")
    assert initial._matches_request(ident, profile) is None


def test_presented_reads_a_camoufox_identity():
    from profilehub.engines.contract import Identity

    g = D.GPUS["windows"]["nvidia"]
    ident = Identity("camoufox", "camoufox@x", 1, "windows", "en-US", "UTC", None,
                     {"camou_config": {"screen.width": 2560, "screen.height": 1440,
                                       "navigator.hardwareConcurrency": 16, "webGl:renderer": g.renderer}})
    d = {"kind": "highend", "screen": {"width": 2560, "height": 1440}, "cores": 16, "gpu": "nvidia", "os_version": None}
    assert D.mismatch(d, ident) is None
    assert D.mismatch({**d, "gpu": "amd"}, ident) == "gpu"


# --- runtime CPU pinning -----------------------------------------------------------


def test_the_runtime_is_pinned_to_as_many_cpus_as_the_identity_reports():
    rid = uuid.uuid4()
    cpus = cpuset(8, 12, rid).split(",")
    assert len(cpus) == 8 and len(set(cpus)) == 8 and all(0 <= int(c) < 12 for c in cpus)
    assert cpuset(8, 12, rid) == cpuset(8, 12, rid)  # stable for one runtime
    assert cpuset(16, 12, rid) is None  # cannot be honoured: not pinned (noted by the backend)
    assert cpuset(None, 12, rid) is None and cpuset(8, None, rid) is None
    starts = {cpuset(4, 12, uuid.uuid4()).split(",")[0] for _ in range(60)}
    assert len(starts) > 3  # runtimes spread over the host


# --- placement and API (real Postgres) -----------------------------------------------


@pytest.fixture(scope="module")
def tx(database):
    @contextlib.contextmanager
    def _tx():
        with psycopg.connect(database["url"], row_factory=dict_row) as conn, conn.transaction():
            yield conn

    return _tx


def _worker(tx, cpus):
    wid = f"w-dev-{uuid.uuid4().hex[:6]}"
    with tx() as c:
        core.register_worker(c, wid, "dev", "arm64", "boot-1", agent_instance="a-1")
        core.mark_reconciled(c, wid, "boot-1", "a-1")
        core.report_images(c, wid, {"camoufox": "sha256:x"}, 2, cpus)
    return wid


@pytest.mark.db
def test_placement_and_the_create_form_respect_the_workers_cpus(admin, tx, database):
    with tx() as c:
        c.execute("UPDATE worker SET last_seen_at = now() - interval '1 hour'")
    small, big = _worker(tx, 8), _worker(tx, 16)
    with tx() as c:
        assert placement.max_cpu_count(c, "camoufox") == 16
        assert placement.choose_worker(c, "camoufox", "b", True, 12) == big
        assert placement.choose_worker(c, "camoufox", "b", True, 4) in (small, big)
        assert placement.choose_worker(c, "camoufox", "b", True, 20) is None
    cat = admin.get("/api/v1/device-catalog").json()
    assert cat["max_cores"]["camoufox"] == 16 and cat["pins"]["camoufox"] == ["cores", "gpu", "screen"]
    assert {k["id"] for k in cat["os"]["windows"]["kinds"]} == {"laptop", "office", "highend"}

    body = {"name": f"dev-{uuid.uuid4().hex[:6]}", "engine": "camoufox", "target_os": "windows", "locale": "en-US",
            "timezone": "America/New_York",
            "device": {"kind": "highend", "screen": {"width": 2560, "height": 1440}, "cores": 24, "gpu": "nvidia"}}
    r = admin.post("/api/v1/profiles", json=body)
    assert r.status_code == 400 and r.json()["error"]["code"] == "bad_device_cores", r.text
    body["device"]["cores"] = 16
    r = admin.post("/api/v1/profiles", json=body)
    assert r.status_code == 201, r.text
    assert r.json()["identity_request"]["device"] == {**body["device"], "os_version": None}
    # No device: a random one, within the fleet.
    r = admin.post("/api/v1/profiles", json={**body, "name": body["name"] + "-r", "device": None})
    dev = r.json()["identity_request"]["device"]
    assert D.normalize("camoufox", "windows", dev, max_cores=16) == dev
    with tx() as c:
        c.execute("UPDATE worker SET last_seen_at = now() - interval '1 hour' WHERE id IN (%s, %s)", (small, big))


def test_a_seed_whose_fonts_show_a_linux_name_is_drawn_again(monkeypatch):
    from profilehub.engines import fingerprint_chromium as F

    p = get_provider("fingerprint_chromium")
    shown = iter([["Noto Sans"], ["Loma", "WenQuanYi Zen Hei"], []])
    seen_seeds = []

    def fake_probe(identity):
        seen_seeds.append(identity.payload["persona"]["seed"])
        return next(shown)

    monkeypatch.setattr(F, "font_check_enabled", lambda target_os: target_os != "linux")
    monkeypatch.setattr(p, "_linux_fonts_shown", fake_probe)
    d = D.draw("fingerprint_chromium", "windows", "laptop", rng=Random(4))
    ident = p.generate_identity(IdentityRequest("windows", "vi-VN", "Asia/Ho_Chi_Minh", device=d, seed=4242))
    assert ident.payload["font_check"] == {"linux_font_names": [], "seed_draws": 3}
    assert seen_seeds[0] == 4242 and len(set(seen_seeds)) == 3  # the asked seed first, then fresh ones
    assert ident.payload["persona"]["seed"] == seen_seeds[-1] and D.mismatch(d, ident) is None
    p.validate_identity(ident)
    # Never an identity whose fonts give the host away: after MAX_SEED_DRAWS, refuse.
    monkeypatch.setattr(p, "_linux_fonts_shown", lambda identity: ["Noto Sans"])
    with pytest.raises(Exception, match="Linux font name"):
        p.generate_identity(IdentityRequest("windows", "vi-VN", "Asia/Ho_Chi_Minh", device=d))
    # Linux personas and machines without the browser skip the check.
    monkeypatch.setattr(F, "font_check_enabled", lambda target_os: False)
    assert "font_check" not in p.generate_identity(IdentityRequest("linux", "vi-VN", "UTC")).payload
