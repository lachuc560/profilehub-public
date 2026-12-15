"""Engine provider contract tests that need no browser (both engines)."""

from __future__ import annotations

import io
import json
import os
import tarfile
from pathlib import Path

import pytest

from profilehub.engines import get_provider
from profilehub.engines.camoufox import CamoufoxProvider
from profilehub.engines.contract import (
    Capability,
    CapabilityNotSupported,
    Geolocation,
    Identity,
    IdentityDrift,
    IdentityInvalid,
    IdentityRequest,
    IncompatibleWorker,
    ProxyConfig,
    WorkerClass,
    require,
)
from profilehub.engines.fingerprint_chromium import FingerprintChromiumProvider
from profilehub.runtime import snapshot
from profilehub.runtime.runner import CLEAN_MARKER

GEO = Geolocation(40.7128, -74.006, 50.0)


def camoufox_identity(**payload_changes) -> Identity:
    config = {
        "navigator.userAgent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:156.0) Gecko/20100101 Firefox/156.0",
        "navigator.platform": "Win32",
        "timezone": "America/New_York",
        "geolocation:latitude": GEO.latitude,
        "geolocation:longitude": GEO.longitude,
        "geolocation:accuracy": GEO.accuracy,
        "fonts": ["Arial"],
    }
    payload = {"fpgen": {"navigator": {"platform": "Win32"}}, "camou_config": config,
               "firefox_prefs": {"webgl.enable-webgl2": True}}
    for key, value in payload_changes.items():
        payload[key] = value
    return Identity("camoufox", CamoufoxProvider.build.id, 1, "windows", "en-US", "America/New_York", GEO, payload)


# --- contract ------------------------------------------------------------------


def test_identity_round_trip_and_checksum_is_stable():
    ident = camoufox_identity()
    again = Identity.from_canonical(json.loads(json.dumps(ident.canonical())))
    assert again == ident and again.checksum == ident.checksum


def test_incomplete_identity_record_is_invalid():
    data = camoufox_identity().canonical()
    data.pop("payload")
    with pytest.raises(IdentityInvalid):
        Identity.from_canonical(data)
    with pytest.raises(IdentityInvalid):
        Identity.from_canonical({**camoufox_identity().canonical(), "engine": "netscape"})


def test_proxy_repr_never_shows_the_password():
    p = ProxyConfig("socks5", "203.0.113.5", 1080, "u", "TopSecret!")
    assert "TopSecret" not in repr(p) and "TopSecret" not in p.display
    assert p.url() == "socks5://u:TopSecret%21@203.0.113.5:1080"


def test_unsupported_capability_raises_instead_of_pretending():
    with pytest.raises(CapabilityNotSupported):
        require(FingerprintChromiumProvider(), Capability.TARGET_OS_FONTS)
    require(CamoufoxProvider(), Capability.TARGET_OS_FONTS)


def test_get_provider_rejects_unknown_engine():
    with pytest.raises(ValueError):
        get_provider("netscape")


# --- camoufox ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"camou_config": {"navigator.platform": "Win32", "timezone": "America/New_York"}}, "userAgent"),
        ({"fpgen": {}}, "fpgen"),
        ({"firefox_prefs": []}, "firefox_prefs"),
    ],
)
def test_camoufox_damaged_identity_is_refused(change, message):
    with pytest.raises(IdentityInvalid, match=message):
        CamoufoxProvider().validate_identity(camoufox_identity(**change))


def test_camoufox_per_launch_keys_are_refused():
    ident = camoufox_identity()
    ident.payload["camou_config"]["webrtc:ipv4"] = "198.51.100.1"
    with pytest.raises(IdentityInvalid, match="per-launch"):
        CamoufoxProvider().validate_identity(ident)


def test_camoufox_timezone_and_geolocation_must_match_identity():
    ident = camoufox_identity()
    ident.payload["camou_config"]["timezone"] = "Asia/Tokyo"
    with pytest.raises(IdentityInvalid, match="timezone"):
        CamoufoxProvider().validate_identity(ident)
    ident = camoufox_identity()
    ident.payload["camou_config"]["geolocation:latitude"] = 1.0
    with pytest.raises(IdentityInvalid, match="geolocation"):
        CamoufoxProvider().validate_identity(ident)


def _fake_options(config: dict, prefs: dict):
    def fake(self, **kwargs):
        blob = json.dumps(config)
        return {"env": {"CAMOU_CONFIG_1": blob[:10], "CAMOU_CONFIG_2": blob[10:]}, "firefox_user_prefs": prefs}

    return fake


