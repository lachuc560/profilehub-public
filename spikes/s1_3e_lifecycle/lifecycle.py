"""S1.3E: the session lifecycle end to end, per engine (DEV, TEST-SITE), round 2 (REVIEW_V5).

browser -> overlay checkpoint -> more changes and deletions -> clean close
-> receipt -> full pack -> seal -> quarantine -> upload (SeaweedFS S3) ->
commit -> stop proof -> Ready -> handoff to a NEW volume through a staged,
verified restore -> crash after a second overlay -> recovery_required ->
admin accepts the head -> restore = full + overlay -> data checked -> clean
close again.

Everything real except the operators: Postgres coordinator, S3 object store,
the agent with grants/journal/gates, runtime containers (--cap-drop=ALL),
the test site reached only through the proxy. What a runtime holds is read
back from the site's pages, so "restored" means the browser really has it.

Round 2 adds the V5 checks: the restore guards come from the product module
(profilehub.agent.restore); pack is bound to the expected receipt on a
read-only volume; a whole database and a whole origin deleted before the
overlay checkpoint stay deleted after restore; a held connection makes a
deletion BLOCKED and the overlay helper fails instead of reporting success;
the full carries a registered service worker and the runtime has no network
until the overlay is applied and verified.

    PH_S13E_ENGINE=camoufox PYTHONPATH=backend backend/.venv/bin/python spikes/s1_3e_lifecycle/lifecycle.py
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import platform
import secrets
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "spikes" / "s1_6_fencing"))
import backend as B  # noqa: E402

S = B.S
from profilehub import db as phdb  # noqa: E402
from profilehub.agent import fencing as F  # noqa: E402
from profilehub.agent.journal import Journal  # noqa: E402
from profilehub.agent import restore as RS  # noqa: E402
from profilehub.cli import ensure_workspace, sync_engine_builds  # noqa: E402
from profilehub.coordinator import core, pipeline  # noqa: E402
from profilehub.coordinator.store import ObjectStore, Quarantine  # noqa: E402
from profilehub.runtime import runner as R  # noqa: E402
from profilehub.engines import get_provider  # noqa: E402
from profilehub.engines.contract import Identity  # noqa: E402

ENGINE = os.environ.get("PH_S13E_ENGINE", "camoufox")
OUT = HERE / ("out" if ENGINE == "camoufox" else f"out-{ENGINE}")
TTL, MARGIN, EVERY = 30, 8.0, 10.0  # production values
WORKER = "w-s13e"
OVERLAY_FMT = "storage-state/v1"
INITIAL_FMT = "initial-empty/v1"


def dev_env(name: str) -> str:
    for line in (ROOT / ".dev" / "profilehub.env").read_text().splitlines():
        if line.startswith(name + "="):
            return line.split("=", 1)[1]
    raise SystemExit(f"{name} missing in .dev/profilehub.env")


def fresh_database() -> str:
    base = dev_env("PROFILEHUB_DATABASE_URL")
    url = base.rsplit("/", 1)[0] + "/profilehub_s13e"
    with psycopg.connect(base, autocommit=True) as c:
        c.execute("DROP DATABASE IF EXISTS profilehub_s13e WITH (FORCE)")
        c.execute("CREATE DATABASE profilehub_s13e")
    phdb.migrate(url)
    return url


class Run:
    def __init__(self) -> None:
        self.url = fresh_database()
        self.key = secrets.token_bytes(32)  # per run: the snapshot wrapping key, never written out
        self.store = ObjectStore(dev_env("PROFILEHUB_S3_ENDPOINT"), dev_env("PROFILEHUB_S3_ACCESS_KEY"),
                                 dev_env("PROFILEHUB_S3_SECRET_KEY"), f"ph-s13e-{secrets.token_hex(4)}")
        self.store.ensure_bucket()
        qdir = OUT / "quarantine"
        shutil.rmtree(qdir, ignore_errors=True)
        self.quarantine = Quarantine(qdir)
        self.steps: list[dict[str, Any]] = []
        self.t0 = time.time()

    @contextlib.contextmanager
    def tx(self):
        with psycopg.connect(self.url, row_factory=dict_row) as conn, conn.transaction():
            yield conn

    def step(self, name: str, ok: bool, **detail: Any) -> bool:
        self.steps.append({"step": name, "ok": bool(ok), "t": round(time.time() - self.t0, 1), **detail})
        print(json.dumps({"step": name, "ok": bool(ok)}), flush=True)
        return ok

    def state(self, pid) -> dict:
        with self.tx() as c:
            return c.execute("SELECT lifecycle_state, head_session_rev FROM browser_profile WHERE id = %s",
                             (pid,)).fetchone()


# --- profile, identity, r0 -----------------------------------------------------------


def make_profile(run: Run, ws, identity: dict) -> tuple[uuid.UUID, Identity]:
    ident = Identity.from_canonical(identity)
    with run.tx() as c:
        pid = c.execute(
            """INSERT INTO browser_profile (workspace_id, name, engine, engine_build_id, target_os, identity_request,
                   lifecycle_state, pending_operation, current_identity_version)
               VALUES (%s, %s, %s, %s, %s, %s, 'maintenance', 'initial', 1) RETURNING id""",
            (ws, f"s13e-{ENGINE[:3]}-{uuid.uuid4().hex[:6]}", ENGINE, ident.engine_build_id, ident.target_os,
             Jsonb({}))).fetchone()["id"]
        c.execute(
            """INSERT INTO identity_version (profile_id, version, engine, engine_build_id, config_schema_version,
                   target_os, locale, timezone, geolocation, payload, checksum, identity_hash, reason)
               VALUES (%s, 1, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'create')""",
            (pid, ident.engine, ident.engine_build_id, ident.config_schema_version, ident.target_os, ident.locale,
             ident.timezone, Jsonb(ident.geolocation.as_dict()) if ident.geolocation else None, Jsonb(ident.payload),
             ident.checksum, ident.checksum))
    return pid, ident


def export(run: Run, ws, pid, op, plaintext: bytes, fmt: str, build: str, **kw) -> core.CommitResult:
    return pipeline.export_and_commit(run.tx, run.store, run.quarantine, master_key=run.key, workspace_id=ws,
                                      profile_id=pid, operation_id=op, plaintext=plaintext, fmt=fmt, engine=ENGINE,
                                      engine_build_id=build, identity_version=1, **kw)


# --- staged restore (guards in profilehub.agent.restore) ------------------------------

RestoreRefused = RS.RestoreRefused


def staged_restore(run: Run, ws, pid, ident: Identity, volume: str, *, tamper: bool = False,
                   expect_identity: str | None = None) -> dict[str, Any]:
    with run.tx() as c:
        plan = RS.plan_restore(c, pid)

    def fetch(snap: dict) -> bytes:
        ct = run.store.get(snap["object_key"])
        if tamper:
            ct = ct[:-1] + bytes([ct[-1] ^ 1])
        return RS.open_verified(ct, snap, master_key=run.key, workspace_id=ws, profile_id=pid,
                                identity_version=plan.identity_version)

    def unpack(tar: bytes) -> dict:
        ok, err = S.unpack(ENGINE, volume, tar)
        manifest = json.loads(err.strip().splitlines()[-1]) if err.strip() else {}
        if not ok:
            raise RestoreRefused(f"unpack refused: {manifest.get('error', err[-200:])}")
        return manifest

    return RS.staged_restore(plan, fetch=fetch, prepare_empty=lambda: S.volume(volume), unpack=unpack,
                             discard=lambda: S.sh(["docker", "volume", "rm", "-f", volume], check=False),
                             expect_identity=expect_identity)


def pack_bound(volume: str, expected: dict) -> tuple[bytes | None, dict]:
    """pack in the runtime image, the volume mounted READ-ONLY, bound to the receipt the agent expects."""
    image, plat = S.IMAGES[ENGINE]
    proc = S.sh(["docker", "run", "--rm", "--platform", plat, "--network", "none", "-e", "PH_NO_DISPLAY=1",
                 "--read-only", "--cap-drop=ALL", "--tmpfs", "/run/ph:uid=10001,gid=10001,mode=0700", "--tmpfs", "/tmp",
                 "-v", f"{volume}:/run/ph/profile:ro", image, "python", "-m", "profilehub.runtime.snapshot",
                 "pack", ENGINE, "/run/ph/profile", json.dumps(expected)], check=False, binary=True)
    err = proc.stderr.decode("utf-8", "replace").strip()
    manifest = json.loads(err.splitlines()[-1]) if err else {}
    return (proc.stdout if proc.returncode == 0 else None), manifest


# --- browser helpers ------------------------------------------------------------------


ORIGIN2 = f"http://{S.SITE}:8001"


def site_nav(rt: S.Runtime, path: str, done: tuple[str, ...], origin: str | None = None) -> str:
    rt.page("navigate", url=f"{origin or f'http://{S.SITE}:8000'}{path}")
    return rt.wait_title(done)


def site_kv(rt: S.Runtime, ops: str, origin: str | None = None, cookies: bool = True) -> str:
    return site_nav(rt, f"/kv?ops={ops}" + ("" if cookies else "&c=0"), ("kv-done", "kv-error"), origin)


def site_dump(rt: S.Runtime, origin: str | None = None) -> dict:
    if site_nav(rt, "/dump", ("dump-done",), origin) != "dump-done":
        return {"error": "dump did not finish"}
    r = rt.page("evaluate", script="() => document.getElementById('result').textContent")
    raw = ((r.get("body") or {}).get("result") or {}).get("result")
    return json.loads(raw) if raw else {"error": str(r)[:200]}


def expected(values: dict[str, str], cookies: bool = True) -> dict:
    return {"cookies": {f"ph_{k}": v for k, v in values.items()} if cookies else {},
            "localStorage": {f"ph_{k}": v for k, v in values.items()},
            "indexedDB": dict(values)}


def same(dump: dict, values: dict[str, str], cookies: bool = True) -> bool:
    """cookies=False for another port of the same host: cookies are per host, not per origin."""
    keys = ("cookies", "localStorage", "indexedDB") if cookies else ("localStorage", "indexedDB")
    want = expected(values, cookies)
    return {k: dump.get(k) for k in keys} == {k: want[k] for k in keys}


LOOPBACK = "http://127.0.0.1:18765"  # a secure-context origin inside the runtime (service workers need one)


def start_loopback_site(name: str) -> subprocess.Popen:
    """Run the test site on 127.0.0.1:18765 INSIDE the runtime container (its own
    network namespace): it is not reachable from anywhere else and needs no proxy."""
    src = (ROOT / "spikes" / "s1_eng_slice" / "services.py").read_text()
    proc = subprocess.Popen(["docker", "exec", "-i", name, "python", "-", "site-loopback"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    proc.stdin.write(src)
    proc.stdin.close()
    end = time.time() + 30
    while time.time() < end:
        line = proc.stdout.readline()
        if "site ready" in line or not line:
            break
    return proc


def blocked_delete_check(rt: S.Runtime, origin: str) -> dict:
    """Run the runner's own overlay helper against a database this page holds open:
    the deletion is BLOCKED and the helper must fail, not report success (V5-04).
    A negative probe of the helper in a running browser, not a managed startup;
    it runs on its own origin so it cannot touch the state compared later
    (REVIEW_V6 §4.3: the helper's want:{} clears that origin's localStorage)."""
    site_nav(rt, "/holddb", ("holding",), origin)
    script = ("() => (" + R.APPLY_ORIGIN_JS.strip() + ")({want: {}, existing: ['phhold'], STEP_MS: 2000})"
              ".then(() => 'applied', e => 'rejected:' + e.message)")
    r = rt.page("evaluate", script=script)
    outcome = ((r.get("body") or {}).get("result") or {}).get("result")
    left = rt.page("evaluate", script="async () => (await indexedDB.databases()).map(d => d.name)")
    still = ((left.get("body") or {}).get("result") or {}).get("result") or []
    # Release the held connection (navigate away) and drop the test database again.
    site_nav(rt, "/dump", ("dump-done",), origin)
    dropped = site_nav(rt, "/dropdb?name=phhold", ("dropdb-done", "dropdb-error", "dropdb-blocked"), origin)
    return {"origin": origin, "outcome": outcome, "database_still_present": "phhold" in still, "cleanup": dropped}


SITE_OFFSET = [0.0]  # site clock - host clock, measured after the test network is up


def site_requests_between(t0: float, t1: float) -> list[dict]:
    return [e for e in S.site_log() if t0 <= e["at"] - SITE_OFFSET[0] <= t1]


# --- the run ----------------------------------------------------------------------------


def main() -> int:
    os.umask(0o077)
    OUT.mkdir(parents=True, exist_ok=True)
    S.OUT = OUT
    core.RUNTIME_TTL_S = TTL
    run = Run()
    with run.tx() as c:
        ws = ensure_workspace(c)["id"]
        sync_engine_builds(c, paused={})  # engine harness: both engines
    for leftover in S.sh(["docker", "ps", "-aq", "--filter", f"label=ph.worker={WORKER}"]).stdout.split():
        S.sh(["docker", "rm", "-f", leftover], check=False)
    ips = S.setup_network()
    import urllib.request
    with urllib.request.urlopen("http://127.0.0.1:18100/_now", timeout=5) as r:
        SITE_OFFSET[0] = json.loads(r.read())["now"] - time.time()
    identity = S.gen_identity(ENGINE, "windows")
    pid, ident = make_profile(run, ws, identity)
    build = get_provider(ENGINE).build
    boot = subprocess.run(["docker", "exec", B.ensure_clock_helper(), "cat", "/proc/sys/kernel/random/boot_id"],
                          capture_output=True, text=True, check=True).stdout.strip()
    backend = B.SpikeBackend(ENGINE, identity, WORKER, tag="s13e", profile_id=str(pid), proxy=S.proxy_spec("http"))
    jdir = OUT / "journal"
    shutil.rmtree(jdir, ignore_errors=True)
    agent = F.Agent(run.tx, WORKER, boot, backend=backend, journal=Journal(jdir), clock=B.clock_map(),
                    margin_s=MARGIN, renew_every_s=EVERY, settle_timeout_s=240)
    agent.register("dev-arm64", "arm64")
    agent.reconcile()
    stop_tick = threading.Event()

    def tick():
        while not stop_tick.is_set():
            with contextlib.suppress(Exception), run.tx() as c:
                core.expire_leases(c)
            time.sleep(1)

    threading.Thread(target=tick, daemon=True).start()
    dumps: dict[str, Any] = {}
    try:
        lifecycle(run, ws, pid, ident, build, agent, backend, dumps, boot)
    except Exception as e:  # noqa: BLE001 - the report shows how far it got
        import traceback
        run.step("unexpected_error", False, error=f"{type(e).__name__}: {str(e)[:300]}",
                 trace=traceback.format_exc()[-1500:])
    finally:
        stop_tick.set()
        agent.shutdown()
        backend.finish("s13e")
    with run.tx() as c:
        revs = [dict(r) for r in c.execute(
            """SELECT r.rev, r.kind, s.format, s.base_full_rev, s.size, s.receipt IS NOT NULL AS has_receipt,
                      s.ciphertext_sha256 FROM session_revision r JOIN session_snapshot s ON s.snapshot_id = r.snapshot_id
               WHERE r.profile_id = %s ORDER BY r.rev""", (pid,)).fetchall()]
        runtimes = [dict(r) for r in c.execute(
            "SELECT id, state, data_state, data_resolution FROM runtime WHERE profile_id = %s ORDER BY started_at",
            (pid,)).fetchall()]
    image_id = S.sh(["docker", "image", "inspect", "-f", "{{.Id}}", S.IMAGES[ENGINE][0]]).stdout.strip()
    image_src = S.sh(["docker", "image", "inspect", "-f", '{{index .Config.Labels "ph.source_sha256"}}',
                      S.IMAGES[ENGINE][0]]).stdout.strip()
    report = {
        "label": "DEV · TEST-SITE · real coordinator + S3 (SeaweedFS) + agent + runtime containers",
        "engine": ENGINE, "build": build.id, "image": S.IMAGES[ENGINE][0], "image_id": image_id,
        "image_source_sha256": image_src, "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "duration_s": round(time.time() - run.t0, 1), "host": platform.platform(),
        "parameters": {"ttl_s": TTL, "margin_s": MARGIN, "renew_every_s": EVERY,
                       "store": "SeaweedFS S3 (DEV stand-in for R2), conditional create, read-back sha256"},
        "network": ips, "steps": run.steps, "revisions": revs, "runtimes": runtimes, "dumps": dumps,
        "quarantine_left": len(run.quarantine.list()), "quarantine_scan_errors": run.quarantine.scan_errors,
        "all_pass": bool(run.steps) and all(s["ok"] for s in run.steps),
    }
    path = OUT / "report.json"
    path.write_text(json.dumps(report, indent=2, default=str, ensure_ascii=False))
    (OUT / "report.json.sha256").write_text(hashlib.sha256(path.read_bytes()).hexdigest() + "  report.json\n")
    print(json.dumps({"all_pass": report["all_pass"]}))
    return 0 if report["all_pass"] else 1


def start_runtime(run: Run, agent: F.Agent, backend: B.SpikeBackend, pid, restore: dict, volume: str):
    with run.tx() as c:
        g = core.acquire_runtime(c, pid, WORKER)
    backend.prepared_volumes[str(g.runtime_id)] = volume
    if restore.get("overlay_spec"):
        backend.overlays[str(g.runtime_id)] = restore["overlay_spec"]
    mark = len(backend.log)
    h = agent.start(g)
    ok = h.fenced_reason is None and bool(h.events) and h.events[-1]["event"] == "started"
    if ok:
        with run.tx() as c:
            core.activate(c, g.runtime_id, g.fencing_token)
    gate = {e["event"]: e for e in backend.log[mark:] if e["event"] in ("start_called", "runner_started",
                                                                         "network_attached", "runner_ready")}
    return g, h, backend.runtimes.get(h.name), ok, gate


def checkpoint(run: Run, ws, pid, g, rt: S.Runtime, base_full_rev: int, build) -> core.CommitResult:
    with run.tx() as c:
        op, _ = core.begin_snapshot_operation(c, g.runtime_id, g.fencing_token, "checkpoint")
    ov = rt.ctl("POST", "/ph/overlay")
    if ov.get("status") != 200:
        raise RuntimeError(f"overlay export failed: {ov}")
    doc = json.dumps({"format": OVERLAY_FMT, "state": ov["body"]["state"]}, sort_keys=True).encode()
    return export(run, ws, pid, op, doc, OVERLAY_FMT, build.id, base_full_rev=base_full_rev)


def final_close(run: Run, ws, pid, g, rt: S.Runtime, volume: str, build, ident: Identity, boot: str
                ) -> tuple[core.CommitResult | None, dict]:
    close = rt.ctl("POST", "/ph/close", timeout=60)
    rt.wait_exit(60)
    body = close.get("body") or {}
    if not body.get("clean"):
        return None, {"close": body}
    expected_receipt = {"runtime_id": str(g.runtime_id), "profile_id": str(pid), "fencing_token": g.fencing_token,
                        "identity_checksum": ident.checksum, "boot_id": boot}
    tar, manifest = pack_bound(volume, expected_receipt)
    if tar is None:
        return None, {"close": body, "pack_error": manifest}
    with run.tx() as c:
        op, _ = core.begin_snapshot_operation(c, g.runtime_id, g.fencing_token, "close")
    res = export(run, ws, pid, op, tar, build.snapshot_format, build.id, receipt=manifest["clean_close"])
    return res, {"close": body, "pack": {k: manifest.get(k) for k in ("files", "bytes", "content_sha256")},
                 "receipt_keys": sorted(manifest["clean_close"])}


def lifecycle(run: Run, ws, pid, ident: Identity, build, agent: F.Agent, backend: B.SpikeBackend, dumps: dict,
              boot: str) -> None:
    # r0: typed empty initial state, through the real pipeline
    with run.tx() as c:
        op0, _ = core.begin_maintenance(c, pid, "initial")
    r0 = export(run, ws, pid, op0, b"", INITIAL_FMT, build.id)
    run.step("r0_initial_empty_committed", r0.rev == 0 and run.state(pid)["lifecycle_state"] == "ready", rev=r0.rev)

    # Runtime A from r0: data on two origins, an extra database, a service worker
    restore_a = staged_restore(run, ws, pid, ident, "s13e-vol-a")
    gA, hA, rtA, okA, gateA = start_runtime(run, agent, backend, pid, restore_a, "s13e-vol-a")
    run.step("runtime_a_started_from_r0", okA, restore=restore_a,
             networks_at_started=gateA.get("runner_started", {}).get("networks_at_started"),
             preflight=gateA.get("runner_ready", {}).get("preflight"))
    if not okA:
        return
    site_kv(rtA, "set:a=1,set:b=1,set:c=1")
    dumps["a_before_checkpoint"] = site_dump(rtA)
    c1 = checkpoint(run, ws, pid, gA, rtA, 0, build)
    run.step("overlay_checkpoint_r1", c1.rev == 1, rev=c1.rev)
    site_kv(rtA, "set:a=2,del:b,set:d=2")
    site_nav(rtA, "/mkdb?name=phold", ("mkdb-done", "mkdb-error"))
    site_kv(rtA, "set:o2=1", origin=ORIGIN2, cookies=False)
    loop_a = start_loopback_site(hA.name)
    sw = site_nav(rtA, "/swreg", ("sw-ready", "sw-error"), LOOPBACK)
    site_kv(rtA, "set:lb=1", origin=LOOPBACK, cookies=False)
    dumps["a_before_close"] = site_dump(rtA)
    dumps["a2_before_close"] = site_dump(rtA, ORIGIN2)
    dumps["alb_before_close"] = site_dump(rtA, LOOPBACK)
    loop_a.kill()
    run.step("runtime_a_has_updates_deletion_extra_db_second_origin_and_sw",
             same(dumps["a_before_close"], {"a": "2", "c": "1", "d": "2"})
             and dumps["a_before_close"]["databases"] == ["phkv", "phold"] and sw == "sw-ready"
             and dumps["alb_before_close"]["service_workers"] == 1
             and same(dumps["a2_before_close"], {"o2": "1"}, cookies=False)
             and same(dumps["alb_before_close"], {"lb": "1"}, cookies=False),
             dump=dumps["a_before_close"], dump_origin2=dumps["a2_before_close"],
             dump_loopback=dumps["alb_before_close"])
    c2, detail = final_close(run, ws, pid, gA, rtA, "s13e-vol-a", build, ident, boot)
    with run.tx() as c:
        ds_a = c.execute("SELECT data_state FROM runtime WHERE id = %s", (gA.runtime_id,)).fetchone()["data_state"]
    run.step("clean_close_full_r2_with_bound_receipt", c2 is not None and c2.rev == 2 and ds_a == "final_committed",
             rev=c2.rev if c2 else None, data_state=ds_a, **detail)
    stop_a = agent.stop(gA.runtime_id)
    run.step("stop_proof_then_ready", stop_a.state == "ready", state=stop_a.state, withheld=stop_a.withheld)

    # pack refuses a receipt that is not this close's (V4-02), on the volume A left behind
    tar_x, man_x = pack_bound("s13e-vol-a", {"runtime_id": str(uuid.uuid4()), "profile_id": str(pid),
                                            "fencing_token": gA.fencing_token, "identity_checksum": ident.checksum,
                                            "boot_id": boot})
    run.step("pack_refuses_another_runs_receipt", tar_x is None and "runtime_id" in str(man_x.get("error")),
             error=man_x.get("error"))

    # Negative restores: nothing starts from a volume that fails a check.
    for name, kw in (("tampered_object_refused", {"tamper": True}),
                     ("identity_mismatch_refused", {"expect_identity": "0" * 64})):
        try:
            staged_restore(run, ws, pid, ident, "s13e-vol-neg", **kw)
            run.step(name, False)
        except RestoreRefused as e:
            vol_gone = S.sh(["docker", "volume", "inspect", "s13e-vol-neg"], check=False).returncode != 0
            run.step(name, vol_gone, reason=str(e))

    # Runtime B: handoff to a fresh volume
    restore_b = staged_restore(run, ws, pid, ident, "s13e-vol-b")
    gB, hB, rtB, okB, gateB = start_runtime(run, agent, backend, pid, restore_b, "s13e-vol-b")
    run.step("runtime_b_started_from_full_r2_on_new_volume", okB, restore=restore_b)
    if not okB:
        return
    dumps["b_after_restore"] = site_dump(rtB)
    dumps["b2_after_restore"] = site_dump(rtB, ORIGIN2)
    loop_b = start_loopback_site(hB.name)
    dumps["blb_after_restore"] = site_dump(rtB, LOOPBACK)
    run.step("handoff_restored_everything",
             same(dumps["b_after_restore"], {"a": "2", "c": "1", "d": "2"})
             and dumps["b_after_restore"]["databases"] == ["phkv", "phold"]
             and same(dumps["b2_after_restore"], {"o2": "1"}, cookies=False)
             and same(dumps["blb_after_restore"], {"lb": "1"}, cookies=False)
             and dumps["blb_after_restore"]["service_workers"] == 1,
             dump=dumps["b_after_restore"], dump_origin2=dumps["b2_after_restore"],
             dump_loopback=dumps["blb_after_restore"])
    site_kv(rtB, "set:lb=2", origin=LOOPBACK, cookies=False)
    loop_b.kill()  # during runtime C's apply nothing serves this origin: only a bypassed worker lets it work
    site_kv(rtB, "set:c=3,set:e=3,del:a")
    drop = site_nav(rtB, "/dropdb?name=phold", ("dropdb-done", "dropdb-error", "dropdb-blocked"))
    wipe = site_nav(rtB, "/wipe", ("wipe-done", "wipe-error"), ORIGIN2)
    dumps["b_at_checkpoint"] = site_dump(rtB)
    dumps["b2_at_checkpoint"] = site_dump(rtB, ORIGIN2)
    c3 = checkpoint(run, ws, pid, gB, rtB, 2, build)
    run.step("overlay_checkpoint_r3_after_deleting_a_database_and_an_origin",
             c3.rev == 3 and drop == "dropdb-done" and wipe == "wipe-done"
             and dumps["b_at_checkpoint"]["databases"] == ["phkv"]
             and dumps["b2_at_checkpoint"]["databases"] == [] and dumps["b2_at_checkpoint"]["localStorage"] == {},
             rev=c3.rev, dump=dumps["b_at_checkpoint"], dump_origin2=dumps["b2_at_checkpoint"])
    site_kv(rtB, "set:f=4,set:c=4")
    site_nav(rtB, "/mkdb?name=phlost", ("mkdb-done", "mkdb-error"))
    site_kv(rtB, "set:o2=lost", origin=ORIGIN2, cookies=False)
    dumps["b_lost_after_checkpoint"] = site_dump(rtB)
    # Crash: the container dies (OOM-like) after changes the checkpoint does not hold.
    S.sh(["docker", "kill", hB.name], check=False)
    time.sleep(2)
    stop_b = agent.stop(gB.runtime_id)
    run.step("crash_after_checkpoint_is_recovery_required", stop_b.state == "recovery_required",
             state=stop_b.state, withheld=stop_b.withheld)
    try:
        with run.tx() as c:
            core.acquire_runtime(c, pid, WORKER)
        run.step("no_start_while_unresolved", False)
    except core.CoordinatorError as e:
        run.step("no_start_while_unresolved", True, refused=e.code)
    with run.tx() as c:
        accepted = core.accept_head(c, pid, uuid.uuid4(), "S1.3E: keep r3, lose changes after it")
    run.step("admin_accepts_head_r3", accepted == "ready" and run.state(pid)["head_session_rev"] == 3, state=accepted)

    # Runtime C: restore = full r2 (with a service worker) + overlay r3, no network until verified
    restore_c = staged_restore(run, ws, pid, ident, "s13e-vol-c")
    gC, hC, rtC, okC, gateC = start_runtime(run, agent, backend, pid, restore_c, "s13e-vol-c")
    # The gate opens at `docker network connect`, which the backend runs right after it
    # notes runner_started. The window ends there: POST /ph/network (noted as
    # network_attached) itself triggers the preflight, so the probe is the first
    # request AFTER the gate, never one before it.
    started_c, gate_c = gateC.get("start_called", {}).get("t"), gateC.get("runner_started", {}).get("t")
    ready_c = gateC.get("runner_ready", {}).get("t")
    before_gate = site_requests_between(started_c - 1, gate_c) if started_c and gate_c else None
    after_gate = site_requests_between(gate_c, ready_c) if gate_c and ready_c else []
    run.step("runtime_c_started_from_full_plus_overlay_behind_the_network_gate",
             okC and restore_c["overlay"] and restore_c["full_rev"] == 2
             and gateC.get("runner_started", {}).get("networks_at_started") == [B.ISOLATED_NET]
             and (gateC.get("runner_started", {}).get("overlay") or {}).get("verified") is True
             and before_gate == [] and [e["path"] for e in after_gate[:1]] == ["/_egress"],
             restore={k: v for k, v in restore_c.items() if k != "overlay_spec"},
             overlay_applied=gateC.get("runner_started", {}).get("overlay"),
             networks_at_started=gateC.get("runner_started", {}).get("networks_at_started"),
             site_requests_before_gate=before_gate,
             site_requests_gate_to_ready=[{k: e[k] for k in ("path", "peer")} for e in after_gate],
             preflight=gateC.get("runner_ready", {}).get("preflight"))
    if not okC:
        failed = [e for e in backend.log if e["event"] in ("start_failed", "start_exited")]
        run.step("runtime_c_failure_detail", False, detail=failed[-1:] if failed else None)
        return
    dumps["c_after_restore"] = site_dump(rtC)
    dumps["c2_after_restore"] = site_dump(rtC, ORIGIN2)
    run.step("overlay_restored_exactly_the_checkpoint_including_deleted_database_and_origin",
             {k: dumps["c_after_restore"][k] for k in ("cookies", "localStorage", "indexedDB", "databases")}
             == {k: dumps["b_at_checkpoint"][k] for k in ("cookies", "localStorage", "indexedDB", "databases")}
             and same(dumps["c_after_restore"], {"c": "3", "d": "2", "e": "3"})
             and dumps["c2_after_restore"]["databases"] == [] and dumps["c2_after_restore"]["localStorage"] == {},
             dump=dumps["c_after_restore"], dump_origin2=dumps["c2_after_restore"])
    loop_c = start_loopback_site(hC.name)
    dumps["clb_after_restore"] = site_dump(rtC, LOOPBACK)
    run.step("service_worker_from_the_full_is_kept_and_its_origin_restored",
             dumps["clb_after_restore"]["service_workers"] == 1
             and same(dumps["clb_after_restore"], {"lb": "2"}, cookies=False),
             dump_loopback=dumps["clb_after_restore"])
    blocked = blocked_delete_check(rtC, ORIGIN2)
    run.step("blocked_idb_helper_probe_fails_closed",
             str(blocked["outcome"]).startswith("rejected:") and "blocked" in str(blocked["outcome"])
             and blocked["database_still_present"] is True, **blocked)
    sandbox = backend.sandbox(hC)
    # ok = the diagnostics were collected, NOT that the sandbox passed (REVIEW_V6 §5).
    run.step("sandbox_diagnostics_recorded", bool(sandbox.get("browser_processes")),
             summary=sandbox.get("summary"), runner=sandbox.get("runner"),
             processes=B.sandbox_detail(sandbox),
             chrome_sandbox_page=(sandbox.get("chrome_sandbox_page") or "")[:2000] or None)
    dumps["c_before_close"] = site_dump(rtC)
    loop_c.kill()
    c4, detail = final_close(run, ws, pid, gC, rtC, "s13e-vol-c", build, ident, boot)
    run.step("clean_close_full_r4", c4 is not None and c4.rev == 4, rev=c4.rev if c4 else None, **detail)
    stop_c = agent.stop(gC.runtime_id)
    run.step("ready_after_r4", stop_c.state == "ready", state=stop_c.state)

    # Runtime D from the full r4 alone: what the overlay restored survived a clean close.
    restore_d = staged_restore(run, ws, pid, ident, "s13e-vol-d")
    gD, hD, rtD, okD, _ = start_runtime(run, agent, backend, pid, restore_d, "s13e-vol-d")
    run.step("runtime_d_started_from_full_r4", okD and not restore_d["overlay"] and restore_d["full_rev"] == 4,
             restore={k: v for k, v in restore_d.items() if k != "overlay_spec"})
    if not okD:
        return
    dumps["d_after_restore"] = site_dump(rtD)
    dumps["d2_after_restore"] = site_dump(rtD, ORIGIN2)
    data = ("cookies", "localStorage", "indexedDB", "databases")
    run.step("full_r4_kept_the_restored_checkpoint_state",
             {k: dumps["d_after_restore"][k] for k in data + ("service_workers",)}
             == {k: dumps["c_before_close"][k] for k in data + ("service_workers",)}
             and {k: dumps["d_after_restore"][k] for k in data} == {k: dumps["b_at_checkpoint"][k] for k in data}
             and dumps["d2_after_restore"]["databases"] == [],
             dump=dumps["d_after_restore"], dump_origin2=dumps["d2_after_restore"])
    c5, detail = final_close(run, ws, pid, gD, rtD, "s13e-vol-d", build, ident, boot)
    stop_d = agent.stop(gD.runtime_id)
    run.step("final_state_ready", c5 is not None and c5.rev == 5 and stop_d.state == "ready",
             rev=c5.rev if c5 else None, state=stop_d.state)
    run.step("quarantine_empty", run.quarantine.list() == [] and not run.quarantine.scan_errors)
    for v in ("s13e-vol-a", "s13e-vol-b", "s13e-vol-c", "s13e-vol-d"):
        S.sh(["docker", "volume", "rm", "-f", v], check=False)


if __name__ == "__main__":
    sys.exit(main())
