"""Admin CLI: migrations, engine builds, the first admin, and DEV fixtures.

    python -m profilehub.cli migrate
    python -m profilehub.cli sync-engine-builds
    python -m profilehub.cli create-admin --email a@example.test --name "Admin"   (password from a prompt
                                                                                   or --password-file, mode 0600)
    python -m profilehub.cli seed-fixtures --profiles 3000     (DEV only; rows are marked fixture=true)
    python -m profilehub.cli audit-grant-history               (read-only V6-01 audit after migration 0006)
    python -m profilehub.cli create-worker-token --worker-id w-1 --out ~/.secrets/ph-worker-w-1.token
    python -m profilehub.cli create-worker-token --worker-id mac-an --owner-email an@x.vn --out …   (desktop agent)
                                                               (ADR-005; written mode 0600, never printed)
    python -m profilehub.cli revoke-worker-tokens --worker-id w-1
"""

from __future__ import annotations

import argparse
import getpass
import os
import random
import stat
import sys
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from . import db
from .config import load_settings
from .coordinator import core
from .engines import builds
from .services import operators
from .services.common import Ctx, audit, set_master_key, store_secret


# Engines new account profiles may not use (profiles that have them keep opening):
# every engine whose role is not "profiles" (engines.ENGINE_ROLES).
PAUSED_FOR_NEW: dict[str, str] = {
    "camoufox": "Dành cho scraping, không dùng cho profile tài khoản: mỗi lần mở là một máy mới, và hình WebGL "
                "giống nhau giữa các profile trên cùng máy chạy (đo 10/10/2026). Profile Camoufox đã có vẫn mở được.",
}
_DEFAULT_NOTE = "Chưa có kết quả gate trên worker x86_64 production."
# Profiles pinned to a retired build do not open on the new image (no silent
# migration, V4-04): moving them needs an identity migration that also re-seals
# their saved data under the new identity version. Not built yet; needed before
# the first engine upgrade once real accounts exist.
_RETIRED_NOTE = ("Bản cũ, không dùng cho profile mới. Profile đã ghim bản này chưa mở được trên image mới "
                 "cho tới khi có chức năng chuyển đổi identity.")


def sync_engine_builds(conn: psycopg.Connection, paused: dict[str, str] | None = None,
                       engines: tuple[str, ...] | None = None) -> list[str]:
    """Register the pinned builds and apply the pause list (PAUSED_FOR_NEW by
    default; the engine test harnesses pass {} to exercise both engines).

    `engines` narrows the sync to engines an older schema knows about: the upgrade
    tests build a legacy database whose CHECK constraint predates a newer engine, so
    inserting every build there would be rejected before the upgrade has run."""
    paused = PAUSED_FOR_NEW if paused is None else paused
    ids = []
    for build in builds().values():
        if engines is not None and build.engine not in engines:
            continue
        conn.execute(
            """INSERT INTO engine_build (id, engine, browser_version, archive_sha256, adapter_version,
                                         config_schema_version, snapshot_format, readiness, notes)
               VALUES (%s, %s, %s, %s, %s, %s, %s, 'experimental', %s)
               ON CONFLICT (id) DO NOTHING""",
            (build.id, build.engine, build.browser_version, Jsonb(build.archive_sha256), build.adapter_version,
             build.config_schema_version, build.snapshot_format,
             _DEFAULT_NOTE),
        )
        note = paused.get(build.engine)
        conn.execute("UPDATE engine_build SET enabled_for_new = %s, notes = %s WHERE id = %s",
                     (note is None, note or _DEFAULT_NOTE, build.id))
        ids.append(build.id)
    # Builds the code no longer pins (an engine upgrade): never for new profiles.
    conn.execute("UPDATE engine_build SET enabled_for_new = false, notes = %s WHERE NOT (id = ANY(%s))",
                 (_RETIRED_NOTE, ids))
    return ids


def ensure_workspace(conn: psycopg.Connection, name: str = "ProfileHub") -> dict:
    row = conn.execute("SELECT * FROM workspace ORDER BY created_at LIMIT 1").fetchone()
    if row is None:
        row = conn.execute("INSERT INTO workspace (name) VALUES (%s) RETURNING *", (name,)).fetchone()
    return row


def _read_password(path: str | None) -> str:
    if path:
        p = Path(path).expanduser()
        if p.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise SystemExit(f"{p} must be mode 0600")
        return p.read_text(encoding="utf-8").strip()
    first = getpass.getpass("Password: ")
    if getpass.getpass("Repeat: ") != first:
        raise SystemExit("passwords differ")
    return first


FIXTURE_TAGS = ["fixture", "facebook", "tiktok", "shopee", "warm-up", "vip", "test"]
FIXTURE_STATES = [("ready", 70), ("maintenance", 6), ("running", 8), ("recovery_required", 3),
                  ("starting", 2), ("closing", 2), ("binding_conflict", 1)]


