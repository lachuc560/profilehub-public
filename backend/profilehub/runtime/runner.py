"""The browser runner that runs inside one runtime container (one profile).

Derived from FoxProfile's runners (src/services/browser/runner.py and
chrome_engine/runner.py, MIT): one process owns one persistent browser
context, a SIGTERM closes the context cleanly, open tabs are snapshotted and
restored, and progress is reported as one line per event on stdout.

What ProfileHub adds:

- Input arrives as one JSON document on stdin (identity, proxy with its
  password, control token), so no secret is written to disk or to the
  container's environment.
- The identity is validated by the engine provider and must match exactly;
  a damaged identity or a drifted launch config refuses to start.
- A clean close is reported only when the context closed by itself and the
  engine's lock files are gone; only then may the agent pack a `full`
  snapshot (ADR-003).
- A control API for the agent on the container's internal network: health,
  identity observation through a probe page, storage-state overlay export,
  close, and grant renewal for the deadman.
- Managed launches require a grant (runtime/grant.py): an absolute deadline
  on this kernel's boot clock, bound to the runtime and the boot. The deadman
  runs from the first moment, also while the browser starts; a hard watchdog
  thread ends the container if the event loop cannot. Only a spike may run
  without a grant, it must say so (`"mode": "unmanaged_spike"`), and only on
  a runtime started with PH_DEPLOYMENT=dev.
- A managed launch reaches READY only after its proxy preflight passed: one
  probe through this browser and its proxy, HTTPS in production, with an
  expected egress (runtime/preflight.py). A spec without one is refused
  before any browser starts (REVIEW_V6 §5).
- The clean-close marker is a receipt (profile, runtime, generation, build,
  identity, boot) written atomically; a process the runner cannot inspect
  counts as still running.

stdout protocol (one line each, JSON after the tag):
    PH:CONTROL {"port": n}
    PH:READY {...}
    PH:CLOSED {"clean": bool, ...}
    PH:LAUNCH_FAILED {"code": str, "message": str}
    PH:DEADMAN {"reason": str}
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import secrets
import signal
import sqlite3
import sys
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from aiohttp import web

from ..engines import get_provider
from ..engines.location import patch_identity_location, sync_chromium_locale_prefs
from ..engines.contract import (
    EngineError,
    Identity,
    IncompatibleWorker,
    ProxyConfig,
    StopResult,
    WorkerClass,
)
from ..vendor.foxprofile.browser import control as page_control
from ..vendor.foxprofile.browser import session
from . import portable
from . import preflight as PF
from .grant import GrantError, GrantState, kernel_boot_id

TOKEN_HEADER = "X-PH-Token"
CLEAN_MARKER = ".ph-clean-close.json"
TAB_SNAPSHOT_SECONDS = 1.5
DEADMAN_TICK_S = 0.25
HARD_WATCHDOG_GRACE_S = 2.0
SETTLE_TIMEOUT_S = 20.0  # a cancelled startup must settle within this, or the container ends unclean
CLOSE_TIMEOUT_S = 30.0  # provider.stop() bound; past it the close is unclean
IDB_STEP_TIMEOUT_MS = 8000  # deleteDatabase/open in the overlay helper: blocked past this fails closed
PROBE_HTML = (Path(__file__).parent / "probe" / "probe.html").read_text(encoding="utf-8")
OVERLAY_FORMAT = "storage-state/v1"

# Makes one origin's localStorage and IndexedDB equal to a storage-state
# checkpoint: everything not in the checkpoint is deleted first.
APPLY_ORIGIN_JS = """
async ({want, existing, STEP_MS}) => {
  // Every database this origin has, asked from the page itself (Playwright only
  // knows origins visited in this session), plus any the caller names.
  existing = Array.from(new Set([...(existing || []), ...(await indexedDB.databases()).map(d => d.name)]));
  localStorage.clear();
  for (const {name, value} of (want.localStorage || [])) localStorage.setItem(name, value);
  // A blocked delete/open is NOT success (V5-04): wait for success within a bound, else fail closed.
  const settle = (r, what, onUpgrade) => new Promise((res, rej) => {
    let blocked = false;
    const t = setTimeout(() => rej(new Error(`${what}: ${blocked ? 'blocked' : 'timeout'}`)), STEP_MS);
    r.onblocked = () => { blocked = true; };
    if (onUpgrade) r.onupgradeneeded = () => onUpgrade(r.result);
    r.onsuccess = () => { clearTimeout(t); res(r.result); };
    r.onerror = () => { clearTimeout(t); rej(r.error || new Error(what)); };
  });
  const del = (name) => settle(indexedDB.deleteDatabase(name), `delete ${name}`);
  for (const name of existing) await del(name);
  for (const db of (want.indexedDB || [])) {
    await del(db.name);
    const d = await settle(indexedDB.open(db.name, db.version), `open ${db.name}`, (created) => {
      for (const s of db.stores) {
        const keyPath = s.keyPathArray || s.keyPath || undefined;
        const st = created.createObjectStore(s.name, {keyPath, autoIncrement: !!s.autoIncrement});
        for (const ix of (s.indexes || []))
          st.createIndex(ix.name, ix.keyPathArray || ix.keyPath, {unique: !!ix.unique, multiEntry: !!ix.multiEntry});
      }
    });
    const names = db.stores.map(s => s.name);
    if (names.length) {
      await new Promise((res, rej) => {
        const tx = d.transaction(names, 'readwrite');
        for (const s of db.stores) {
          const st = tx.objectStore(s.name);
          for (const rec of s.records) {
            if (s.keyPath || s.keyPathArray) st.put(rec.value); else st.put(rec.value, rec.key);
          }
        }
        tx.oncomplete = () => res(); tx.onerror = () => rej(tx.error); tx.onabort = () => rej(tx.error);
      });
    }
    d.close();
  }
  return {localStorage: localStorage.length};
}
"""


def say(tag: str, payload: dict[str, Any] | None = None) -> None:
    line = f"PH:{tag}" + (" " + json.dumps(payload, ensure_ascii=False) if payload is not None else "")
    try:
        print(line, flush=True)
    except UnicodeEncodeError:
        sys.stdout.buffer.write((line + "\n").encode("utf-8", errors="replace"))
        sys.stdout.flush()


async def close_page(page: Any, timeout_s: float = 5.0) -> None:
    """Close a helper page without ever hanging the runner (fingerprint-chromium
    can stall closing a page whose navigation only reached 'commit')."""
    with contextlib.suppress(Exception):
        await asyncio.wait_for(page.close(), timeout_s)


def _compact(exc: BaseException, limit: int = 300) -> str:
    text = " ".join(str(exc).split()).split("Call log:", 1)[0].strip()
    if not text:
        text = type(exc).__name__
    return text[:limit] + ("..." if len(text) > limit else "")


# Desktop mode (ADR-006): the runner runs on a person's Mac / PC, beside their
# other programs and other profiles' browsers. Set from the launch spec.
_NATIVE = False


def _native_browser_processes(profile_dir: Path) -> list[int]:
    """This profile's browser processes on a desktop: same user, the profile
    directory on the command line. Never the engine binary alone (other
    profiles run the same one) and never a process that cannot be read (on a
    person's machine that would be one of their own programs, not ours: every
    process the browser starts carries --user-data-dir and is readable)."""
    import psutil

    me = os.getpid()
    user = psutil.Process(me).username()
    target = str(profile_dir)
    found = []
    for proc in psutil.process_iter(["pid", "username", "cmdline"]):
        info = proc.info
        if info["pid"] == me or info.get("username") != user:
            continue
        cmd = info.get("cmdline") or []
        if any(target in a for a in cmd):
            found.append(info["pid"])
    return found


def _kill_pid(pid: int) -> None:
    if _NATIVE:
        import psutil

        with contextlib.suppress(psutil.Error):
            psutil.Process(pid).kill()
        return
    with contextlib.suppress(OSError):
        os.kill(pid, signal.SIGKILL)


def _only_crashpad_leftovers(pids: list[int]) -> bool:
    """True when every remaining desktop PID is a Chromium crashpad-handler."""
    if not _NATIVE or not pids:
        return False
    import psutil

    for pid in pids:
        try:
            cmd = [a.lower() for a in (psutil.Process(pid).cmdline() or [])]
        except psutil.NoSuchProcess:
            continue
        except psutil.Error:
            return False
        if not any("--type=crashpad-handler" in a or "crashpad" in a for a in cmd):
            return False
    return True


def browser_processes(profile_dir: Path) -> list[int]:
    """PIDs of processes still using this profile or an engine binary."""
    if _NATIVE:
        return _native_browser_processes(profile_dir)
    engine_dirs = tuple(
        str(Path(v).parent)
        for v in (os.environ.get("FPCHROMIUM_EXECUTABLE_PATH"), os.environ.get("ALIASMODE_EXECUTABLE_PATH"), os.environ.get("ALIASMODE_FIREFOX_EXECUTABLE_PATH"), os.environ.get("CHROMAPHORE_EXECUTABLE_PATH"))
        if v
    )
    found = []
    for entry in Path("/proc").iterdir() if Path("/proc").is_dir() else []:
        if not entry.name.isdigit() or int(entry.name) == os.getpid():
            continue
        try:
            cmd = (entry / "cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
            exe = os.readlink(entry / "exe")
        except (FileNotFoundError, ProcessLookupError):
            continue  # it exited while we looked
        except OSError:
            # Fail closed: a process we cannot inspect may be the browser.
            found.append(int(entry.name))
            continue
        if str(profile_dir) in cmd or (engine_dirs and exe.startswith(engine_dirs)):
            found.append(int(entry.name))
    return found


class LaunchFailure(EngineError):
    """A runner-level launch failure with its own stable code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _machine_arch() -> str:
    import platform

    m = platform.machine().lower()
    return {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(m, m)


def _status_fields(pid: int) -> dict[str, str]:
    out = {}
    with contextlib.suppress(OSError):
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            k, _, v = line.partition(":")
            if k in ("Name", "Uid", "Gid", "NoNewPrivs", "Seccomp", "Seccomp_filters", "CapEff", "CapPrm", "CapBnd"):
                out[k] = v.strip()
    return out


def _ns(pid: int) -> dict[str, str]:
    out = {}
    for ns in ("user", "pid", "net", "mnt", "ipc"):
        try:
            out[ns] = os.readlink(f"/proc/{pid}/ns/{ns}")
        except OSError as e:
            out[ns] = f"unreadable:{e.errno}"  # a non-dumpable sandboxed process hides its namespaces
    return out


def _proc_text(pid: int, name: str) -> str | None:
    try:
        return Path(f"/proc/{pid}/{name}").read_text().strip().replace("\0", "")
    except OSError:
        return None


def _apparmor(pid: int) -> str:
    """The effective AppArmor label ("unconfined" or "<profile> (enforce)").
    Missing data is said as such, never as a label: "not_present" (no LSM
    attribute) or "unreadable:<error>" (REVIEW_V7 §4)."""
    for name in ("attr/apparmor/current", "attr/current"):
        try:
            value = Path(f"/proc/{pid}/{name}").read_text().strip().replace("\0", "")
        except FileNotFoundError:
            continue
        except OSError as e:
            return f"unreadable:{type(e).__name__}:{e.errno}"
        if value:
            return value
    return "not_present"


def _process_role(args: list[str]) -> str:
    """Chromium: --type=<role> (children forked by the zygote keep the zygote's
    command line). Firefox: -contentproc ... <role> as the last argument."""
    role = next((a.split("=", 1)[1] for a in args if a.startswith("--type=")), None)
    if role:
        return role
    if "-contentproc" in args:
        return f"contentproc:{args[-1]}"
    return "main" if args else "?"


def sandbox_report(profile_dir: Path) -> dict[str, Any]:
    """What the kernel says about the browser's processes (V4-05, REVIEW_V6 §5):
    role and command line, UID/GID, seccomp mode and filter count,
    no_new_privs, capabilities, namespaces and uid_map compared with the runner,
    and the AppArmor label. Capabilities held inside a process's own user
    namespace are counted apart from those in the runner's namespace.
    Evidence for the sandbox gate, not a pass by itself."""
    me = os.getpid()
    mine = {"status": _status_fields(me), "ns": _ns(me), "apparmor": _apparmor(me)}
    procs = []
    for pid in browser_processes(profile_dir):
        try:
            argv = (Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0"))[:60]
            args = [a.decode("utf-8", "replace") for a in argv if a]
        except OSError:
            args = []
        if len(args) == 1 and " " in args[0]:
            args = args[0].split(" ")  # Firefox's fork server rewrites a child's argv into one string
        args = [a if "@" not in a and "pass" not in a.lower() else "[redacted]" for a in args][:60]
        ns = _ns(pid)
        procs.append({"pid": pid, "status": _status_fields(pid), "ns": ns, "apparmor": _apparmor(pid),
                      "uid_map": _proc_text(pid, "uid_map") if ns.get("user") != mine["ns"].get("user") else None,
                      "type": _process_role(args), "args": args})
    base_filters = int(mine["status"].get("Seccomp_filters", "0") or 0)

    def caps(p: dict) -> bool:
        return p["status"].get("CapEff", "").strip("0") != ""

    return {
        "runner": mine,
        "browser_processes": procs,
        "summary": {
            "processes": len(procs),
            "own_user_namespace": sum(1 for p in procs if p["ns"]["user"] != mine["ns"]["user"]),
            "extra_seccomp_filters": sum(1 for p in procs if int(p["status"].get("Seccomp_filters", "0") or 0) > base_filters),
            "no_new_privs": sum(1 for p in procs if p["status"].get("NoNewPrivs") == "1"),
            "zero_capabilities": sum(1 for p in procs if not caps(p)),
            "capabilities_in_own_user_namespace": sum(1 for p in procs if caps(p) and p["ns"]["user"] != mine["ns"]["user"]),
            "capabilities_in_runner_user_namespace": sum(1 for p in procs if caps(p) and p["ns"]["user"] == mine["ns"]["user"]),
            "apparmor": sorted({p["apparmor"] for p in procs}),
        },
    }


# The preflight probe (runtime/preflight.py): one fetch from a blank page, through
# this browser and its proxy. redirect "manual" means a redirect is never
# followed (it yields an opaque-redirect, or a network error without CORS);
# credentials "omit" keeps the profile's cookies out of the probe.
PROBE_FETCH_JS = """
async ({url, timeoutMs}) => {
  const ctl = new AbortController(); const timer = setTimeout(() => ctl.abort(), timeoutMs);
  try {
    const r = await fetch(url, {redirect: 'manual', credentials: 'omit', cache: 'no-store', mode: 'cors', signal: ctl.signal});
    const body = r.type === 'opaqueredirect' ? null : await r.text();
    return {status: r.status, type: r.type, url: r.url, redirected: r.redirected, body};
  } catch (e) {
    return {error: String((e && e.message) || e)};
  } finally {
    clearTimeout(timer);
  }
}
"""


# Reads one origin's localStorage and IndexedDB back, in the same shape as
# Playwright's storage_state, from the page that applied it (no extra page,
# so no service worker can intercept the read).
READ_ORIGIN_JS = """
async ({STEP_MS}) => {
  const localStorageItems = [];
  for (let i = 0; i < localStorage.length; i++) {
    const k = localStorage.key(i); localStorageItems.push({name: k, value: localStorage.getItem(k)});
  }
  const dbs = [];
  for (const info of await indexedDB.databases()) {
    const d = await new Promise((res, rej) => {
      const r = indexedDB.open(info.name); const t = setTimeout(() => rej(new Error('read ' + info.name + ': timeout')), STEP_MS);
      r.onsuccess = () => { clearTimeout(t); res(r.result); }; r.onerror = () => { clearTimeout(t); rej(r.error); };
    });
    const stores = [];
    for (const name of Array.from(d.objectStoreNames)) {
      const recs = await new Promise((res, rej) => {
        const out = []; const tx = d.transaction(name, 'readonly'); const st = tx.objectStore(name);
        const c = st.openCursor();
        c.onsuccess = () => { const cur = c.result; if (cur) { out.push({key: cur.key, value: cur.value}); cur.continue(); } else res(out); };
        c.onerror = () => rej(c.error);
      });
      const st = d.transaction(name, 'readonly').objectStore(name);
      stores.push({name, keyPath: st.keyPath, autoIncrement: st.autoIncrement, records: recs});
    }
    dbs.push({name: d.name, version: d.version, stores});
    d.close();
  }
  return {localStorage: localStorageItems, indexedDB: dbs};
}
"""


def write_atomic(path: Path, data: bytes) -> None:
    tmp = path.with_name(f".{path.name}.tmp-{uuid.uuid4().hex[:6]}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    from .. import platform_ops

    platform_ops.fsync_dir(path.parent)


# --- tabs (FoxProfile runner.py, unchanged logic) ---------------------------


def _open_urls(context: Any) -> list[str]:
    return [p.url for p in context.pages if not p.is_closed()]


_INTERNAL_HISTORY_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "api.ipify.org", "ipinfo.io"})


def _recent_history_urls(profile_dir: Path, engine: str) -> list[str]:
    """Fallback when neither overlay nor tabs.json has URLs: read the most recent
    real visited page from the browser's own SQLite history database."""
    is_firefox = "firefox" in engine.lower()
    db_path = profile_dir / ("places.sqlite" if is_firefox else "Default/History")
    if not db_path.is_file():
        return []
    query = (
        "SELECT url FROM moz_places WHERE hidden = 0 AND last_visit_date IS NOT NULL "
        "ORDER BY last_visit_date DESC LIMIT 10"
        if is_firefox
        else "SELECT url FROM urls WHERE hidden = 0 AND last_visit_time > 0 "
        "ORDER BY last_visit_time DESC LIMIT 10"
    )
    try:
        conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True, timeout=1.0)
        try:
            rows = [row[0] for row in conn.execute(query).fetchall()]
        finally:
            conn.close()
    except Exception:
        return []
    for url in session.restorable(rows):
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if host in _INTERNAL_HISTORY_HOSTS or "/__ph_overlay__" in (parsed.path or ""):
            continue
        return [url]
    return []


