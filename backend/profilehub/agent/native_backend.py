"""The desktop agent's backend (ADR-006): the browser runs on the person's own
Mac / Windows PC, in a real window, instead of a container on a Linux worker.

Same contracts as DockerRuntimeBackend, with the machine's own primitives:
- a runtime's "container" is its runner process (`python -m
  profilehub.runtime.runner`, launch spec on stdin, managed mode with the
  grant, the mandatory preflight, any overlay) plus the browser it starts; its
  "volume" is a directory under the state dir, 0700;
- staged restore into a FRESH directory through agent/restore.py, with data
  keys and signed URLs from the coordinator (ADR-005); unpack and pack run in
  their own process with the same checks as in the image; any failure
  discards the directory;
- the runner's control API listens on 127.0.0.1 on a free port, behind its
  token; nothing else on the machine is opened;
- no network gate exists outside a container: the proxy is the browser's only
  route by configuration (proxy bridge, WebRTC policy) and the preflight must
  see the proxy's exit and NOT this machine's own addresses, measured at each
  start, before READY;
- a stop proof needs the operating system to say the runner and every
  process with this profile directory on its command line are gone; a PID is
  only ours if its start time matches the record (never a reused PID). When
  the process table cannot be read the answer is UNKNOWN, as with Docker.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import platform
import queue
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from ..coordinator.store import PresignedStore
from ..runtime.runner import TOKEN_HEADER
from .config import WorkerConfig
from .docker import ContainerState
from .restore import RestoreRefused, open_with_key, plan_from_material, staged_restore
from .runtime_backend import LaunchError, Live

START_TIMEOUT_S = 300


def host_os() -> str:
    from ..vendor.foxprofile.chrome_engine.release import host_os as _host_os

    return _host_os()


def machine_arch() -> str:
    m = platform.machine().lower()
    return {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(m, m)


class NativeRuntimeBackend:
    def __init__(self, cfg: WorkerConfig, coordinator: Any, *, page_control: bool = False,
                 dev_control_dir: Path | None = None) -> None:
        if (dev_control_dir is not None or page_control) and cfg.deployment != "dev":
            raise ValueError("the runner's page API and exposed control tokens are DEV/E2E only")
        self.cfg, self.coord, self.page_control = cfg, coordinator, page_control
        self.dev_control_dir = dev_control_dir
        self.host_os, self.arch = host_os(), machine_arch()
        if self.host_os == "linux":
            raise LaunchError("the native backend is for macOS / Windows desktops; Linux workers use Docker")
        self.live: dict[str, Live] = {}
        self.ports: dict[str, int] = {}
        self.log: list[dict[str, Any]] = []
        self._launch_progress: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._direct_ips_lock = threading.Lock()
        self.exit_event = threading.Event()
        self._direct_ips_cache: tuple[float, list[str]] | None = None
        self.root = cfg.state_dir / "native"
        try:
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        except (PermissionError, FileExistsError) as exc:
            # On Windows a directory created by another account (for example the agent run as
            # SYSTEM during an install) exists but is not ours: mkdir then fails with 183 and the
            # follow-up stat with 5. Say what to do instead of dying in pathlib.
            raise LaunchError(
                f"state_dir {self.root} is not writable by this account ({type(exc).__name__}); "
                "point state_dir at the user's own folder, or run: takeown /f <dir> /r /d y and "
                "icacls <dir> /grant %USERNAME%:(OI)(CI)F /t") from exc
        (cfg.state_dir / "profiles").mkdir(parents=True, exist_ok=True, mode=0o700)

    # -- helpers --

    def _note(self, event: str, **kw: Any) -> None:
        self.log.append({"t": time.time(), "event": event, **kw})

    def _set_progress(
        self,
        profile_id: str,
        *,
        runtime_id: str | None = None,
        pct: int | None = None,
        step: str | None = None,
        message: str | None = None,
        state: str | None = None,
        error: str | None = None,
        reset: bool = False,
    ) -> None:
        if not profile_id:
            return
        with self._lock:
            if reset or profile_id not in self._launch_progress:
                entry: dict[str, Any] = {
                    "profile_id": profile_id,
                    "runtime_id": runtime_id,
                    "pct": 0,
                    "step": step or "prepare",
                    "state": state or "opening",
                    "error": None,
                    "logs": [],
                    "updated_at": time.time(),
                }
                self._launch_progress[profile_id] = entry
            else:
                entry = self._launch_progress[profile_id]
            if runtime_id is not None:
                entry["runtime_id"] = runtime_id
            if pct is not None:
                entry["pct"] = max(int(entry.get("pct") or 0), max(0, min(100, int(pct))))
            if step is not None:
                entry["step"] = step
            if state is not None:
                entry["state"] = state
            if error is not None:
                entry["error"] = error
            if message:
                logs: list[str] = entry["logs"]
                if not logs or logs[-1] != message:
                    logs.append(message)
                    if len(logs) > 12:
                        del logs[:-12]
            entry["updated_at"] = time.time()

    def get_launch_progress(self, profile_id: str) -> dict[str, Any] | None:
        with self._lock:
            entry = self._launch_progress.get(profile_id)
            if entry is None:
                return None
            return {**entry, "logs": list(entry.get("logs") or [])}

    def profile_dir(self, name: str) -> Path:
        return self.cfg.state_dir / "profiles" / name

    def _record_path(self, name: str) -> Path:
        return self.root / f"{name}.json"

    def _record(self, name: str) -> dict[str, Any] | None:
        p = self._record_path(name)
        try:
            return json.loads(p.read_text())
        except FileNotFoundError:
            return None

    def _write_record(self, name: str, data: dict[str, Any]) -> None:
        p = self._record_path(name)
        tmp = p.with_name(f".{p.name}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(data, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)

    def _env(self, *, browser: bool) -> dict[str, str]:
        """The runner's environment: this interpreter's package, the deployment,
        and the engine executable only where a browser must start."""
        env = {k: v for k, v in os.environ.items() if not k.startswith(("PROFILEHUB_", "PH_", "FPCHROMIUM_",
                                                                          "ALIASMODE_", "CHROMAPHORE_"))}
        env["PH_DEPLOYMENT"] = self.cfg.deployment
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[2])
        if browser:
            env["FPCHROMIUM_EXECUTABLE_PATH"] = self.cfg.executables.get("fingerprint_chromium", "")
            env["ALIASMODE_EXECUTABLE_PATH"] = self.cfg.executables.get("aliasmode_chromium", "")
            env["ALIASMODE_FIREFOX_EXECUTABLE_PATH"] = self.cfg.executables.get("aliasmode_firefox", "")
            env["CHROMAPHORE_EXECUTABLE_PATH"] = self.cfg.executables.get("chromaphore_chromium", "")
            try:
                from ..engines import provision

                shardx = provision.installed_verified() or provision.bundled_executable()
            except Exception:
                shardx = None
            if shardx is not None:
                env["SHARDX_EXECUTABLE"] = str(shardx)
        # The identity's font check looks for a Linux host's font names; a desktop
        # shows its own OS's fonts, and the persona is pinned to that OS (ADR-006).
        env["PH_IDENTITY_FONT_CHECK"] = "0"
        return env

    def _python(self, *args: str, input: bytes | str | None = None, timeout: float = 600, binary: bool = False,
                browser: bool = False) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-m", *args], input=input, capture_output=True, timeout=timeout,
                              text=not binary, env=self._env(browser=browser))

    # -- processes --

    def _processes(self, name: str, record: dict[str, Any] | None) -> list[Any]:
        """The runner (by PID and start time) and every process of this user
        with the profile directory on its command line. Raises when the process
        table cannot be read."""
        import psutil

        found: dict[int, Any] = {}
        if record and record.get("pid"):
            try:
                p = psutil.Process(int(record["pid"]))
                if abs(p.create_time() - float(record.get("started", 0))) < 0.01:
                    found[p.pid] = p
                    for child in p.children(recursive=True):
                        found[child.pid] = child
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        target = str(self.profile_dir(name))
        me = psutil.Process()
        user = me.username()
        for proc in psutil.process_iter(["pid", "username", "cmdline"]):
            info = proc.info
            if info["pid"] in found or info["pid"] == me.pid or info.get("username") != user:
                continue
            if any(target in a for a in (info.get("cmdline") or [])):
                found[info["pid"]] = proc
        return [p for p in found.values() if _alive(p)]

    def inspect(self, name: str) -> ContainerState:
        try:
            procs = self._processes(name, self._record(name))
        except Exception:  # noqa: BLE001 - the process table did not answer: no proof on a guess
            return ContainerState.UNKNOWN
        if procs:
            return ContainerState.RUNNING
        return ContainerState.STOPPED if self._record(name) is not None else ContainerState.ABSENT

    def _kill_all(self, name: str) -> tuple[bool, bool]:
        """(anything was running, everything is gone)."""
        import psutil

        try:
            procs = self._processes(name, self._record(name))
        except Exception:  # noqa: BLE001
            return True, False
        for p in procs:
            try:
                p.kill()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
            except psutil.Error:
                return True, False
        _gone, alive = psutil.wait_procs(procs, timeout=10)
        return bool(procs), not alive

    def kill(self, name: str) -> str:
        if self._record(name) is None and self.inspect(name) is ContainerState.ABSENT:
            return "absent"
        ran, gone = self._kill_all(name)
        if not gone:
            return "error"
        return "killed" if ran else "not_running"

    def remove(self, name: str) -> str:
        """Kill (if needed) and forget the runtime; its profile directory stays."""
        had = self._record(name) is not None
        _ran, gone = self._kill_all(name)
        if not gone:
            return "error"
        self._record_path(name).unlink(missing_ok=True)
        return "removed" if had else "absent"

    def list_managed(self, worker_id: str) -> list[tuple[str, str]]:
        return [(p.stem, (json.loads(p.read_text()).get("runtime_id") or "")) for p in self.root.glob("ph-rt-*.json")]

    # -- what the worker reports --

    def image_digests(self) -> dict[str, str]:
        """The engines this machine can run: the executable exists, is the
        pinned build, and its file digest is reported (never a guess)."""
        from ..engines.fingerprint_chromium import BUILD

        out = {}
        exe = self.cfg.executables.get("fingerprint_chromium")
        if exe and Path(exe).is_file() and executable_version(Path(exe)) == BUILD.browser_version:
            digest = hashlib.sha256(Path(exe).read_bytes()).hexdigest()
            out["fingerprint_chromium"] = f"native:{BUILD.browser_version}:sha256:{digest}"
        # ShardX counts only when provisioning verified the archive: the digest reported
        # is the archive's, which is what BUILD pins (review 20/11, item 4).
        try:
            from ..engines import provision
            from ..engines.shardx_chromium import VERSION_BY_ARCH

            verified = provision.installed_verified() or provision.bundled_executable()
            if verified is not None:
                arch = provision.host_arch()
                out["shardx_chromium"] = (f"native:{VERSION_BY_ARCH[arch]}:sha256:"
                                          f"{provision.expected_sha256(arch)}")
        except Exception:  # no engine, no build for this host, unreadable marker: not offered
            pass
        from ..engines.aliasmode_chromium import BUILD as ALIASMODE_BUILD

        aliasmode_exe = self.cfg.executables.get("aliasmode_chromium")
        if aliasmode_exe and Path(aliasmode_exe).is_file() and executable_version(Path(aliasmode_exe)) == ALIASMODE_BUILD.browser_version:
            digest = hashlib.sha256(Path(aliasmode_exe).read_bytes()).hexdigest()
            out["aliasmode_chromium"] = f"native:{ALIASMODE_BUILD.browser_version}:sha256:{digest}"
        from ..engines.aliasmode_firefox import BUILD as ALIASMODE_FF_BUILD

        aliasmode_ff_exe = self.cfg.executables.get("aliasmode_firefox")
        if aliasmode_ff_exe and Path(aliasmode_ff_exe).is_file():
            digest = hashlib.sha256(Path(aliasmode_ff_exe).read_bytes()).hexdigest()
            out["aliasmode_firefox"] = f"native:{ALIASMODE_FF_BUILD.browser_version}:sha256:{digest}"
        from ..engines.chromaphore_chromium import BUILD as CHROMAPHORE_BUILD

        chromaphore_exe = self.cfg.executables.get("chromaphore_chromium")
        if chromaphore_exe and Path(chromaphore_exe).is_file():
            digest = hashlib.sha256(Path(chromaphore_exe).read_bytes()).hexdigest()
            out["chromaphore_chromium"] = f"native:{CHROMAPHORE_BUILD.browser_version}:sha256:{digest}"
        return out

    def cpu_count(self) -> int | None:
        return os.cpu_count()

    # -- the agent's RuntimeBackend --

    def prepare(self, runtime_id: Any, material: dict[str, Any]) -> None:
        if material["engine"] not in ("fingerprint_chromium", "shardx_chromium", "aliasmode_chromium", "aliasmode_firefox", "chromaphore_chromium"):
            raise LaunchError(f"{material['engine']} does not run on a desktop agent")
        with self._lock:
            self.live[str(runtime_id)] = Live(material)
        self._set_progress(
            str(material.get("profile_id") or ""),
            runtime_id=str(runtime_id),
            pct=18,
            step="prepare",
            state="opening",
            message="Đã nhận yêu cầu mở trên máy chạy...",
            reset=True,
        )

    def create(self, h: Any) -> None:
        """Staged restore into a fresh profile directory; the runtime is recorded
        (created, not started) before any process exists."""
        live = self.live[str(h.grant.runtime_id)]
        m = live.material
        engine, directory = m["engine"], self.profile_dir(h.name)
        restore = m["restore"]
        plan = plan_from_material(restore)
        store = PresignedStore(self.coord.presign)

        def fetch(snap: dict[str, Any]) -> bytes:
            return open_with_key(store.get(snap["object_key"]), snap, dek=restore["keys"][str(snap["snapshot_id"])],
                                 workspace_id=restore["workspace_id"], profile_id=plan.profile_id,
                                 identity_version=plan.identity_version)

        def prepare_empty() -> None:
            shutil.rmtree(directory, ignore_errors=True)
            directory.mkdir(parents=True, mode=0o700)

        def unpack(tar: bytes) -> dict[str, Any]:
            self._set_progress(
                str(m.get("profile_id") or ""),
                pct=44,
                step="unpack",
                message="Đang giải nén dữ liệu trình duyệt...",
            )
            r = self._python("profilehub.runtime.snapshot", "unpack", engine, str(directory), input=tar, binary=True)
            err = r.stderr.decode("utf-8", "replace").strip()
            manifest = json.loads(err.splitlines()[-1]) if err else {}
            if r.returncode != 0:
                raise RestoreRefused(f"unpack refused: {manifest.get('error', err[-200:])}")
            return manifest

        def discard() -> None:
            shutil.rmtree(directory, ignore_errors=True)

        self._set_progress(
            str(m.get("profile_id") or ""),
            pct=30,
            step="restore",
            message="Đang tải dữ liệu phiên từ Telegram...",
        )
        try:
            out = staged_restore(plan, fetch=fetch, prepare_empty=prepare_empty, unpack=unpack, discard=discard,
                                 expect_identity=m["identity_checksum"])
        except Exception as exc:
            self._set_progress(
                str(m.get("profile_id") or ""),
                state="error",
                error=str(exc)[:200],
                message=f"Lỗi tải dữ liệu phiên: {str(exc)[:140]}",
            )
            raise
        finally:
            store.close()
        self._set_progress(
            str(m.get("profile_id") or ""),
            pct=52,
            step="restored",
            message="Đã khôi phục dữ liệu phiên thành công.",
        )
        live.overlay = out.get("overlay_spec")
        live.foreign_machine = self._written_elsewhere(directory)
        self._write_record(h.name, {"runtime_id": str(h.grant.runtime_id), "state": "created",
                                    "profile_dir": str(directory)})
        self._note("restored", runtime=str(h.grant.runtime_id), head=out["head"], overlay=out["overlay"])

    def _written_elsewhere(self, directory: Path) -> bool:
        """The restored full was closed on another machine (a transfer, D3): its
        cookie store is bound to that machine, so the runner loads the saved
        copy instead (runtime/portable.py). A full from before D3 has no copy
        and no machine to compare: it is taken as this machine's."""
        from ..runtime import portable

        try:
            machine = json.loads((directory / portable.FILE).read_text(encoding="utf-8")).get("machine")
        except (OSError, ValueError):
            return False
        return bool(machine) and machine != self.cfg.worker_id

    def direct_ips(self) -> list[str]:
        """This machine's own public addresses, measured now (they change with
        the network). The preflight then refuses a launch whose traffic leaves
        from one of them. DEV fixture: the probe is only reachable through the
        test proxy, so nothing to measure."""
        if self.cfg.preflight_scope != "production":
            return []
        with self._lock:
            cached = self._direct_ips_cache
        if cached is not None and (time.monotonic() - cached[0]) < 300.0:
            return list(cached[1])
        with self._direct_ips_lock:
            with self._lock:
                cached = self._direct_ips_cache
            if cached is not None and (time.monotonic() - cached[0]) < 300.0:
                return list(cached[1])
            urls = [self.cfg.preflight_url]
            fallback = "https://api4.ipify.org?format=json"
            if fallback not in urls:
                urls.append(fallback)
            last_err: Exception | None = None
            ip: str | None = None
            for attempt in range(2):
                for url in urls:
                    req = urllib.request.Request(url, headers={"Cache-Control": "no-store"})
                    try:
                        with urllib.request.urlopen(req, timeout=5) as r:  # TLS verified (default context)
                            got = json.loads(r.read()).get("ip")
                        if isinstance(got, str) and got:
                            ip = got
                            break
                    except (urllib.error.URLError, TimeoutError, ValueError) as e:
                        last_err = e
                if ip:
                    break
                if attempt == 0:
                    time.sleep(0.5)
            if not ip:
                if last_err is not None:
                    raise LaunchError(f"cannot measure this machine's own address: {type(last_err).__name__}") from last_err
                raise LaunchError("the probe did not return this machine's address")
            ips = [ip]
            with self._lock:
                self._direct_ips_cache = (time.monotonic(), ips)
            return ips

    def on_waiting_slot(self, h: Any) -> None:
        live = self.live.get(str(h.grant.runtime_id))
        if live is None:
            return
        self._set_progress(
            str(live.material.get("profile_id") or ""),
            pct=54,
            step="queued_local",
            message="Đang chờ lượt khởi động trên máy...",
        )

    def direct_preflight(self) -> dict[str, Any]:
        """The probe spec for a launch with no proxy: measure, do not compare (ADR-007)."""
        return {"url": self.cfg.preflight_url, "scope": self.cfg.preflight_scope, "mode": "direct"}

    def start(self, h: Any, grant: dict[str, Any]) -> bool:
        import psutil

        live = self.live[str(h.grant.runtime_id)]
        m = live.material
        # ADR-007: a profile may have no proxy (allow_direct_egress). Then the browser goes
        # straight out, and `m["proxy"].items()` was an AttributeError at launch.
        proxy = {k: v for k, v in m["proxy"].items() if k != "expected_ip"} if m.get("proxy") else None
        spec = {"identity": m["identity"], "proxy": proxy, "control_token": live.token, "page_control": self.page_control,
                "restore_tabs": True, "control_port": 0, "runtime_id": str(h.grant.runtime_id),
                "profile_id": str(m["profile_id"]), "fencing_token": h.grant.fencing_token, "grant": grant,
                # With a proxy: the probe must see that proxy's exit. Without one: the probe
                # still runs and its answer is what the audit records.
                "preflight": (self.cfg.preflight(m["proxy"].get("expected_ip"), self.direct_ips())
                              if m.get("proxy") else self.direct_preflight()),
                "start_urls": list(m.get("start_urls") or []), "host": "desktop",
                "profile_dir": str(self.profile_dir(h.name)), "window": self.cfg.window,
                "machine_id": self.cfg.worker_id, "foreign_machine": getattr(live, "foreign_machine", False),
                "cookie_import": list(m.get("cookie_import") or [])}
        if live.overlay is not None:
            spec["overlay"] = live.overlay
        if m.get("location_override"):
            spec["location_override"] = m["location_override"]
        flags: dict[str, Any] = {}
        if os.name == "nt":
            flags["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        else:
            flags["start_new_session"] = True
        self._set_progress(
            str(m.get("profile_id") or ""),
            pct=56,
            step="spawning",
            message="Đang khởi chạy tiến trình trình duyệt...",
        )
        live.proc = subprocess.Popen([sys.executable, "-m", "profilehub.runtime.runner"], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
                                     encoding="utf-8", errors="replace", env=self._env(browser=True), **flags)
        try:
            started = psutil.Process(live.proc.pid).create_time()
        except psutil.NoSuchProcess:
            started = 0.0
        self._write_record(h.name, {"runtime_id": str(h.grant.runtime_id), "state": "started", "pid": live.proc.pid,
                                    "egress_mode": "direct" if m.get("proxy") is None else "proxy",
                                    "started": started, "profile_dir": str(self.profile_dir(h.name))})
        try:
            live.proc.stdin.write(json.dumps(spec) + "\n")
            live.proc.stdin.flush()
            live.proc.stdin.close()
        except (BrokenPipeError, OSError):
            pass
        threading.Thread(target=self._pump, args=(live,), daemon=True).start()
        end = time.time() + START_TIMEOUT_S
        while time.time() < end:
            try:
                tag, payload = live.events.get(timeout=1)
            except queue.Empty:
                if live.proc.poll() is not None:
                    live.fail_reason = f"runner_exited:{live.proc.returncode}"
                    self._note("start_exited", name=h.name, code=live.proc.returncode)
                    return False
                continue
            if tag == "CONTROL":
                self.ports[str(h.grant.runtime_id)] = int((payload or {}).get("port", 0))
                self._dev_control(h)
            elif tag == "STARTED":
                # No container network to attach: the proxy is the only route by
                # configuration, and the preflight that follows proves it.
                r = self.ctl(h, "POST", "/ph/network", timeout=10)
                self._note("network_open", name=h.name, status=r.get("status"))
            elif tag == "READY":
                self._note("runner_ready", name=h.name, preflight=(payload or {}).get("preflight"))
                return True
            elif tag in ("LAUNCH_FAILED", "DEADMAN"):
                if isinstance(payload, dict):
                    code = payload.get("code") or payload.get("reason") or tag.lower()
                    msg = payload.get("message") or ""
                    live.fail_reason = f"{code}: {msg}"[:200] if msg else str(code)[:200]
                else:
                    live.fail_reason = f"{tag.lower()}: {payload}"[:200]
                self._note("start_failed", name=h.name, tag=tag, payload=payload)
                return False
        live.fail_reason = "start_timeout"
        return False

    def last_failure(self, runtime_id: Any) -> str | None:
        live = self.live.get(str(runtime_id))
        return live.fail_reason if live is not None else None

    def _dev_control(self, h: Any) -> None:
        if self.dev_control_dir is None:
            return
        live = self.live[str(h.grant.runtime_id)]
        self.dev_control_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(self.dev_control_dir / f"ph-rt-{h.grant.runtime_id}", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"token": live.token, "port": self.ports[str(h.grant.runtime_id)]}, f)

    def _pump(self, live: Live) -> None:
        assert live.proc and live.proc.stdout
        pid = str(live.material.get("profile_id") or "")
        try:
            for line in live.proc.stdout:
                line = live.redact(line.rstrip("\n"))
                live.lines.append(line)
                if line.startswith("PH:"):
                    tag, _, rest = line[3:].partition(" ")
                    try:
                        payload = json.loads(rest) if rest else None
                    except ValueError:
                        payload = rest
                    if tag == "OPEN_STEP" and isinstance(payload, dict):
                        self._set_progress(
                            pid,
                            pct=payload.get("pct"),
                            step=payload.get("step"),
                            message=payload.get("message"),
                        )
                    elif tag == "STARTED":
                        self._set_progress(
                            pid,
                            pct=68,
                            step="started",
                            message="Nhân trình duyệt đã khởi động, đang mở kết nối...",
                        )
                    elif tag == "READY":
                        egress = payload.get("egress_ip") if isinstance(payload, dict) else None
                        self._set_progress(
                            pid,
                            pct=100,
                            step="ready",
                            state="ready",
                            message=f"Trình duyệt đã mở sẵn sàng!{f' (IP: {egress})' if egress else ''}",
                        )
                    elif tag in ("LAUNCH_FAILED", "DEADMAN"):
                        msg = (
                            str(payload.get("message") or payload.get("code") or payload.get("reason") or tag)
                            if isinstance(payload, dict)
                            else str(payload or tag)
                        )
                        self._set_progress(
                            pid,
                            step=tag.lower(),
                            state="error",
                            error=msg[:200],
                            message=f"Không mở được trình duyệt: {msg[:160]}",
                        )
                    elif tag == "CLOSED":
                        live.closed = payload
                        self.exit_event.set()
                    live.events.put((tag, payload))
        finally:
            self.exit_event.set()

    def ctl(self, h: Any, method: str, path: str, body: dict | None = None, timeout: float = 60) -> dict[str, Any]:
        live = self.live.get(str(h.grant.runtime_id))
        port = self.ports.get(str(h.grant.runtime_id))
        if live is None or not port:
            return {"status": 0, "body": {"error": "unknown runtime"}}
        data = json.dumps(body or {}).encode() if method != "GET" else None
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method=method,
                                     headers={"Content-Type": "application/json", TOKEN_HEADER: live.token})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status, raw = resp.status, resp.read()
        except urllib.error.HTTPError as e:
            status, raw = e.code, e.read()
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            return {"status": 0, "body": {"error": f"{type(e).__name__}"}}
        try:
            parsed = json.loads(raw or b"null")
        except ValueError:
            parsed = live.redact(raw.decode("utf-8", "replace")[:300])
        return {"status": status, "body": parsed}

    def push_grant(self, h: Any, grant: dict[str, Any]) -> bool:
        live = self.live.get(str(h.grant.runtime_id))
        if live is None or live.proc is None:
            return False
        return self.ctl(h, "POST", "/ph/grant", grant, timeout=5).get("status") == 200

    def remote_endpoint(self, runtime_id: Any) -> tuple[str, str] | None:
        live = self.live.get(str(runtime_id))
        port = self.ports.get(str(runtime_id))
        if live is None or not port:
            return None
        return f"ws://127.0.0.1:{port}/ph/remote", live.token

    # -- what the worker daemon uses beyond the agent --

    def has_exited(self, h: Any) -> bool:
        live = self.live.get(str(h.grant.runtime_id))
        return live is not None and live.proc is not None and live.proc.poll() is not None

    def has_clean_close(self, h: Any) -> bool:
        live = self.live.get(str(h.grant.runtime_id))
        if live is not None and isinstance(live.closed, dict) and live.closed.get("clean"):
            return True
        from ..runtime.runner import CLEAN_MARKER

        marker = self.profile_dir(h.name) / CLEAN_MARKER
        if marker.is_file():
            with contextlib.suppress(OSError, ValueError):
                data = json.loads(marker.read_text(encoding="utf-8"))
                return isinstance(data, dict) and bool(data.get("clean"))
        return False

    def close(self, h: Any, timeout: float = 90) -> dict[str, Any]:
        live = self.live.get(str(h.grant.runtime_id))
        if live is None or live.proc is None:
            return {}
        body = None
        if live.proc.poll() is None:
            r = self.ctl(h, "POST", "/ph/close", timeout=60)
            with contextlib.suppress(subprocess.TimeoutExpired):
                live.proc.wait(timeout=timeout)
            body = r.get("body") if r.get("status") == 200 else None
        if not body and not live.closed:
            from ..runtime.runner import CLEAN_MARKER

            marker = self.profile_dir(h.name) / CLEAN_MARKER
            if marker.is_file():
                with contextlib.suppress(OSError, ValueError):
                    data = json.loads(marker.read_text(encoding="utf-8"))
                    if isinstance(data, dict) and data.get("clean"):
                        return data
        return body or live.closed or {}

    def export_overlay(self, h: Any) -> dict[str, Any]:
        r = self.ctl(h, "POST", "/ph/overlay", timeout=120)
        if r.get("status") != 200:
            raise LaunchError(f"overlay export failed: {r.get('body')}")
        return r["body"]["state"]

    def pack(self, h: Any, expected_receipt: dict[str, Any]) -> tuple[bytes | None, dict[str, Any]]:
        """In its own process, bound to the receipt this close must have produced.
        The runner has exited, so nothing writes to the directory any more."""
        engine = self.live[str(h.grant.runtime_id)].material["engine"]
        r = self._python("profilehub.runtime.snapshot", "pack", engine, str(self.profile_dir(h.name)),
                         json.dumps(expected_receipt), binary=True)
        err = r.stderr.decode("utf-8", "replace").strip()
        manifest = json.loads(err.splitlines()[-1]) if err else {}
        return (r.stdout if r.returncode == 0 else None), manifest

    def generate_identity(self, engine: str, request: dict[str, Any]) -> dict[str, Any]:
        """A new profile's identity, generated here with the same code and pinned
        build the runtime uses (ADR-004). No browser starts (no font check: the
        persona is pinned to this machine's OS)."""
        # A fingerprint-chromium persona takes its fonts from this machine, so it must match
        # the host. A ShardX persona paints UA, fonts, screen and TLS itself — a Windows
        # persona on a Mac agent is what the owner asked for (26/11 item 3, host lock).
        if engine != "shardx_chromium" and not engine.startswith("aliasmode_") and request["target_os"] != self.host_os:
            raise LaunchError(f"this {self.host_os} machine cannot hold a {request['target_os']} profile")
        args = ["profilehub.runtime.gen_identity", engine, request["target_os"], request["locale"], request["timezone"]]
        geo = request.get("geolocation")
        if geo:
            args += [f"--lat={geo['latitude']}", f"--lon={geo['longitude']}", f"--accuracy={geo.get('accuracy', 50)}"]
        if request.get("brand"):
            args += [f"--brand={request['brand']}"]
        # P1: the control plane draws the persona seed so no two profiles share
        # noise; without this the engine picks a random one itself.
        if request.get("seed"):
            args += [f"--seed={int(request['seed'])}"]
        if request.get("device"):
            args += [f"--device={json.dumps(request['device'], separators=(',', ':'))}"]
        if request.get("persona"):
            args += [f"--persona={request['persona']}"]
        r = self._python(*args, timeout=300)
        if r.returncode != 0:
            raise LaunchError(f"identity generation failed: {r.stderr.strip()[-300:]}")
        data = json.loads(r.stdout)
        data.pop("checksum", None)
        return data

    def finish(self, runtime_id: Any, keep_volume: bool = False) -> None:
        """After the stop proof: logs to the state dir. The profile directory
        goes when the final full is committed (that snapshot is the source);
        otherwise it is KEPT and recorded for recovery."""
        name = f"ph-rt-{runtime_id}"
        live = self.live.pop(str(runtime_id), None)
        self.ports.pop(str(runtime_id), None)
        if live is not None:
            logs = self.cfg.state_dir / "logs"
            logs.mkdir(parents=True, exist_ok=True, mode=0o700)
            (logs / f"{name}.log").write_text("\n".join(live.lines) + "\n", encoding="utf-8")
        if self.dev_control_dir is not None:
            (self.dev_control_dir / name).unlink(missing_ok=True)
        if keep_volume:
            kept = self.cfg.state_dir / "kept-volumes"
            kept.mkdir(parents=True, exist_ok=True, mode=0o700)
            (kept / f"{runtime_id}.json").write_text(json.dumps({"profile_dir": str(self.profile_dir(name)),
                                                                 "kept_at": time.time()}))
            self._note("volume_kept", runtime=str(runtime_id))
            return
        shutil.rmtree(self.profile_dir(name), ignore_errors=True)