def test_camoufox_launch_refuses_config_drift(monkeypatch, tmp_path):
    ident = camoufox_identity()
    drifted = {**ident.payload["camou_config"], "navigator.maxTouchPoints": 10}
    monkeypatch.setattr(CamoufoxProvider, "_options", _fake_options(drifted, ident.payload["firefox_prefs"]))
    with pytest.raises(IdentityDrift, match="maxTouchPoints"):
        CamoufoxProvider().launch_options(ident, tmp_path, None, ":99")


def test_camoufox_launch_refuses_pref_drift(monkeypatch, tmp_path):
    ident = camoufox_identity()
    monkeypatch.setattr(CamoufoxProvider, "_options",
                        _fake_options(ident.payload["camou_config"], {"webgl.enable-webgl2": False}))
    with pytest.raises(IdentityDrift, match="webgl.enable-webgl2"):
        CamoufoxProvider().launch_options(ident, tmp_path, None, ":99")


def test_camoufox_launch_accepts_exact_match(monkeypatch, tmp_path):
    ident = camoufox_identity()
    monkeypatch.setattr(CamoufoxProvider, "_options",
                        _fake_options({**ident.payload["camou_config"], "addons": ["/x"]}, ident.payload["firefox_prefs"]))
    provider = CamoufoxProvider()
    provider.launch_options(ident, tmp_path, ProxyConfig("http", "203.0.113.1", 3128, "u", "pw"), ":99")
    assert provider.last_launch["proxy"] == "http://u:***@203.0.113.1:3128"
    assert provider.last_launch["identity_checksum"] == ident.checksum


def test_camoufox_browser_env_is_an_allow_list(monkeypatch):
    from profilehub.engines import camoufox

    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "nope")
    monkeypatch.setenv("HOME", "/run/ph/home")
    env = camoufox._browser_env(":99")
    assert env["DISPLAY"] == ":99" and env["HOME"] == "/run/ph/home"
    assert "AWS_SECRET_ACCESS_KEY" not in env


def test_camoufox_worker_compat():
    p = CamoufoxProvider()
    assert p.check_compat(camoufox_identity(), WorkerClass("x86-sg", "amd64")).level == "ok"
    assert p.check_compat(camoufox_identity(), WorkerClass("mac-dev", "arm64")).level == "warn"
    with pytest.raises(IncompatibleWorker):
        p.check_compat(camoufox_identity(), WorkerClass("odd", "riscv64"))


# --- fingerprint-chromium -------------------------------------------------------


def chromium_identity(seed=12345, **request) -> Identity:
    req = IdentityRequest("windows", "en-US", "America/New_York", GEO, brand="Chrome", seed=seed)
    return FingerprintChromiumProvider().generate_identity(req)


def test_chromium_identity_is_reproducible_from_its_seed():
    a, b = chromium_identity(), chromium_identity()
    assert a == b and a.payload["persona"]["seed"] == 12345
    assert a.payload["screen"] == b.payload["screen"]


def test_chromium_damaged_persona_is_refused_not_regenerated():
    ident = chromium_identity()
    ident.payload["persona"]["seed"] = -1
    with pytest.raises(IdentityInvalid):
        FingerprintChromiumProvider().validate_identity(ident)
    ident = chromium_identity()
    ident.payload["persona"]["extra"] = 1
    with pytest.raises(IdentityInvalid, match="unknown persona fields"):
        FingerprintChromiumProvider().validate_identity(ident)


def test_chromium_persona_must_match_identity_fields():
    ident = chromium_identity()
    ident.payload["persona"]["timezone"] = "Asia/Tokyo"
    with pytest.raises(IdentityInvalid, match="timezone"):
        FingerprintChromiumProvider().validate_identity(ident)


def test_chromium_worker_compat():
    p = FingerprintChromiumProvider()
    result = p.check_compat(chromium_identity(), WorkerClass("x86-sg", "amd64"))
    assert result.level == "warn" and "fonts" in result.reasons[0]
    with pytest.raises(IncompatibleWorker, match="arm64"):
        p.check_compat(chromium_identity(), WorkerClass("mac-dev", "arm64"))


def test_chromium_launch_uses_the_stored_persona(tmp_path):
    ident = chromium_identity()
    engine = FingerprintChromiumProvider().engine_for(ident, tmp_path, ProxyConfig("socks5", "h", 1080, "u", "p"), ":99")
    assert engine._persona.seed == 12345 and engine.geoip is False
    assert engine._geolocation == GEO.as_dict()
    from profilehub.vendor.foxprofile.chrome_engine.engine import build_args

    assert "--password-store=basic" in build_args(engine._persona)


# --- snapshots -------------------------------------------------------------------