async def restore_tabs(context: Any, urls: list[str]) -> int:
    """Reopen saved tabs: the first in the existing blank tab, the rest in new ones."""
    urls = session.restorable(urls)
    if not urls:
        return 0
    first = context.pages[0] if context.pages else await context.new_page()
    pages = [first] + [await context.new_page() for _ in urls[1:]]

    async def go(page: Any, url: str) -> None:
        for attempt in range(2):
            try:
                await page.goto(url, wait_until="commit", timeout=30_000)
                return
            except Exception:
                if page.is_closed() or attempt == 1:
                    return
                await asyncio.sleep(0.5)

    await asyncio.gather(*(go(p, u) for p, u in zip(pages, urls, strict=True)))
    with contextlib.suppress(Exception):
        await pages[0].bring_to_front()
    return len(urls)


def _same_page(a: str, b: str) -> bool:
    return a.rstrip("/") == b.rstrip("/")


async def open_start_tabs(context: Any, urls: list[str]) -> int:
    """Trang mở sẵn: open each page the profile asks for that is not already
    open (restored tabs count), the first one in a blank tab if there is one."""
    open_now = _open_urls(context)
    todo = [u for u in session.restorable(urls) if not any(_same_page(u, o) for o in open_now)]
    if not todo:
        return 0
    blank = next((p for p in context.pages if not p.is_closed() and p.url in ("about:blank", "", "chrome://newtab/")), None)
    pages = [blank or await context.new_page()] + [await context.new_page() for _ in todo[1:]]

    async def go(page: Any, url: str) -> None:
        with contextlib.suppress(Exception):
            await page.goto(url, wait_until="commit", timeout=15_000)

    await asyncio.gather(*(go(p, u) for p, u in zip(pages, todo, strict=True)))
    return len(todo)


