from __future__ import annotations

import json
from uuid import UUID

import pytest

from profilehub import db, engines
from profilehub.config import load_settings
from profilehub.coordinator.identity import load_identity, store_identity
from profilehub.engines.contract import Identity, IdentityRequest
from profilehub.engines.location import patch_identity_location
from profilehub.runtime.runner import Runner
from profilehub.services import profiles, proxies
from profilehub.services.common import Ctx


@pytest.mark.parametrize(
    "engine_id",
    [
        "aliasmode_chromium",
        "shardx_chromium",
        "chromaphore_chromium",
        "aliasmode_firefox",
        "fingerprint_chromium",
    ],
)
def test_patch_identity_location_validates_all_engines(engine_id: str) -> None:
    provider = engines.get_provider(engine_id)
    req = IdentityRequest(
        target_os="windows",
        locale="vi-VN",
        timezone="Asia/Ho_Chi_Minh",
        seed=20261205,
        device={"screen": {"width": 1920, "height": 1080}, "cores": 8},
    )
    ident = provider.generate_identity(req)
    patched = patch_identity_location(
        engine_id, ident.canonical(), timezone="Asia/Seoul", locale="ko-KR"
    )
    new_ident = Identity.from_canonical(patched)
    provider.validate_identity(new_ident)
    assert new_ident.timezone == "Asia/Seoul"
    assert new_ident.locale == "ko-KR"