def _profile(tmp_path: Path, engine: str, marker: bool = True) -> Path:
    d = tmp_path / "profile"
    (d / "cache2").mkdir(parents=True)
    (d / "cache2" / "blob").write_bytes(b"x" * 10)
    (d / "cookies.sqlite").write_bytes(b"cookies")
    (d / "Default" / "Cache").mkdir(parents=True)
    (d / "Default" / "Cache" / "data").write_bytes(b"y")
    (d / "Default" / "Cookies").write_bytes(b"chromium cookies")
    (d / "SingletonCookie").write_bytes(b"z")
    if marker:
        (d / CLEAN_MARKER).write_text(json.dumps({"engine": engine, "build": get_provider(engine).build.id,
                                                  "clean": True}))
    return d


def test_pack_requires_a_clean_close_marker(tmp_path):
    d = _profile(tmp_path, "camoufox", marker=False)
    with pytest.raises(snapshot.SnapshotError, match="clean-close marker"):
        snapshot.pack("camoufox", d, io.BytesIO())


def test_pack_refuses_lock_files(tmp_path):
    d = _profile(tmp_path, "camoufox")
    os.symlink("127.0.0.1:+4242", d / "lock")  # Firefox's dangling lock symlink
    with pytest.raises(snapshot.SnapshotError, match="lock"):
        snapshot.pack("camoufox", d, io.BytesIO())


def test_pack_excludes_caches_and_round_trips(tmp_path):
    d = _profile(tmp_path, "fingerprint_chromium")
    (d / "SingletonCookie").unlink()
    buf = io.BytesIO()
    manifest = snapshot.pack("fingerprint_chromium", d, buf)
    with tarfile.open(fileobj=io.BytesIO(buf.getvalue())) as tar:
        names = tar.getnames()
    assert "Default/Cookies" in names and "cookies.sqlite" in names
    assert not any(n.startswith("Default/Cache") for n in names)
    assert CLEAN_MARKER not in names
    target = tmp_path / "restored"
    back = snapshot.unpack("fingerprint_chromium", target, io.BytesIO(buf.getvalue()))
    assert back["content_sha256"] == manifest["content_sha256"]
    assert (target / "Default" / "Cookies").read_bytes() == b"chromium cookies"
    assert oct((target / "Default" / "Cookies").stat().st_mode & 0o777) == "0o600"


def test_unpack_refuses_another_engine_and_a_used_target(tmp_path):
    d = _profile(tmp_path, "camoufox")
    buf = io.BytesIO()
    snapshot.pack("camoufox", d, buf)
    with pytest.raises(snapshot.SnapshotError, match="runtime is fingerprint_chromium"):
        snapshot.unpack("fingerprint_chromium", tmp_path / "x", io.BytesIO(buf.getvalue()))
    used = tmp_path / "used"
    used.mkdir()
    (used / "a").write_text("1")
    with pytest.raises(snapshot.SnapshotError, match="not empty"):
        snapshot.unpack("camoufox", used, io.BytesIO(buf.getvalue()))


def test_unpack_refuses_path_traversal(tmp_path):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        data = b"evil"
        info = tarfile.TarInfo("../escape")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    with pytest.raises(Exception):  # noqa: B017 - tarfile's data filter error type varies
        snapshot.unpack("camoufox", tmp_path / "t", io.BytesIO(buf.getvalue()))
    assert not (tmp_path / "escape").exists()


def test_webrtc_policy_lands_in_the_profile_preferences(tmp_path):
    """fingerprint-chromium ignores `--force-webrtc-ip-handling-policy`; the only place
    the policy sticks is Default/Preferences. Measured 04/11/2026: without it a proxied
    launch still sent STUN out and CreepJS/browserleaks read the machine's real IP."""
    import json

    from profilehub.vendor.foxprofile.chrome_engine.engine import (
        WEBRTC_POLICY_DIRECT,
        WEBRTC_POLICY_PROXY,
        set_webrtc_policy,
    )

    primary = tmp_path / "Default" / "Preferences"
    primary.parent.mkdir(parents=True)
    primary.write_text(json.dumps({"some": "setting"}), encoding="utf-8")

    set_webrtc_policy(tmp_path, WEBRTC_POLICY_PROXY)
    prefs = json.loads(primary.read_text())
    assert prefs["webrtc"]["ip_handling_policy"] == "disable_non_proxied_udp"
    assert prefs["some"] == "setting"  # never drops the rest of the file

    set_webrtc_policy(tmp_path, WEBRTC_POLICY_DIRECT)
    assert json.loads(primary.read_text())["webrtc"]["ip_handling_policy"] == "default_public_interface_only"


def test_a_launch_sets_the_webrtc_policy_for_its_proxy():
    """engine_for must pick the policy from the proxy, not from a default."""
    import inspect

    from profilehub.engines import fingerprint_chromium as engine_module

    source = inspect.getsource(engine_module.FingerprintChromiumProvider.engine_for)
    assert "set_webrtc_policy" in source
    assert "WEBRTC_POLICY_PROXY if proxy else WEBRTC_POLICY_DIRECT" in source