async def snapshot_tabs(
    context: Any,
    profile_dir: str,
    stop: asyncio.Event,
    *,
    ready_event: asyncio.Event | None = None,
    on_saved: Callable[[list[str]], None] | None = None,
) -> None:
    """Save open tabs immediately on main-frame navigation and periodically until `stop`."""
    if ready_event is not None and not ready_event.is_set() and not stop.is_set():
        w_ready = asyncio.ensure_future(ready_event.wait())
        w_stop = asyncio.ensure_future(stop.wait())
        _done, pending = await asyncio.wait({w_ready, w_stop}, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        if stop.is_set():
            return

    last: list[str] = []
    page_listeners: list[tuple[Any, Any]] = []

    def save_now() -> None:
        nonlocal last
        urls = session.restorable(_open_urls(context))
        if urls and urls != last and session.save(profile_dir, urls):
            last = urls
            if on_saved is not None:
                on_saved(urls)

    def attach_page(page: Any) -> None:
        if not hasattr(page, "on"):
            return

        def on_nav(frame: Any) -> None:
            if not stop.is_set() and frame == getattr(page, "main_frame", frame):
                save_now()

        with contextlib.suppress(Exception):
            page.on("framenavigated", on_nav)
            page_listeners.append((page, on_nav))

    for p in list(getattr(context, "pages", []) or []):
        attach_page(p)
    ctx_has_on = hasattr(context, "on")
    if ctx_has_on:
        with contextlib.suppress(Exception):
            context.on("page", attach_page)

    try:
        save_now()
        while not stop.is_set():
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=TAB_SNAPSHOT_SECONDS)
            if stop.is_set():
                return
            save_now()
    finally:
        if ctx_has_on and hasattr(context, "remove_listener"):
            with contextlib.suppress(Exception):
                context.remove_listener("page", attach_page)
        for page, on_nav in page_listeners:
            if hasattr(page, "remove_listener"):
                with contextlib.suppress(Exception):
                    page.remove_listener("framenavigated", on_nav)


# --- probe page served on loopback (a secure context) -----------------------


class ProbeServer:
    """Serves the probe page on 127.0.0.1 inside the container.

    http://127.0.0.1 is a potentially trustworthy origin (W3C Secure Contexts),
    so permission-gated APIs such as geolocation behave as on an https site.
    Production also runs the HTTPS probe on the user's domain (CLOUD_SYNC_DESIGN §3).
    """

    def __init__(self) -> None:
        self._runner: web.AppRunner | None = None
        self.port = 0

    async def start(self) -> ProbeServer:
        app = web.Application()

        async def page(_request: web.Request) -> web.Response:
            return web.Response(text=PROBE_HTML, content_type="text/html", headers={"Cache-Control": "no-store"})

        async def headers(request: web.Request) -> web.Response:
            return web.json_response({k.lower(): v for k, v in request.headers.items()})

        app.router.add_get("/probe", page)
        app.router.add_get("/headers", headers)
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]
        return self

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/probe"

    async def stop(self) -> None:
        if self._runner:
            await self._runner.cleanup()


# --- the runner -----------------------------------------------------------