def test_update_location_persists_and_keeps_valid_checksum(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PH_DEPLOYMENT", "dev")
    settings = load_settings()
    db.init_pool(settings.database_url)
    ctx = Ctx(
        operator_id=UUID("7be2962b-9bf8-4339-a4f9-b854987820b8"),
        workspace_id=UUID("7fcb9259-5b99-4c9c-ab30-3e8e5ee21654"),
        role="admin",
        name="Sabo",
    )
    provider = engines.get_provider("chromaphore_chromium")
    ident = provider.generate_identity(
        IdentityRequest(target_os="windows", locale="vi-VN", timezone="Asia/Ho_Chi_Minh", seed=998877)
    )
    original_checksum = ident.checksum
    with pytest.raises(RuntimeError, match="rollback_test_tx"), db.tx() as conn:
        created = profiles.create(
            conn,
            ctx,
            {
                "name": "__test_loc_edit__",
                "engine": "chromaphore_chromium",
                "runtime_mode": "desktop",
                "home_worker_id": "win-sabo",
                "target_os": "windows",
                "allow_direct_egress": True,
                "locale": "vi-VN",
                "timezone": "Asia/Ho_Chi_Minh",
            },
            allow_experimental=True,
        )
        pid = UUID(str(created["id"]))
        store_identity(conn, pid, 1, ident.canonical(), reason="create", created_by=ctx.operator_id)

        updated = profiles.update_location(conn, ctx, pid, {"timezone": "Asia/Tokyo", "locale": "ja-JP"})
        assert updated["identity_request"]["timezone"] == "Asia/Tokyo"
        assert updated["identity_request"]["locale"] == "ja-JP"

        loaded, checksum, version = load_identity(conn, pid)
        assert version == 1
        assert checksum == original_checksum

        runner = Runner(
            {
                "identity": loaded,
                "location_override": {"timezone": "Asia/Tokyo", "locale": "ja-JP"},
                "mode": "unmanaged_spike",
            }
        )
        assert runner.identity.checksum == original_checksum
        assert runner.launch_identity.timezone == "Asia/Tokyo"
        assert runner.launch_identity.locale == "ja-JP"
        provider.validate_identity(runner.launch_identity)

        # Clean up test row inside rollback
        raise RuntimeError("rollback_test_tx")


def test_attach_proxy_auto_syncs_timezone_and_locale() -> None:
    settings = load_settings()
    db.init_pool(settings.database_url)
    ctx = Ctx(
        operator_id=UUID("7be2962b-9bf8-4339-a4f9-b854987820b8"),
        workspace_id=UUID("7fcb9259-5b99-4c9c-ab30-3e8e5ee21654"),
        role="admin",
        name="Sabo",
    )
    provider = engines.get_provider("chromaphore_chromium")
    ident = provider.generate_identity(
        IdentityRequest(target_os="windows", locale="vi-VN", timezone="Asia/Ho_Chi_Minh", seed=887766)
    )
    original_checksum = ident.checksum
    with pytest.raises(RuntimeError, match="rollback_test_tx"), db.tx() as conn:
        created = profiles.create(
            conn,
            ctx,
            {
                "name": "__test_auto_geo__",
                "engine": "chromaphore_chromium",
                "runtime_mode": "desktop",
                "home_worker_id": "win-sabo",
                "target_os": "windows",
                "allow_direct_egress": False,
                "locale": "vi-VN",
                "timezone": "Asia/Ho_Chi_Minh",
            },
            allow_experimental=True,
        )
        pid = UUID(str(created["id"]))
        store_identity(conn, pid, 1, ident.canonical(), reason="create", created_by=ctx.operator_id)

        # 1. Checked proxy (KR / Asia/Seoul) -> auto-updates timezone & locale, keeps identity_version immutable
        px_kr = proxies.create(conn, ctx, {"text": "socks5://198.51.100.201:1080", "label": "__test_kr__"})
        conn.execute(
            """INSERT INTO proxy_check (proxy_id, via, ok, country, timezone)
               VALUES (%s, 'manual', true, 'KR', 'Asia/Seoul')""",
            (px_kr["id"],),
        )
        after_kr = proxies.replace_for_profile(conn, ctx, pid, {"proxy_id": px_kr["id"]})
        assert after_kr["identity_request"]["timezone"] == "Asia/Seoul"
        assert after_kr["identity_request"]["locale"] == "ko-KR"
        _, checksum_after, version_after = load_identity(conn, pid)
        assert version_after == 1
        assert checksum_after == original_checksum

        # 2. Unchecked proxy with expected_country='JP' -> falls back to Asia/Tokyo & ja-JP
        px_jp = proxies.create(
            conn, ctx, {"text": "socks5://198.51.100.202:1080", "label": "__test_jp__", "expected_country": "JP"}
        )
        after_jp = proxies.replace_for_profile(conn, ctx, pid, {"proxy_id": px_jp["id"]})
        assert after_jp["identity_request"]["timezone"] == "Asia/Tokyo"
        assert after_jp["identity_request"]["locale"] == "ja-JP"

        # 3. Unchecked proxy without expected_country -> leaves location unchanged
        px_unknown = proxies.create(conn, ctx, {"text": "socks5://198.51.100.203:1080", "label": "__test_unknown__"})
        after_unknown = proxies.replace_for_profile(conn, ctx, pid, {"proxy_id": px_unknown["id"]})
        assert after_unknown["identity_request"]["timezone"] == "Asia/Tokyo"
        assert after_unknown["identity_request"]["locale"] == "ja-JP"

        raise RuntimeError("rollback_test_tx")


def test_sync_chromium_locale_prefs_overwrites_stale_language_preserving_other_keys(tmp_path) -> None:
    from profilehub.engines.location import sync_chromium_locale_prefs

    prefs_path = tmp_path / "Default" / "Preferences"
    prefs_path.parent.mkdir(parents=True, exist_ok=True)
    prefs_path.write_text(
        json.dumps(
            {
                "webrtc": {"ip_handling_policy": "disable_non_proxied_udp"},
                "intl": {"accept_languages": "es-419,es", "selected_languages": "es-419,es"},
                "spellcheck": {"dictionaries": ["es"], "dictionary": ""},
            }
        ),
        encoding="utf-8",
    )

    sync_chromium_locale_prefs(tmp_path, "ko-KR")
    updated = json.loads(prefs_path.read_text(encoding="utf-8"))
    assert updated["webrtc"]["ip_handling_policy"] == "disable_non_proxied_udp"
    assert updated["intl"]["accept_languages"] == "ko-KR,ko"
    assert updated["intl"]["selected_languages"] == "ko-KR,ko"
    assert updated["spellcheck"]["dictionaries"] == ["ko"]