def _alive(p: Any) -> bool:
    import psutil

    try:
        return p.is_running() and p.status() != psutil.STATUS_ZOMBIE
    except psutil.Error:
        return False


_VERSION_DIR = re.compile(r"^\d+\.\d+\.\d+\.\d+$")
_VERSION_ANY = re.compile(r"(\d+\.\d+\.\d+\.\d+)")


def executable_version(exe: Path) -> str | None:
    r"""The browser build an executable is.

    macOS: `Info.plist` (CFBundleShortVersionString). Windows: Chromium installs into a
    directory named after its version; the portable ZIP does not, so the version is
    also read from the path the ZIP extracts to
    (`ungoogled-chromium_148.0.7778.215-1.1_windows_x64\chrome.exe`) — measured on
    Windows 11 2026-11-04: the ZIP has no version directory at all."""
    if sys.platform == "darwin":
        import plistlib

        plist = exe.parents[1] / "Info.plist"  # Chromium.app/Contents/MacOS/Chromium -> Contents/Info.plist
        try:
            return plistlib.loads(plist.read_bytes()).get("CFBundleShortVersionString")
        except (OSError, ValueError):
            return None
    if exe.parent.is_dir():
        versions = [d.name for d in exe.parent.iterdir() if d.is_dir() and _VERSION_DIR.match(d.name)]
        if len(versions) == 1:
            return versions[0]
    for part in (exe.parent.name, *[p.name for p in list(exe.parents)[:3]]):
        found = _VERSION_ANY.search(part or "")
        if found:
            return found.group(1)
    return None