class Runner:
    def __init__(self, spec: dict[str, Any]) -> None:
        self.spec = spec
        self.identity = Identity.from_canonical(spec["identity"])
        loc = spec.get("location_override")
        if isinstance(loc, dict) and (loc.get("timezone") or loc.get("locale")):
            tz = str(loc.get("timezone") or self.identity.timezone).strip()
            lc = str(loc.get("locale") or self.identity.locale).strip()
            self.launch_identity = Identity.from_canonical(
                patch_identity_location(self.identity.engine, self.identity.canonical(), timezone=tz, locale=lc)
            )
        else:
            self.launch_identity = self.identity
        self.provider = get_provider(self.identity.engine)
        proxy = spec.get("proxy")
        self.proxy = ProxyConfig(**proxy) if proxy else None
        self.profile_dir = Path(spec.get("profile_dir") or "/run/ph/profile")
        # Desktop mode (ADR-006): a real window on the person's own screen; the
        # screen, fonts and scrollbars are the machine's, so there is no X
        # display to size and no work area to publish.
        self.desktop = spec.get("host") == "desktop"
        if self.desktop:
            global _NATIVE
            _NATIVE = True
            offscreen = spec.get("window") == "offscreen" and PF.deployment() == "dev"  # DEV tests only
            self.display = "desktop-offscreen" if offscreen else "desktop"
        else:
            self.display = spec.get("display") or os.environ.get("DISPLAY") or None
        self.token = spec.get("control_token") or secrets.token_urlsafe(24)
        self.page_control = bool(spec.get("page_control", False))
        self.overlay = spec.get("overlay")
        if self.overlay is not None and self.overlay.get("format") != OVERLAY_FORMAT:
            raise ValueError(f"unsupported overlay format {self.overlay.get('format')}")
        self.restore = bool(spec.get("restore_tabs", True))
        self.start_urls = [u for u in (spec.get("start_urls") or []) if isinstance(u, str)][:10]
        self._last_tabs: list[str] = []
        # D3 (runtime/portable.py): restored from a full another machine wrote (a transfer), so the
        # machine-bound cookie store is dropped and the saved copy loaded; and cookies imported
        # from a file, loaded after it (they are the newest).
        self.foreign_machine = self.desktop and bool(spec.get("foreign_machine"))
        self.cookie_import = [c for c in (spec.get("cookie_import") or []) if isinstance(c, dict)][:5000]
        self.cookies_loaded: dict[str, Any] | None = None
        self.context: Any = None
        self.state = "starting"
        self.started_at = time.time()
        self.closing = asyncio.Event()
        self.closed = asyncio.Event()
        self.stop_result: dict[str, Any] | None = None
        self._close_lock = asyncio.Lock()
        self.closed_flag = threading.Event()
        self._start_task: asyncio.Task | None = None
        self._controller: Any = None
        self._remote: Any = None
        self.overlay_result: dict[str, Any] | None = None
        self.mode = spec.get("mode", "managed")
        if self.mode not in ("managed", "unmanaged_spike"):
            raise GrantError("bad_mode")
        self.deployment = PF.deployment()
        if self.mode == "unmanaged_spike" and self.deployment != "dev":
            raise GrantError("unmanaged_outside_dev")  # outside DEV every launch is managed
        # Managed: no network until the agent attaches it after the browser started
        # and any overlay was applied and verified; then the proxy preflight, which
        # a managed spec must carry (V4-04, V5-04, REVIEW_V6 §5).
        self.network_gate = self.mode == "managed"
        self.network_ready = asyncio.Event()
        raw_preflight = spec.get("preflight")
        # A launch with no proxy (ADR-007) still probes; the agent marks the spec
        # {"mode": "direct"} and the runner then expects no egress list. Any other spec keeps
        # the original contract, so a managed launch without a proxy and without that mark
        # is still refused.
        direct_probe = isinstance(raw_preflight, dict) and raw_preflight.get("mode") == "direct"
        self.preflight = (PF.parse(raw_preflight, deployment_name=self.deployment, direct=direct_probe)
                          if self.mode == "managed" or raw_preflight is not None else None)
        self.preflight_result: dict[str, Any] | None = None
        self.grant: GrantState | None = None
        if self.mode == "managed":
            if not spec.get("runtime_id") or not isinstance(spec.get("grant"), dict):
                raise GrantError("missing")  # a managed launch never runs without a grant
            self.grant = GrantState(str(spec["runtime_id"]), kernel_boot_id())
            self.grant.accept(spec["grant"])

    @property
    def deadman(self) -> bool:
        return self.grant is not None

    def _record_tabs(self, urls: list[str]) -> None:
        self._last_tabs = list(urls)

    def _saved_tabs(self) -> list[str]:
        if isinstance(self.overlay, dict):
            ov_tabs = session.restorable((self.overlay.get("state") or {}).get("tabs") or [])
            if ov_tabs:
                return ov_tabs
        file_tabs = session.load(str(self.profile_dir))
        if file_tabs:
            return file_tabs
        return _recent_history_urls(self.profile_dir, self.identity.engine)

    # -- control API --

    def _check(self, request: web.Request) -> None:
        if not secrets.compare_digest(request.headers.get(TOKEN_HEADER, ""), self.token):
            raise web.HTTPUnauthorized(text='{"error":"unauthorized"}', content_type="application/json")

    async def h_health(self, request: web.Request) -> web.Response:
        self._check(request)
        pages = len(_open_urls(self.context)) if self.context is not None else 0
        return web.json_response(
            {
                "state": self.state,
                "engine": self.identity.engine,
                "build": self.provider.build.id,
                "identity_checksum": self.identity.checksum,
                "pages": pages,
                "uptime_s": round(time.time() - self.started_at, 1),
                "grant_remaining_s": (
                    round(self.grant.remaining(), 1) if self.grant and self.grant.deadline else None
                ),
                "mode": self.mode,
                "diagnostics": self.provider.diagnostics(),
            }
        )

    async def h_observe(self, request: web.Request) -> web.Response:
        self._check(request)
        if self.context is None or self.state != "running":
            return web.json_response({"error": "not running"}, status=409)
        body = await request.json() if request.can_read_body else {}
        probe = None
        url = body.get("probe_url")
        if not url:
            probe = await ProbeServer().start()
            url = probe.url
        page = await self.context.new_page()
        try:
            if self.identity.engine in ("fingerprint_chromium", "aliasmode_chromium", "chromaphore_chromium") and self.identity.geolocation:
                from urllib.parse import urlsplit

                parts = urlsplit(url)
                # Grant only the probe origin; real sites still ask the operator.
                await self.context.grant_permissions(
                    ["geolocation"], origin=f"{parts.scheme}://{parts.netloc}"
                )
            await page.goto(url, wait_until="load", timeout=30_000)
            await page.wait_for_function("document.title === 'ph-probe-done'", timeout=30_000)
            raw = await page.locator("#result").inner_text()
            observed = json.loads(raw)
        finally:
            await close_page(page)
            if probe:
                await probe.stop()
        return web.json_response(
            {
                "origin": url.split("/probe")[0],
                "observed": observed,
                "expected": {k: v for k, v in self.provider.expected_observation(self.launch_identity).items()
                             if not (self.desktop and k.startswith("screen."))},
            }
        )

    async def h_overlay(self, request: web.Request) -> web.Response:
        self._check(request)
        if self.context is None or self.state != "running":
            return web.json_response({"error": "not running"}, status=409)
        state = await self.context.storage_state(indexed_db=True)
        tabs = session.restorable(_open_urls(self.context)) or list(self._last_tabs)
        if tabs:
            state["tabs"] = tabs
        return web.json_response({"format": "storage-state/v1", "state": state})

    async def h_close(self, request: web.Request) -> web.Response:
        self._check(request)
        result = await self.close("requested")
        return web.json_response(result)

    async def h_network(self, request: web.Request) -> web.Response:
        """The agent attached the network (after STARTED): go on to preflight."""
        self._check(request)
        self.network_ready.set()
        return web.json_response({"state": self.state})

    async def h_sandbox(self, request: web.Request) -> web.Response:
        self._check(request)
        report = sandbox_report(self.profile_dir)
        if self.identity.engine in ("fingerprint_chromium", "aliasmode_chromium", "chromaphore_chromium") and self.context is not None and self.state == "running":
            page = await self.context.new_page()
            try:
                await page.goto("chrome://sandbox", timeout=10_000)
                report["chrome_sandbox_page"] = (await page.inner_text("body"))[:3000]
            except Exception as e:  # noqa: BLE001 - diagnostic only
                report["chrome_sandbox_page"] = f"unavailable: {type(e).__name__}"
            finally:
                await close_page(page)
        return web.json_response(report)

    async def h_remote(self, request: web.Request) -> web.StreamResponse:
        self._check(request)
        if self._remote is None:
            from .remote_stream import RemoteController

            self._remote = RemoteController(self)
        return await self._remote.handle_ws(request)

    async def h_paste(self, request: web.Request) -> web.Response:
        self._check(request)
        if self.context is None or self.state != "running":
            return web.json_response({"error": "not running"}, status=409)
        body = await request.json() if request.can_read_body else {}
        text = body.get("text")
        if not isinstance(text, str) or not text:
            return web.json_response({"error": "text required"}, status=400)
        if self._remote is None:
            from .remote_stream import RemoteController

            self._remote = RemoteController(self)
        await self._remote.paste_text(text)
        return web.json_response({"ok": True})

    async def h_grant(self, request: web.Request) -> web.Response:
        """Renew the deadman grant: an absolute deadline on this kernel's boot
        clock, computed by the agent from the time it SENT the renewal
        (CLOUD_SYNC_DESIGN §5.6). Stale, foreign or malformed grants are refused
        and leave the current one in force."""
        self._check(request)
        if self.grant is None:
            return web.json_response({"accepted": False, "reason": "unmanaged"}, status=409)
        try:
            body = await request.json()
        except ValueError:
            body = None
        try:
            self.grant.accept(body)
        except GrantError as e:
            if e.code == "expired":
                # Once the grant ran out (e.g. the container was paused), nothing
                # revives it: the deadman stops the browser.
                asyncio.ensure_future(self.close("deadman", may_be_clean=False))
            return web.json_response({"accepted": False, "reason": e.code, "sequence": self.grant.sequence},
                                     status=409)
        return web.json_response({"accepted": True, "sequence": self.grant.sequence})

    async def serve_control(self) -> web.AppRunner:
        app = web.Application(client_max_size=8 * 1024 * 1024)
        app.router.add_get("/ph/health", self.h_health)
        app.router.add_post("/ph/observe", self.h_observe)
        app.router.add_post("/ph/overlay", self.h_overlay)
        app.router.add_post("/ph/close", self.h_close)
        app.router.add_post("/ph/grant", self.h_grant)
        app.router.add_post("/ph/network", self.h_network)
        app.router.add_get("/ph/sandbox", self.h_sandbox)
        app.router.add_get("/ph/remote", self.h_remote)
        app.router.add_post("/ph/paste", self.h_paste)
        if self.page_control:
            # FoxProfile's page-control server (navigate/evaluate/...), for
            # TEST-SITE spikes only; Phase 1 never exposes it to operators.
            async def action(request: web.Request) -> web.Response:
                self._check(request)
                if self.context is None or self.state != "running":
                    return web.json_response({"ok": False, "error": "not running"}, status=409)
                if self._controller is None:
                    self._controller = page_control.PageController(self.context)
                body = await request.json()
                try:
                    result = await self._controller.dispatch(body.get("action", ""), body.get("params") or {})
                except page_control.ControlError as e:
                    return web.json_response({"ok": False, "error": str(e)}, status=400)
                except Exception as e:
                    return web.json_response({"ok": False, "error": _compact(e)}, status=422)
                return web.json_response({"ok": True, "result": result})

            app.router.add_post("/ph/page", action)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        port = int(self.spec.get("control_port", 9300))
        # On a desktop only this machine's agent may reach it.
        host = "127.0.0.1" if self.desktop else self.spec.get("control_host", "0.0.0.0")
        site = web.TCPSite(runner, host, port)
        await site.start()
        if port == 0:
            port = runner.addresses[0][1]
        say("CONTROL", {"port": port})
        return runner

    # -- lifecycle --

    async def close(self, reason: str, may_be_clean: bool = True) -> dict[str, Any]:
        """Every close (agent request, signal, deadman, crash, failed launch) goes
        through one barrier: a pending startup is cancelled and must settle
        before anything is declared. Only a requested close of a RUNNING
        runtime can be clean; a close during startup never writes a receipt
        (V5-01). If the startup cannot be shown to have stopped, the container
        ends unclean instead of declaring anything."""
        async with self._close_lock:
            if self.stop_result is not None:
                return self.stop_result
            clean_allowed = may_be_clean and self.state == "running"
            self.state = "closing"
            self.closing.set()
            if not await self._settle_startup():
                self._abort_unsettled(reason)
            if self.context is not None and self.restore and clean_allowed:
                urls = session.restorable(_open_urls(self.context)) or list(self._last_tabs)
                if urls:
                    session.save(str(self.profile_dir), urls)
            if self.context is not None and clean_allowed and self.desktop:
                await self._save_portable_cookies(keep_on_error=True)
            say("CLOSE_STEP", {"step": "stopping_browser", "reason": reason})
            if self._remote is not None:
                with contextlib.suppress(Exception):
                    await self._remote.shutdown()
            try:
                result = await asyncio.wait_for(self.provider.stop(), timeout=CLOSE_TIMEOUT_S)
            except Exception as e:  # noqa: BLE001 - a stop that hangs or fails is an unclean stop
                result = StopResult(clean=False, browser_exited=False, detail=f"stop failed: {type(e).__name__}")
            self.context = None
            leftover: list[int] = []
            for _ in range(100 if self.desktop else 50):  # the browser may take a moment to reap its children
                leftover = browser_processes(self.profile_dir)
                if not leftover:
                    break
                await asyncio.sleep(0.1)
            killed = 0
            if leftover and self.desktop and (result.clean or reason == "user_closed_window") and _only_crashpad_leftovers(leftover):
                for pid in leftover:
                    _kill_pid(pid)
                    killed += 1
                for _ in range(20):
                    leftover = browser_processes(self.profile_dir)
                    if not leftover:
                        break
                    await asyncio.sleep(0.1)
            say("CLOSE_STEP", {"step": "browser_stopped", "clean": result.clean, "leftover": len(leftover)})
            clean = (result.clean or (reason == "user_closed_window" and self.desktop)) and clean_allowed and not leftover
            if leftover:
                for pid in leftover:  # whatever the outcome, nothing of the browser keeps running
                    _kill_pid(pid)
                    killed += 1
            if clean:
                # The browser is gone, so remaining lock entries are stale.
                for name in self.provider.lock_files(self.profile_dir):
                    with contextlib.suppress(OSError):
                        (self.profile_dir / name).unlink()
                receipt = {
                    "receipt_version": 1,
                    "clean": True,
                    "reason": reason,
                    "closed_at": time.time(),
                    "runtime_id": self.spec.get("runtime_id"),
                    "profile_id": self.spec.get("profile_id"),
                    "fencing_token": self.spec.get("fencing_token"),
                    "engine": self.identity.engine,
                    "build": self.provider.build.id,
                    "identity_checksum": self.identity.checksum,
                    "boot_id": kernel_boot_id(),
                }
                write_atomic(self.profile_dir / CLEAN_MARKER, json.dumps(receipt, sort_keys=True).encode())
            self.stop_result = {
                "reason": reason,
                "clean": clean,
                "browser_exited": result.browser_exited,
                "leftover_processes": len(leftover),
                "killed_leftovers": killed,
                "lock_files": result.lock_files,
                "detail": result.detail,
                "startup_settled": True,
            }
            self.state = "closed"
            say("CLOSED", self.stop_result)
            self.closed.set()
            self.closed_flag.set()
            return self.stop_result

    async def _settle_startup(self) -> bool:
        task = self._start_task
        if task is None or task.done():
            return True
        task.cancel()
        done, _pending = await asyncio.wait({task}, timeout=SETTLE_TIMEOUT_S)
        return bool(done)

    def _abort_unsettled(self, reason: str) -> None:
        """The startup did not stop: kill what exists and end the container
        (the runner is PID 1). No CLOSED, no receipt."""
        say("DEADMAN", {"reason": "startup did not settle", "close_reason": reason})
        for pid in browser_processes(self.profile_dir):
            _kill_pid(pid)
        os._exit(6)

    async def deadman_loop(self) -> None:
        """Runs from the first moment, startup included: when the grant lapses,
        the close barrier cancels the startup and stops whatever started."""
        while not self.closed.is_set():
            await asyncio.sleep(DEADMAN_TICK_S)
            if self.grant is not None and self.grant.expired():
                say("DEADMAN", {"reason": "grant expired", "state": self.state})
                # No clean-close claim: the agent lost the grant, so this is a
                # stop, and the data path is recovery, not a final snapshot.
                await self.close("deadman", may_be_clean=False)
                return

    def hard_watchdog(self) -> None:
        """Independent of the event loop: if the grant is over by more than the
        grace period and the runner has not closed, kill the browser and exit
        (the runner is PID 1, so the container ends with it)."""
        while not self.closed_flag.wait(DEADMAN_TICK_S):
            if self.grant is not None and self.grant.expired(grace_s=HARD_WATCHDOG_GRACE_S):
                say("DEADMAN", {"reason": "hard watchdog", "state": self.state})
                for pid in browser_processes(self.profile_dir):
                    _kill_pid(pid)
                os._exit(5)

    async def _watch_browser_closed(self) -> None:
        # On Windows/macOS, Chromium often keeps background helper processes alive
        # with zero open pages after the user clicks X on the last window, so
        # Playwright's context "close" event never fires. Poll open pages + PIDs
        # and trigger a clean close once all windows are gone.
        empty_ticks = 0
        while not self.closing.is_set():
            await asyncio.sleep(0.5)
            if self.closing.is_set():
                return
            ctx = self.context
            if ctx is None:
                continue
            has_open_page = False
            try:
                pages = list(getattr(ctx, "pages", []) or [])
                has_open_page = any(not p.is_closed() for p in pages)
            except Exception:
                has_open_page = False
            if has_open_page:
                empty_ticks = 0
                continue
            empty_ticks += 1
            if empty_ticks >= 2 or not browser_processes(self.profile_dir):
                may_clean = self.state == "running" and (
                    self.grant is None or not self.grant.expired()
                )
                asyncio.ensure_future(self.close("user_closed_window", may_be_clean=may_clean))
                return

    def _on_context_close(self, *_: Any) -> None:
        # On a desktop PC, closing the browser window directly with X is a normal user
        # close: persist portable cookies + tabs and seal cleanly unless the grant expired.
        if not self.closing.is_set():
            if self.desktop and self.state == "running" and (self.grant is None or not self.grant.expired()):
                asyncio.ensure_future(self.close("user_closed_window", may_be_clean=True))
            else:
                asyncio.ensure_future(self.close("browser_closed", may_be_clean=False))

    def _preconditions(self) -> None:
        """Before any browser: the identity's build and schema, the worker class
        and, for a managed launch, the display geometry (V4-04)."""
        self.provider.validate_identity(self.identity)
        if self.launch_identity is not self.identity:
            self.provider.validate_identity(self.launch_identity)
        host_os = "linux"
        if self.desktop:
            from ..vendor.foxprofile.chrome_engine.release import host_os as _host_os

            host_os = _host_os()
        try:
            self.provider.check_compat(self.launch_identity, WorkerClass(id="local", arch=_machine_arch(), host_os=host_os))
        except IncompatibleWorker as e:
            raise LaunchFailure("worker_unsupported", str(e)) from e
        if self.desktop:
            return  # the machine's own screen: nothing to size (ADR-006)
        if self.grant is not None and hasattr(self.provider, "display_geometry"):
            w, h = self.provider.display_geometry(self.launch_identity)
            got = os.environ.get("PH_SCREEN")
            if got != f"{w}x{h}":
                raise LaunchFailure("display_mismatch", f"X screen is {got or 'unset'}, identity needs {w}x{h}")
        if self.display and self.identity.engine in ("fingerprint_chromium", "aliasmode_chromium", "chromaphore_chromium"):
            # Chromium takes screen.availHeight from the X work area; Xvfb has no
            # taskbar, so publish the one the target OS has (runtime/workarea.py).
            # Camoufox pins its own avail size in the identity.
            from .workarea import set_workarea

            w, h = (self.provider.display_geometry(self.launch_identity) if hasattr(self.provider, "display_geometry")
                    else (1920, 1080))
            try:
                set_workarea(self.display, w, h, self.launch_identity.target_os)
            except OSError as e:
                raise LaunchFailure("display_workarea", str(e)) from e

    async def _launch(self) -> None:
        self._preconditions()
        dropped = self._drop_machine_bound_store() if self.foreign_machine else []
        if self.overlay is not None:
            await self._apply_phase()
        if self.launch_identity.engine != "aliasmode_firefox" and self.launch_identity.locale:
            sync_chromium_locale_prefs(self.profile_dir, self.launch_identity.locale)
        say("OPEN_STEP", {"pct": 60, "step": "launch_browser", "message": "Đang khởi động nhân trình duyệt & nạp cấu hình..."})
        self.context = await self.provider.start(self.launch_identity, self.profile_dir, self.proxy, self.display)
        self.context.on("close", self._on_context_close)  # crash handling from the first moment
        await self._load_cookies(dropped)
        if self.cookies_loaded:
            say("OPEN_STEP", {"pct": 66, "step": "cookies_loaded", "message": "Đã nạp cookie & dữ liệu phiên."})

    # -- cookies that move (D3, runtime/portable.py) --

    async def _save_portable_cookies(self, *, keep_on_error: bool = False) -> None:
        """Desktop: the session's cookies, decrypted, beside the machine-bound
        store; the snapshot seals them with the rest of the profile. When they
        cannot be read there is no copy at all unless keep_on_error is set."""
        path = self.profile_dir / portable.FILE
        try:
            cookies = await asyncio.wait_for(self.context.cookies(), timeout=30)
            write_atomic(path, json.dumps({"format": portable.FORMAT, "machine": self.spec.get("machine_id"),
                                           "saved_at": time.time(), "cookies": cookies}).encode())
        except Exception as e:  # noqa: BLE001 - the close goes on; a transfer then has no cookies to bring
            if not keep_on_error:
                with contextlib.suppress(OSError):
                    path.unlink()
            say("WARN", {"portable_cookies": f"not saved: {type(e).__name__}"})

    async def _periodic_portable_cookies(self) -> None:
        """Keep ph-cookies.json fresh while running so closing the Chrome window directly keeps cookies."""
        while not self.closing.is_set():
            if self.context is not None and self.state == "running":
                await self._save_portable_cookies(keep_on_error=True)
            try:
                await asyncio.wait_for(self.closing.wait(), timeout=5)
                break
            except asyncio.TimeoutError:
                continue

    def _drop_machine_bound_store(self) -> list[str]:
        """The cookie store another machine encrypted (Windows DPAPI) and the key
        it wrapped in Local State: unreadable here, so the browser starts a new
        store with this machine's key and the saved copy fills it."""
        dropped = []
        for rel in portable.COOKIE_STORE:
            p = self.profile_dir / rel
            if p.exists():
                p.unlink()
                dropped.append(rel)
        state = self.profile_dir / "Local State"
        if state.exists():
            data = json.loads(state.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.pop("os_crypt", None) is not None:
                write_atomic(state, json.dumps(data).encode())
                dropped.append("Local State:os_crypt")
        return dropped

    async def _load_cookies(self, dropped: list[str]) -> None:
        """After the browser starts, before the network gate opens: the saved copy
        (a transfer without a newer checkpoint, whose overlay already carries
        them) and then any imported cookies. A copy that should be there and is
        not refuses the launch: the profile would open logged out and its next
        close would save that."""
        saved: list[dict[str, Any]] = []
        if self.foreign_machine and self.overlay is None:
            path = self.profile_dir / portable.FILE
            try:
                doc = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                raise LaunchFailure("cookies_not_loaded", f"saved cookies unreadable: {type(e).__name__}") from e
            if doc.get("format") != portable.FORMAT or not isinstance(doc.get("cookies"), list):
                raise LaunchFailure("cookies_not_loaded", "saved cookies have an unknown format")
            saved = doc["cookies"]
        for batch in (saved, self.cookie_import):
            if batch:
                try:
                    await self.context.add_cookies(batch)
                except Exception as e:
                    raise LaunchFailure("cookies_not_loaded", _compact(e)) from e
        if self.foreign_machine or self.cookie_import:
            self.cookies_loaded = {"dropped": dropped, "saved": len(saved), "imported": len(self.cookie_import)}

    async def _apply_phase(self) -> None:
        """Restore = base full + overlay, in its own short launch (V5-04):

        1. every origin's localStorage and IndexedDB is dropped from the unpacked
           full, so the checkpoint is their only source and nothing deleted
           before it can come back;
        2. the browser starts with service workers blocked (no worker of the
           full can intercept the pages that write the checkpoint) and with no
           network at all (the agent attaches it only after STARTED);
        3. the overlay is applied and read back; the browser closes; the disk is
           checked for storage of any origin the checkpoint does not hold.
        The normal launch follows. Any failure stops the launch."""
        reset = self.provider.reset_web_storage(self.profile_dir)
        self.context = await self.provider.start(self.launch_identity, self.profile_dir, self.proxy, self.display,
                                                 service_workers="block")
        try:
            result = await self.apply_overlay(self.overlay["state"])
        finally:
            stop = await asyncio.wait_for(self.provider.stop(), timeout=CLOSE_TIMEOUT_S)
            self.context = None
        leftover: list[int] = []
        for _ in range(50):
            leftover = browser_processes(self.profile_dir)
            if not leftover:
                break
            await asyncio.sleep(0.1)
        if not stop.clean or leftover:
            raise LaunchFailure("overlay_apply_close_failed", f"apply browser did not exit cleanly ({stop.detail})")
        for name in self.provider.lock_files(self.profile_dir):  # stale after a confirmed exit
            with contextlib.suppress(OSError):
                (self.profile_dir / name).unlink()
        wanted = {o["origin"] for o in self.overlay["state"].get("origins") or []}
        extra = sorted(self.provider.web_storage_origins(self.profile_dir) - wanted)
        if extra:
            raise LaunchFailure("overlay_verify_failed", f"storage on disk for origins the checkpoint lacks: {extra[:5]}")
        self.overlay_result = {**result, "storage_reset": len(reset), "apply_launch": "service_workers=block"}

    async def apply_overlay(self, state: dict[str, Any]) -> dict[str, Any]:
        """Restore = base full (unpacked before launch) + this storage-state
        checkpoint (ADR-003). Cookies, localStorage and IndexedDB become exactly
        the checkpoint's, deletions included, and are read back to prove it.
        It runs before the agent attaches any network (managed launch), so
        nothing — page, tab or service worker — can leave the container while
        it is applied. Encoded values and blocked IndexedDB deletions fail the
        launch rather than restoring a partial state (V5-04)."""
        for origin in state.get("origins") or []:
            for db in origin.get("indexedDB") or []:
                for st in db.get("stores") or []:
                    if any("keyEncoded" in r or "valueEncoded" in r for r in st.get("records") or []):
                        raise LaunchFailure("overlay_unsupported", f"encoded IndexedDB values in {origin['origin']}")
        ctx = self.context
        await ctx.clear_cookies()
        cookies = state.get("cookies") or []
        live_cookies = [c for c in cookies if not _cookie_expired(c, time.time())]
        if live_cookies:
            await ctx.add_cookies(live_cookies)
        wanted = {o["origin"]: o for o in state.get("origins") or []}
        existing: dict[str, list[str]] = {}  # the page lists its own databases (APPLY_ORIGIN_JS)

        async def local(route: Any) -> None:
            await route.fulfill(status=200, content_type="text/html", body="<!doctype html><title>ph-overlay</title>")

        page = await ctx.new_page()
        bypass = "launch option only"
        with contextlib.suppress(Exception):
            # Chromium: "block" stops new registrations but a worker already in the
            # profile still intercepts; bypass it for this page (no-op elsewhere).
            cdp = await ctx.new_cdp_session(page)
            await cdp.send("Network.enable")
            await cdp.send("Network.setBypassServiceWorker", {"bypass": True})
            bypass = "cdp bypass"
        applied: list[str] = []
        read_back: list[dict[str, Any]] = []
        try:
            for origin in sorted(set(wanted) | set(existing)):
                pattern = f"{origin}/**"
                await ctx.route(pattern, local)  # context-wide, so a service worker's fetch is served locally too
                try:
                    await page.goto(f"{origin}/__ph_overlay__", wait_until="load", timeout=15_000)
                    await page.evaluate(APPLY_ORIGIN_JS, {"want": wanted.get(origin) or {},
                                                          "existing": existing.get(origin, []),
                                                          "STEP_MS": IDB_STEP_TIMEOUT_MS})
                    back = await page.evaluate(READ_ORIGIN_JS, {"STEP_MS": IDB_STEP_TIMEOUT_MS})
                    if back["localStorage"] or back["indexedDB"]:
                        read_back.append({"origin": origin, **back})
                except Exception as e:
                    raise LaunchFailure("overlay_apply_failed", f"{origin}: {_compact(e)}") from e
                finally:
                    await ctx.unroute(pattern)
                applied.append(origin)
        finally:
            await close_page(page)
        diffs = overlay_differences(state, {"cookies": await ctx.cookies(), "origins": read_back}, now=time.time())
        if diffs:
            raise LaunchFailure("overlay_verify_failed", "; ".join(diffs[:5]))
        return {"cookies": len(live_cookies), "expired_cookies_skipped": len(cookies) - len(live_cookies),
                "origins": applied, "cleared": sorted(set(existing) - set(wanted)),
                "verified": True, "service_worker_bypass": bypass}

    async def _preflight(self) -> tuple[bool, dict[str, Any]]:
        """The probe through the browser and its proxy before operators get
        control (runtime/preflight.py). A page of its own (about:blank, ready
        when new_page returns; the first page may still be finishing its own
        initial navigation) fetches the probe with redirect "manual": a
        redirect is never followed (V7-01). Every request and response the
        page makes meanwhile is checked too. The page is closed afterwards."""
        pf = self.preflight
        requests: list[str] = []
        responses: list[list[Any]] = []

        def on_request(req: Any) -> None:
            requests.append(req.url)

        def on_response(resp: Any) -> None:
            responses.append([resp.url, resp.status])

        t0 = time.time()
        page: Any = None
        try:
            try:
                page = await asyncio.wait_for(self.context.new_page(), 30)
            except asyncio.TimeoutError:
                return False, {"reason": "probe_error", "error": "new_page timeout (30s)", "ms": round((time.time() - t0) * 1000)}
            page.on("request", on_request)
            page.on("response", on_response)
            timeouts = (pf.timeout_ms, pf.timeout_ms, pf.timeout_ms)
            ok = False
            detail: dict[str, Any] = {}
            for attempt, timeout_ms in enumerate(timeouts):
                requests.clear()
                responses.clear()
                try:
                    result = await asyncio.wait_for(
                        page.evaluate(PROBE_FETCH_JS, {"url": pf.url, "timeoutMs": timeout_ms}),
                        timeout_ms / 1000 + 10,
                    )
                except asyncio.TimeoutError:
                    result = {"error": f"probe evaluate timeout ({timeout_ms}ms)"}
                await asyncio.sleep(0.2)  # let late request/response events arrive
                ok, detail = PF.judge_fetch(pf, {**(result or {}), "requests": requests, "responses": responses})
                if ok or attempt == len(timeouts) - 1:
                    break
                if detail.get("reason") != "probe_error":
                    break
                await asyncio.sleep(0.5)
            return ok, {**detail, "ms": round((time.time() - t0) * 1000)}
        except Exception as e:  # noqa: BLE001
            return False, {"reason": "probe_error", "error": _compact(e, 160), "ms": round((time.time() - t0) * 1000)}
        finally:
            if page is not None:
                with contextlib.suppress(Exception):
                    page.remove_listener("request", on_request)
                    page.remove_listener("response", on_response)
                await close_page(page, 10)

    async def _fail(self, code: str, message: str, exit_code: int) -> int:
        say("LAUNCH_FAILED", {"code": code, "message": message})
        await self.close(f"launch_failed:{code}", may_be_clean=False)
        return exit_code

    async def _wait_network_or_close(self) -> bool:
        waiters = {asyncio.ensure_future(self.network_ready.wait()), asyncio.ensure_future(self.closing.wait())}
        _done, pending = await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
        for t in pending:
            t.cancel()
        return not self.closing.is_set()

    async def _restore_initial_tabs(self, saved_tabs: list[str], done: asyncio.Event) -> tuple[int, int]:
        try:
            restored = await restore_tabs(self.context, saved_tabs) if saved_tabs else 0
            started = await open_start_tabs(self.context, self.start_urls) if self.start_urls else 0
            return restored, started
        finally:
            done.set()

    async def _phases(self) -> int:
        try:
            await self._start_task
        except asyncio.CancelledError:
            await self.closed.wait()  # a close cancelled the start and is stopping what started
            return 3
        except EngineError as e:
            if self.closing.is_set():
                await self.closed.wait()
                return 3
            return await self._fail(getattr(e, "code", "engine_error"), _compact(e), 2)
        except Exception as e:
            if self.closing.is_set():
                await self.closed.wait()
                return 3
            return await self._fail("launch_error", f"{type(e).__name__}: {_compact(e)}", 1)
        if self.closing.is_set():
            await self.closed.wait()
            return 3
        self.state = "started"  # browser_started: not yet operational
        say("STARTED", {"engine": self.identity.engine, "build": self.provider.build.id,
                        "overlay": self.overlay_result, "network_gate": self.network_gate})
        if self.network_gate and not await self._wait_network_or_close():
            await self.closed.wait()
            return 3
        if self.preflight is not None:
            say(
                "OPEN_STEP",
                {
                    "pct": 74,
                    "step": "preflight",
                    "message": "Đang kiểm tra kết nối Proxy & IP đầu ra..." if self.proxy else "Đang kiểm tra kết nối mạng...",
                },
            )
            ok, detail = await self._preflight()
            self.preflight_result = {"ok": ok, **self.preflight.describe(), **detail}
            if not ok:
                return await self._fail("proxy_preflight_failed", json.dumps(detail), 2)
        if not self.context.pages:
            await self.context.new_page()
        saved_tabs = self._saved_tabs() if self.restore else []
        if saved_tabs:
            self._last_tabs = list(saved_tabs)
        ip = (self.preflight_result or {}).get("egress_ip")
        say(
            "OPEN_STEP",
            {
                "pct": 88,
                "step": "restore_tabs",
                "message": (f"Kết nối Proxy OK (IP: {ip}). " if ip else "")
                + ("Đang khôi phục các trang đã mở..." if (saved_tabs or self.start_urls) else "Đang hoàn tất mở trình duyệt..."),
            },
        )
        restore_done = asyncio.Event()
        init_tabs_task: asyncio.Task[tuple[int, int]] | None = None
        restored = 0
        started = 0
        if saved_tabs or self.start_urls:
            init_tabs_task = asyncio.create_task(self._restore_initial_tabs(saved_tabs, restore_done))
            done_set, _ = await asyncio.wait({init_tabs_task}, timeout=8.0)
            if init_tabs_task in done_set and not init_tabs_task.cancelled() and init_tabs_task.exception() is None:
                restored, started = init_tabs_task.result()
            else:
                restored = len(saved_tabs)
        else:
            restore_done.set()
        if self.closing.is_set():
            if init_tabs_task is not None and not init_tabs_task.done():
                init_tabs_task.cancel()
            await self.closed.wait()
            return 3
        self.state = "running"  # operational_ready
        say(
            "READY",
            {
                "engine": self.identity.engine,
                "build": self.provider.build.id,
                "identity_checksum": self.identity.checksum,
                "restored_tabs": restored,
                "start_tabs": started,
                "proxy": self.proxy.display if self.proxy else None,
                # ADR-007: a direct launch records the exit address it actually used.
                "egress_ip": (self.preflight_result or {}).get("egress_ip"),
                "egress_mode": "direct" if self.proxy is None else "proxy",
                "diagnostics": self.provider.diagnostics(),
                "grant_remaining_s": round(self.grant.remaining(), 2) if self.grant and self.grant.deadline else None,
                "overlay": self.overlay_result,
                "preflight": self.preflight_result,
                "cookies": self.cookies_loaded,
            },
        )
        snapshot_task = (
            asyncio.create_task(
                snapshot_tabs(
                    self.context,
                    str(self.profile_dir),
                    self.closing,
                    ready_event=restore_done,
                    on_saved=self._record_tabs,
                )
            )
            if self.restore
            else None
        )
        cookies_task = asyncio.create_task(self._periodic_portable_cookies()) if self.desktop else None
        window_watch_task = asyncio.create_task(self._watch_browser_closed()) if self.desktop else None
        await self.closed.wait()
        if init_tabs_task is not None and not init_tabs_task.done():
            init_tabs_task.cancel()
        if snapshot_task:
            snapshot_task.cancel()
        if cookies_task:
            cookies_task.cancel()
        if window_watch_task:
            window_watch_task.cancel()
        return 0 if self.stop_result and self.stop_result["clean"] else 4

    async def run(self) -> int:
        # A marker from an earlier close must never vouch for this attempt (V4-02):
        # removed before anything else, including the early returns below.
        with contextlib.suppress(FileNotFoundError):
            (self.profile_dir / CLEAN_MARKER).unlink()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            with contextlib.suppress(NotImplementedError):
                loop.add_signal_handler(sig, lambda: asyncio.ensure_future(self.close("signal")))
        if self.grant is not None and self.grant.expired():
            say("LAUNCH_FAILED", {"code": "grant_expired", "message": "grant expired before launch"})
            return 3
        if self.grant is None:
            say("UNMANAGED", {"note": "spike mode: no grant, no deadman, no network gate"})
        else:
            threading.Thread(target=self.hard_watchdog, daemon=True).start()
        # The control API comes up first, so grant renewals reach the deadman
        # while the browser is still starting.
        control_runner = await self.serve_control()
        deadman_task = asyncio.create_task(self.deadman_loop())
        self._start_task = asyncio.create_task(self._launch())
        code = await self._phases()
        deadman_task.cancel()
        # Let the HTTP response of /ph/close go out before the server stops.
        await asyncio.sleep(0.2)
        await control_runner.cleanup()
        return code


def _records(db: dict[str, Any]) -> dict[str, list]:
    def norm(st: dict[str, Any], r: dict[str, Any]) -> str:
        inline = bool(st.get("keyPath") or st.get("keyPathArray"))
        return json.dumps({"value": r.get("value")} if inline else {"key": r.get("key"), "value": r.get("value")},
                          sort_keys=True)
    return {st["name"]: sorted(norm(st, r) for r in st.get("records") or []) for st in db.get("stores") or []}


def _cookie_expired(c: dict[str, Any], now: float) -> bool:
    """True when a cookie has a non-session expiry (`expires >= 0`) at or before `now`."""
    exp = c.get("expires")
    return isinstance(exp, (int, float)) and not isinstance(exp, bool) and 0 <= exp <= now


def overlay_differences(wanted: dict[str, Any], actual: dict[str, Any], *, now: float | None = None) -> list[str]:
    """What the browser holds that the checkpoint does not, and the reverse:
    cookies (name/domain/path/value), localStorage and IndexedDB records per origin."""
    diffs: list[str] = []
    check_now = time.time() if now is None else now
    ck = lambda c: (c.get("name"), c.get("domain"), c.get("path"), c.get("value"))  # noqa: E731
    want_list = wanted.get("cookies") or []
    all_want = {ck(c) for c in want_list}
    required_want = {ck(c) for c in want_list if not _cookie_expired(c, check_now)}
    have_c = {ck(c) for c in actual.get("cookies") or []}
    missing = required_want - have_c
    extra = have_c - all_want
    if missing or extra:
        diffs.append(f"cookies differ: missing {len(missing)}, extra {len(extra)}")
    w = {o["origin"]: o for o in wanted.get("origins") or []}
    a = {o["origin"]: o for o in actual.get("origins") or []}
    for origin in sorted(set(w) | set(a)):
        wo, ao = w.get(origin) or {}, a.get(origin) or {}
        wls = {i["name"]: i["value"] for i in wo.get("localStorage") or []}
        als = {i["name"]: i["value"] for i in ao.get("localStorage") or []}
        if wls != als:
            diffs.append(f"{origin}: localStorage differs")
        wdb = {d["name"]: _records(d) for d in wo.get("indexedDB") or []}
        adb = {d["name"]: _records(d) for d in ao.get("indexedDB") or []}
        if wdb != adb:
            gone = sorted(set(adb) - set(wdb))
            diffs.append(f"{origin}: IndexedDB differs" + (f" (still present: {', '.join(gone)})" if gone else ""))
    return diffs


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    raw = sys.stdin.readline()
    try:
        spec = json.loads(raw)
        runner = Runner(spec)
    except GrantError as e:
        say("LAUNCH_FAILED", {"code": f"grant_{e.code}", "message": "a managed launch needs a valid grant"})
        return 3
    except PF.PreflightConfigError as e:
        say("LAUNCH_FAILED", {"code": e.code, "message": _compact(e)})
        return 2
    except Exception as e:
        say("LAUNCH_FAILED", {"code": "identity_invalid" if "identity" in str(e).lower() else "bad_input",
                              "message": _compact(e)})
        return 2
    return asyncio.run(runner.run())


if __name__ == "__main__":
    sys.exit(main())
