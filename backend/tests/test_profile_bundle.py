from __future__ import annotations

import hashlib
import io
import json
import tarfile
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from profilehub import db, engines
from profilehub.agent.restore import open_verified, plan_restore, staged_restore
from profilehub.config import load_settings
from profilehub.coordinator import core, initial, pipeline
from profilehub.coordinator.client import DbCoordinator
from profilehub.coordinator.identity import load_identity, store_identity
from profilehub.coordinator.store import LocalObjectStore, Quarantine
from profilehub.engines.contract import IdentityRequest
from profilehub.runtime import portable, snapshot
from profilehub.services import profile_bundle, profiles, proxies
from profilehub.services.common import Ctx, ServiceError, set_master_key


def _make_full_tar(tmp_path: Path, *, engine: str, profile_id: UUID, runtime_id: UUID, checksum: str, build_id: str) -> bytes:
    prof_dir = tmp_path / "src_prof"
    (prof_dir / "Default" / "Local Storage" / "leveldb").mkdir(parents=True, exist_ok=True)
    (prof_dir / "Default" / "Preferences").write_text('{"profile":{"name":"Demo"}}', encoding="utf-8")
    (prof_dir / "Default" / "Local Storage" / "leveldb" / "000001.log").write_bytes(b"ls-data-123")
    (prof_dir / portable.FILE).write_text(
        json.dumps(
            {
                "format": portable.FORMAT,
                "machine": "win-source-pc",
                "saved_at": 1765000000.0,
                "cookies": [
                    {
                        "name": "session_id",
                        "value": "abc123",
                        "domain": ".example.com",
                        "path": "/",
                        "expires": -1,
                        "httpOnly": True,
                        "secure": True,
                        "sameSite": "Lax",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    receipt = {
        "receipt_version": 1,
        "clean": True,
        "reason": "requested",
        "closed_at": 1765000000.0,
        "runtime_id": str(runtime_id),
        "profile_id": str(profile_id),
        "fencing_token": 1,
        "engine": engine,
        "build": build_id,
        "identity_checksum": checksum,
        "boot_id": "boot-src",
    }
    (prof_dir / snapshot.CLEAN_MARKER).write_text(json.dumps(receipt), encoding="utf-8")
    out = io.BytesIO()
    snapshot.pack(engine, prof_dir, out)
    return out.getvalue()


def test_export_and_import_bundle_roundtrip(tmp_path: Path) -> None:
    settings = load_settings()
    db.init_pool(settings.database_url)
    master_key = settings.master_key()
    set_master_key(master_key)
    store = LocalObjectStore(tmp_path / "obj")
    qdir = tmp_path / "quarantine"
    ctx = Ctx(
        operator_id=UUID("7be2962b-9bf8-4339-a4f9-b854987820b8"),
        workspace_id=UUID("7fcb9259-5b99-4c9c-ab30-3e8e5ee21654"),
        role="admin",
        name="Sabo",
    )
    tag = uuid4().hex[:8]
    px_port = 20000 + (uuid4().int % 30000)
    seed = 1_000_000 + (uuid4().int % 80_000_000)
    provider = engines.get_provider("chromaphore_chromium")
    ident = provider.generate_identity(
        IdentityRequest(target_os="windows", locale="ko-KR", timezone="Asia/Seoul", seed=seed)
    )

    created_ids: list[UUID] = []
    proxy_ids: list[UUID] = []
    try:
        with db.tx() as conn:
            px = proxies.create(
                conn,
                ctx,
                {"text": f"socks5://u1:p1@198.51.100.240:{px_port}", "label": f"__bundle_px_{tag}__", "expected_country": "KR"},
            )
            proxy_ids.append(UUID(str(px["id"])))
            created = profiles.create(
                conn,
                ctx,
                {
                    "name": f"__bundle_src_{tag}__",
                    "engine": "chromaphore_chromium",
                    "runtime_mode": "desktop",
                    "home_worker_id": "win-sabo",
                    "target_os": "windows",
                    "proxy_id": px["id"],
                    "locale": "ko-KR",
                    "timezone": "Asia/Seoul",
                    "note": "keep this note",
                },
                allow_experimental=True,
            )
            src_pid = UUID(str(created["id"]))
            created_ids.append(src_pid)
            store_identity(conn, src_pid, 1, ident.canonical(), reason="create", created_by=ctx.operator_id)
            op_r0, _ = core.begin_maintenance(conn, src_pid, "initial")

        initial.commit_r0(db.tx, store, qdir, master_key, src_pid, op_r0)

        with db.tx() as conn:
            op_imp, _ = core.begin_maintenance(conn, src_pid, "import")
            build_id = conn.execute("SELECT engine_build_id FROM browser_profile WHERE id = %s", (src_pid,)).fetchone()[
                "engine_build_id"
            ]
            full_tar = _make_full_tar(
                tmp_path,
                engine="chromaphore_chromium",
                profile_id=src_pid,
                runtime_id=UUID("11111111-1111-1111-1111-111111111111"),
                checksum=ident.checksum,
                build_id=build_id,
            )
        pipeline.export_and_commit(
            DbCoordinator(db.tx),
            store,
            Quarantine(qdir),
            master_key=master_key,
            workspace_id=ctx.workspace_id,
            profile_id=src_pid,
            operation_id=op_imp,
            plaintext=full_tar,
            fmt=provider.build.snapshot_format,
            engine="chromaphore_chromium",
            engine_build_id=build_id,
            identity_version=1,
        )

        # Export encrypted bundle with proxy
        with db.tx() as conn:
            bundle_bytes, filename, meta = profile_bundle.export_bundle(
                conn, ctx, src_pid, store, include_proxy=True, passphrase="secret-passphrase"
            )
        assert filename.endswith(".phprofile")
        assert meta["encrypted"] is True
        assert meta["proxy_included"] is True
        assert meta["session"]["cookie_count"] == 1

        # Wrong passphrase must fail
        with pytest.raises(ServiceError) as bad_exc:
            profile_bundle.import_bundle(
                db.tx, ctx, bundle_bytes, store, qdir, master_key, passphrase="wrong", name=f"__bundle_dst_{tag}__"
            )
        assert bad_exc.value.code == "bad_passphrase"

        # Import directly on the same server WITHOUT retiring src_pid's identity
        imported = profile_bundle.import_bundle(
            db.tx,
            ctx,
            bundle_bytes,
            store,
            qdir,
            master_key,
            passphrase="secret-passphrase",
            name=f"__bundle_dst_{tag}__",
            home_worker_id="win-sabo",
            import_proxy=True,
        )
        dst_pid = UUID(str(imported["profile"]["id"]))
        created_ids.append(dst_pid)
        assert imported["session_imported"] is True
        assert imported["profile"]["state"] == "ready"
        assert imported["profile"]["head_rev"] == 1
        assert imported["profile"]["note"] == "keep this note"
        # Shared fingerprint + proxy held by src_pid both emit warnings cleanly without failing import
        assert imported["proxy_imported"] is False
        assert len(imported["warnings"]) == 2

        # Verify identity checksum matches and staged_restore unpacks the imported session cleanly
        with db.tx() as conn:
            _, dst_checksum, dst_ver = load_identity(conn, dst_pid)
            assert dst_ver == 1
            assert dst_checksum == ident.checksum
            plan = plan_restore(conn, dst_pid)

        restore_dir = tmp_path / "restored_dst"
        out = staged_restore(
            plan,
            fetch=lambda s: open_verified(
                store.get(s["object_key"]),
                s,
                master_key=master_key,
                workspace_id=ctx.workspace_id,
                profile_id=dst_pid,
                identity_version=1,
            ),
            prepare_empty=lambda: restore_dir.mkdir(parents=True, exist_ok=True),
            unpack=lambda tar: snapshot.unpack("chromaphore_chromium", restore_dir, io.BytesIO(tar)),
            discard=lambda: None,
            expect_identity=dst_checksum,
        )
        assert out["head"] == 1
        assert (restore_dir / "Default" / "Local Storage" / "leveldb" / "000001.log").read_bytes() == b"ls-data-123"
        cookies_doc = json.loads((restore_dir / portable.FILE).read_text(encoding="utf-8"))
        assert cookies_doc["machine"] == "__imported__"
        assert cookies_doc["cookies"][0]["name"] == "session_id"
    finally:
        with db.tx() as conn:
            for pid in created_ids:
                conn.execute("UPDATE browser_profile SET deleted_at = now(), proxy_id = NULL WHERE id = %s", (pid,))
            for xid in proxy_ids:
                conn.execute("UPDATE proxy SET deleted_at = now() WHERE id = %s", (xid,))