def seed_fixtures(conn: psycopg.Connection, count: int) -> None:
    """Synthetic rows to exercise the UI at scale. Every row is fixture=true and
    the UI labels it; states are made up and do not come from any runtime."""
    ws = ensure_workspace(conn)
    ctx = Ctx(None, ws["id"], "system", actor_kind="cli")
    rnd = random.Random(20261009)
    groups = []
    for name in ("Fixture · Nhóm A", "Fixture · Nhóm B", "Fixture · Nhóm C", "Fixture · VN shop"):
        g = conn.execute("""INSERT INTO profile_group (workspace_id, name) VALUES (%s, %s)
                            ON CONFLICT DO NOTHING RETURNING id""", (ws["id"], name)).fetchone()
        if g:
            groups.append(g["id"])
    staff = [r["id"] for r in conn.execute("SELECT id FROM operator WHERE workspace_id = %s", (ws["id"],)).fetchall()]
    build_ids = {r["engine"]: r["id"] for r in conn.execute("SELECT engine, id FROM engine_build").fetchall()}
    states = [s for s, w in FIXTURE_STATES for _ in range(w)]
    for i in range(1, count + 1):
        engine = "camoufox" if rnd.random() < 0.7 else "fingerprint_chromium"
        proxy_id = None
        if rnd.random() < 0.85:
            # TEST-NET-3 addresses (RFC 5737): never routable, never a real proxy.
            host = f"203.0.113.{(i % 250) + 1}"
            port = 10000 + i
            secret = store_secret(conn, ws["id"], "proxy_password", f"fixture-{rnd.getrandbits(48):x}")
            proxy_id = conn.execute(
                """INSERT INTO proxy (workspace_id, label, protocol, host, port, username, password_secret_id,
                                      exit_policy, expected_country, fixture)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, true) RETURNING id""",
                (ws["id"], f"fx-proxy-{i:04d}", rnd.choice(["http", "socks5"]), host, port, f"user{i}", secret,
                 rnd.choice(["static_ip", "country"]), rnd.choice(["VN", "US", "SG"])),
            ).fetchone()["id"]
        state = rnd.choice(states)
        initialized = state != "maintenance"
        target_os = rnd.choice(["windows", "windows", "macos", "linux"])
        request = {"target_os": target_os, "locale": rnd.choice(["vi-VN", "en-US"]),
                   "timezone": rnd.choice(["Asia/Ho_Chi_Minh", "America/New_York", "Asia/Singapore"]),
                   "geolocation": None}
        conn.execute(
            """INSERT INTO browser_profile (workspace_id, name, group_id, tags, note, assignee_id, engine,
                   engine_build_id, target_os, identity_request, proxy_id, lifecycle_state, pending_operation,
                   state_reason, head_session_rev, last_commit_at, engine_locked_at, fixture, updated_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                       CASE WHEN %s THEN now() - make_interval(mins => %s) END,
                       CASE WHEN %s THEN now() - interval '30 days' END, true,
                       now() - make_interval(mins => %s))""",
            (ws["id"], f"fx-{engine[:3]}-{i:04d}", rnd.choice(groups) if groups and rnd.random() < 0.9 else None,
             sorted({"fixture", *rnd.sample(FIXTURE_TAGS[1:], rnd.randint(0, 2))}), "Dữ liệu mẫu (fixture).",
             rnd.choice(staff) if staff and rnd.random() < 0.8 else None, engine, build_ids[engine], target_os,
             Jsonb(request), proxy_id, state, None if initialized else "initial",
             None if initialized else "waiting_for_worker", rnd.randint(0, 40) if initialized else None,
             initialized, rnd.randint(5, 60 * 24 * 14), initialized, rnd.randint(1, 60 * 24 * 30)),
        )
    audit(conn, ctx, "fixtures.seed", details={"profiles": count})


def seed_fixture_accounts(conn: psycopg.Connection) -> int:
    """Fake account bindings (no credentials) on fixture profiles, so the UI can
    show platforms and operator login labels. Fixture rows only."""
    rnd = random.Random(20261010)
    rows = conn.execute("""SELECT p.id, p.workspace_id, p.name FROM browser_profile p
                           WHERE p.fixture AND p.deleted_at IS NULL
                           AND NOT EXISTS (SELECT 1 FROM account_ref r WHERE r.profile_id = p.id)""").fetchall()
    states = ["logged_in_by_operator"] * 6 + ["not_logged_in"] * 2 + ["needs_relogin", "locked_or_restricted"]
    n = 0
    for row in rows:
        if rnd.random() < 0.35:
            continue
        for platform in rnd.sample(["facebook", "tiktok", "shopee", "google", "instagram"], rnd.choice([1, 1, 2])):
            conn.execute(
                """INSERT INTO account_ref (workspace_id, profile_id, platform, handle, display_label)
                   VALUES (%s, %s, %s, %s, 'Dữ liệu mẫu')""",
                (row["workspace_id"], row["id"], platform, f"fx_{platform}_{row['name'][-4:]}"))
            if rnd.random() < 0.9:
                conn.execute("INSERT INTO login_status (profile_id, platform, state) VALUES (%s, %s, %s)",
                             (row["id"], platform, rnd.choice(states)))
            n += 1
    return n


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="profilehub.cli")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("migrate")
    sub.add_parser("sync-engine-builds")
    p_admin = sub.add_parser("create-admin")
    p_admin.add_argument("--email", required=True)
    p_admin.add_argument("--name", required=True)
    p_admin.add_argument("--password-file")
    p_admin.add_argument("--role", default="admin", choices=("admin", "staff"))
    p_rp = sub.add_parser("reset-password")
    p_rp.add_argument("--email", required=True)
    p_rp.add_argument("--password-file")
    sub.add_parser("seed-fixture-accounts")
    p_fx = sub.add_parser("seed-fixtures")
    p_fx.add_argument("--profiles", type=int, default=3000)
    sub.add_parser("audit-grant-history")
    p_wt = sub.add_parser("create-worker-token")
    p_wt.add_argument("--worker-id", required=True)
    p_wt.add_argument("--out", required=True)
    p_wt.add_argument("--owner-email", help="desktop agent (ADR-006): the person whose Mac / PC this is")
    p_wr = sub.add_parser("revoke-worker-tokens")
    p_wr.add_argument("--worker-id", required=True)
    args = parser.parse_args(argv)

    settings = load_settings()
    if args.cmd == "migrate":
        for name in db.migrate(settings.database_url):
            print("applied", name)
        with psycopg.connect(settings.database_url, row_factory=dict_row) as conn:
            ensure_workspace(conn)
            print("engine builds:", ", ".join(sync_engine_builds(conn)))
        return 0
    if args.cmd == "audit-grant-history":
        with psycopg.connect(settings.database_url, row_factory=dict_row) as conn:
            rows = core.untracked_never_granted_verdicts(conn)
        for r in rows:
            print(f"runtime {r['runtime_id']} profile {r['profile_id']} ({r['profile_name']}) worker {r['worker_id']} "
                  f"started {r['started_at']} resolved {r['data_resolved_at']} profile_state {r['lifecycle_state']}")
        print(f"{len(rows)} untracked runtime(s) resolved never_started on basis never_granted: review each one")
        return 1 if rows else 0
    if args.cmd in ("create-worker-token", "revoke-worker-tokens"):
        from .coordinator import worker_ops

        with psycopg.connect(settings.database_url, row_factory=dict_row) as conn:
            if args.cmd == "revoke-worker-tokens":
                print("revoked", worker_ops.revoke_credentials(conn, args.worker_id), "token(s) of", args.worker_id)
                return 0
            out = Path(args.out).expanduser()
            if out.exists():
                raise SystemExit(f"{out} exists; refusing to overwrite")
            owner = None
            if args.owner_email:
                row = conn.execute("SELECT id FROM operator WHERE lower(email) = lower(%s) AND disabled_at IS NULL",
                                   (args.owner_email,)).fetchone()
                if row is None:
                    raise SystemExit(f"no active operator {args.owner_email}")
                owner = row["id"]
            token = worker_ops.create_credential(conn, args.worker_id, owner_operator_id=owner)
            fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(token + "\n")
        print(f"token for {args.worker_id} written to {out} (mode 600); it is not shown anywhere else")
        return 0
    set_master_key(settings.master_key())
    with psycopg.connect(settings.database_url, row_factory=dict_row) as conn:
        if args.cmd == "sync-engine-builds":
            print(", ".join(sync_engine_builds(conn)))
        elif args.cmd == "create-admin":
            ws = ensure_workspace(conn)
            op = operators.create_operator(conn, None, ws["id"], args.email, args.name, args.role,
                                           _read_password(args.password_file))
            print("created", op["role"], op["email"])
        elif args.cmd == "reset-password":
            from .security import passwords as sec_passwords

            row = conn.execute(
                "SELECT id, workspace_id, email FROM operator WHERE lower(email) = lower(%s) AND disabled_at IS NULL",
                (args.email.strip(),),
            ).fetchone()
            if row is None:
                raise SystemExit(f"no active operator {args.email}")
            pw = _read_password(args.password_file)
            try:
                new_hash = sec_passwords.hash_password(pw)
            except sec_passwords.WeakPassword as exc:
                raise SystemExit(f"weak password: {exc}") from exc
            conn.execute(
                "UPDATE operator SET password_hash = %s, auth_epoch = auth_epoch + 1, updated_at = now() WHERE id = %s",
                (new_hash, row["id"]),
            )
            conn.execute(
                "UPDATE operator_session SET revoked_at = now() WHERE operator_id = %s AND revoked_at IS NULL",
                (row["id"],),
            )
            audit(
                conn,
                Ctx(None, row["workspace_id"], "system", actor_kind="cli"),
                "operator.password_reset",
                target_kind="operator",
                target_id=row["id"],
            )
            print("password reset for", row["email"])
        elif args.cmd == "seed-fixture-accounts":
            if settings.environment == "production":
                raise SystemExit("fixtures are DEV only")
            print("bound", seed_fixture_accounts(conn), "fixture accounts")
        elif args.cmd == "seed-fixtures":
            if settings.environment == "production":
                raise SystemExit("fixtures are DEV only")
            seed_fixtures(conn, args.profiles)
            print("seeded", args.profiles, "fixture profiles")
    return 0


if __name__ == "__main__":
    os.umask(0o077)
    sys.exit(main(sys.argv[1:]))
