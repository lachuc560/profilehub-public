"""The product container backend for the agent (M2-3; replaces the DEV SpikeBackend).

Same contracts as the reviewed spike path:
- staged restore into a FRESH volume through agent/restore.py, with data keys
  and signed URLs from the coordinator (ADR-005), unpacked in the runtime
  image (staging, build, digest, limits); any failure discards the volume;
- the container is created on an internal isolated network (no ICC), with
  --cap-drop=ALL, read-only root, no-new-privileges, the browser seccomp
  profile; no `--no-sandbox`, no privileges;
- start = launch spec on stdin with the grant (managed mode), the mandatory
  preflight and any overlay; on STARTED the proxy network is attached (the
  gate), then READY;
- close goes through the runner's barrier; pack runs in the runtime image
  with the volume mounted READ-ONLY, bound to the receipt the agent expects.
The runner's control API is reached with `docker exec` (runtime/ctl.py):
nothing is published on the host.
"""

from __future__ import annotations

import json
import queue
import secrets
import subprocess
import threading
import time
from typing import Any

from ..coordinator.store import PresignedStore
from .config import WorkerConfig
from .docker import MANAGED_LABEL, DockerOps
from .restore import RestoreRefused, open_with_key, plan_from_material, staged_restore

CONTROL_PORT = 9300


class LaunchError(RuntimeError):
    pass


def screen_for(identity: dict[str, Any]) -> str:
    """The X screen the runner checks against the identity (runner._preconditions)."""
    from ..engines import get_provider
    from ..engines.contract import Identity

    ident = Identity.from_canonical(identity)
    provider = get_provider(ident.engine)
    if hasattr(provider, "display_geometry"):
        w, h = provider.display_geometry(ident)
        return f"{w}x{h}"
    s = ident.payload["screen"]
    return f"{s['width']}x{s['height']}"


def identity_cores(identity: dict[str, Any]) -> int | None:
    """navigator.hardwareConcurrency the identity presents."""
    from ..engines import devices
    from ..engines.contract import Identity

    cores = devices.presented(Identity.from_canonical(identity))["cores"]
    return cores if isinstance(cores, int) and cores > 0 else None


def cpuset(cores: int | None, host_cpus: int | None, runtime_id: Any) -> str | None:
    """The CPUs a runtime is pinned to: as many as its identity reports, so a
    page timing parallel workers measures the count navigator reports. The
    window starts at a per-runtime offset so runtimes spread over the host.
    None when the host has fewer CPUs than the identity (placement keeps new
    profiles off such workers; only identities from before device presets
    can get here) or the count is unknown."""
    if not cores or not host_cpus or cores > host_cpus:
        return None
    start = int(str(runtime_id).replace("-", "")[-8:], 16) % host_cpus
    return ",".join(str((start + i) % host_cpus) for i in range(cores))


class Live:
    """One runtime's container process and what the backend knows about it."""

    def __init__(self, material: dict[str, Any]) -> None:
        self.material = material
        self.token = secrets.token_urlsafe(24)
        self.overlay: dict[str, Any] | None = None
        self.proc: subprocess.Popen | None = None
        self.events: queue.Queue = queue.Queue()
        self.lines: list[str] = []
        self.closed: dict[str, Any] | None = None
        self.fail_reason: str | None = None

    def redact(self, text: str) -> str:
        pw = (self.material.get("proxy") or {}).get("password")
        return text.replace(pw, "[redacted]") if pw else text


class DockerRuntimeBackend(DockerOps):
    def __init__(self, cfg: WorkerConfig, coordinator: Any, *, page_control: bool = False,
                 dev_control_dir: Any = None) -> None:
        super().__init__()
        self.cfg, self.coord, self.page_control = cfg, coordinator, page_control
        if (dev_control_dir is not None or page_control) and cfg.deployment != "dev":
            raise ValueError("the runner's page API and exposed control tokens are DEV/E2E only")
        self.dev_control_dir = dev_control_dir  # DEV E2E: where to leave each runner's control token (0600)
        self.live: dict[str, Live] = {}
        self.log: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    # -- helpers --

    def _sh(self, args: list[str], *, input: bytes | str | None = None, timeout: float = 300,
            binary: bool = False) -> subprocess.CompletedProcess:
        return subprocess.run(["docker", *args], input=input, capture_output=True, timeout=timeout, text=not binary)

    def _note(self, event: str, **kw: Any) -> None:
        self.log.append({"t": time.time(), "event": event, **kw})

    def _image(self, engine: str) -> tuple[str, str]:
        return self.cfg.images[engine], self.cfg.platforms[engine]

    @staticmethod
    def volume_name(runtime_id: Any) -> str:
        return f"ph-vol-{runtime_id}"

    def ensure_networks(self) -> None:
        if self._sh(["network", "inspect", self.cfg.isolated_network]).returncode != 0:
            r = self._sh(["network", "create", "--internal", "-o", "com.docker.network.bridge.enable_icc=false",
                          self.cfg.isolated_network])
            if r.returncode != 0:
                raise LaunchError(f"cannot create {self.cfg.isolated_network}: {r.stderr[-200:]}")
        if self._sh(["network", "inspect", self.cfg.proxy_network]).returncode != 0:
            raise LaunchError(f"proxy network {self.cfg.proxy_network} does not exist")

    def cpu_count(self) -> int | None:
        """CPUs the Docker host gives containers (reported for placement)."""
        if not hasattr(self, "_ncpu"):
            r = self._sh(["info", "--format", "{{.NCPU}}"])
            self._ncpu = int(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip().isdigit() else None
        return self._ncpu

    def image_digests(self) -> dict[str, str]:
        out = {}
        for engine, image in self.cfg.images.items():
            r = self._sh(["image", "inspect", "-f", "{{.Id}}", image])
            if r.returncode == 0:
                out[engine] = r.stdout.strip()
        return out

    def _runtime_cmd(self, engine: str, *args: str, volume: str, read_only_volume: bool) -> list[str]:
        image, plat = self._image(engine)
        mount = f"{volume}:/run/ph/profile" + (":ro" if read_only_volume else "")
        return ["run", "--rm", "-i", "--platform", plat, "--network", "none", "-e", "PH_NO_DISPLAY=1",
                "--read-only", "--cap-drop=ALL", "--security-opt", "no-new-privileges",
                "--tmpfs", "/run/ph:uid=10001,gid=10001,mode=0700", "--tmpfs", "/tmp",
                "-v", mount, image, "python", "-m", "profilehub.runtime.snapshot", *args]

    # -- the agent's RuntimeBackend --

    def prepare(self, runtime_id: Any, material: dict[str, Any]) -> None:
        live = Live(material)
        with self._lock:
            self.live[str(runtime_id)] = live
        if self.dev_control_dir is not None:
            import os

            self.dev_control_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd = os.open(self.dev_control_dir / f"ph-rt-{runtime_id}", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(live.token)

    def create(self, h: Any) -> None:
        """Restore into a fresh volume, then `docker create` (not started)."""
        live = self.live[str(h.grant.runtime_id)]
        m = live.material
        engine, volume = m["engine"], self.volume_name(h.grant.runtime_id)
        restore = m["restore"]
        plan = plan_from_material(restore)
        store = PresignedStore(self.coord.presign)

        def fetch(snap: dict[str, Any]) -> bytes:
            return open_with_key(store.get(snap["object_key"]), snap, dek=restore["keys"][str(snap["snapshot_id"])],
                                 workspace_id=restore["workspace_id"], profile_id=plan.profile_id,
                                 identity_version=plan.identity_version)

        def prepare_empty() -> None:
            self._sh(["volume", "rm", "-f", volume])
            if self._sh(["volume", "create", "--label", f"{MANAGED_LABEL}=1", "--label", f"ph.worker={self.cfg.worker_id}",
                         volume]).returncode != 0:
                raise LaunchError("cannot create the profile volume")

        def unpack(tar: bytes) -> dict[str, Any]:
            r = self._sh(self._runtime_cmd(engine, "unpack", engine, "/run/ph/profile", volume=volume,
                                           read_only_volume=False), input=tar, binary=True, timeout=600)
            err = r.stderr.decode("utf-8", "replace").strip()
            manifest = json.loads(err.splitlines()[-1]) if err else {}
            if r.returncode != 0:
                raise RestoreRefused(f"unpack refused: {manifest.get('error', err[-200:])}")
            return manifest

        def discard() -> None:
            self._sh(["volume", "rm", "-f", volume])

        try:
            out = staged_restore(plan, fetch=fetch, prepare_empty=prepare_empty, unpack=unpack, discard=discard,
                                 expect_identity=m["identity_checksum"])
        finally:
            store.close()
        live.overlay = out.get("overlay_spec")
        self._note("restored", runtime=str(h.grant.runtime_id), head=out["head"], overlay=out["overlay"])
        self.ensure_networks()
        image, plat = self._image(engine)
        args = ["create", "-i", "--name", h.name, "--platform", plat, "--network", self.cfg.isolated_network,
                "--label", f"{MANAGED_LABEL}=1", "--label", f"ph.worker={self.cfg.worker_id}",
                "--label", f"ph.runtime_id={h.grant.runtime_id}",
                "--read-only", "--tmpfs", "/run/ph:uid=10001,gid=10001,mode=0700", "--tmpfs", "/tmp:mode=1777",
                "-v", f"{volume}:/run/ph/profile", "-e", f"PH_SCREEN={screen_for(m['identity'])}",
                "-e", f"PH_DEPLOYMENT={self.cfg.deployment}", "--shm-size", "1g", "--cap-drop=ALL",
                "--security-opt", "no-new-privileges", "--memory", self.cfg.memory]
        if self.cfg.seccomp_profile is not None:
            args += ["--security-opt", f"seccomp={self.cfg.seccomp_profile}"]
        cores = identity_cores(m["identity"])
        cpus = cpuset(cores, self.cpu_count(), h.grant.runtime_id)
        if cpus:
            args += ["--cpuset-cpus", cpus]
        else:
            self._note("cpu_pin_skipped", runtime=str(h.grant.runtime_id), cores=cores, host_cpus=self.cpu_count())
        r = self._sh([*args, image])
        if r.returncode != 0:
            raise LaunchError(f"docker create failed: {r.stderr[-300:]}")
        self._note("container_created", name=h.name)

    def start(self, h: Any, grant: dict[str, Any]) -> bool:
        live = self.live[str(h.grant.runtime_id)]
        m = live.material
        proxy = {k: v for k, v in m["proxy"].items() if k != "expected_ip"} if m.get("proxy") else None
        preflight = (
            self.cfg.preflight(m["proxy"].get("expected_ip"))
            if m.get("proxy")
            else {"url": self.cfg.preflight_url, "scope": self.cfg.preflight_scope, "mode": "direct"}
        )
        spec = {"identity": m["identity"], "proxy": proxy, "control_token": live.token, "page_control": self.page_control,
                "restore_tabs": True, "control_port": CONTROL_PORT, "runtime_id": str(h.grant.runtime_id),
                "profile_id": str(m["profile_id"]), "fencing_token": h.grant.fencing_token, "grant": grant,
                "preflight": preflight,
                "start_urls": list(m.get("start_urls") or []), "cookie_import": list(m.get("cookie_import") or [])}
        if live.overlay is not None:
            spec["overlay"] = live.overlay
        if m.get("location_override"):
            spec["location_override"] = m["location_override"]
        live.proc = subprocess.Popen(["docker", "start", "-ai", h.name], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True, bufsize=1)
        try:
            live.proc.stdin.write(json.dumps(spec) + "\n")
            live.proc.stdin.flush()
            live.proc.stdin.close()
        except (BrokenPipeError, OSError):
            pass
        threading.Thread(target=self._pump, args=(live,), daemon=True).start()
        end = time.time() + 300
        while time.time() < end:
            try:
                tag, payload = live.events.get(timeout=1)
            except queue.Empty:
                if live.proc.poll() is not None:
                    self._note("start_exited", name=h.name, code=live.proc.returncode)
                    return False
                continue
            if tag == "STARTED":
                self._open_network(h, live)
            elif tag == "READY":
                self._note("runner_ready", name=h.name, preflight=(payload or {}).get("preflight"))
                return True
            elif tag in ("LAUNCH_FAILED", "DEADMAN"):
                self._note("start_failed", name=h.name, tag=tag, payload=payload)
                return False
        return False

    def _pump(self, live: Live) -> None:
        assert live.proc and live.proc.stdout
        for line in live.proc.stdout:
            line = live.redact(line.rstrip("\n"))
            live.lines.append(line)
            if line.startswith("PH:"):
                tag, _, rest = line[3:].partition(" ")
                try:
                    payload = json.loads(rest) if rest else None
                except ValueError:
                    payload = rest
                if tag == "CLOSED":
                    live.closed = payload
                live.events.put((tag, payload))

    def _open_network(self, h: Any, live: Live) -> None:
        """The gate: only now can anything in the container reach the proxy."""
        self._sh(["network", "connect", self.cfg.proxy_network, h.name])
        self._sh(["network", "disconnect", self.cfg.isolated_network, h.name])
        r = self.ctl(h, "POST", "/ph/network", timeout=10)
        self._note("network_attached", name=h.name, status=r.get("status"))

    def ctl(self, h: Any, method: str, path: str, body: dict | None = None, timeout: float = 60) -> dict[str, Any]:
        live = self.live.get(str(h.grant.runtime_id))
        if live is None:
            return {"status": 0, "body": {"error": "unknown runtime"}}
        req = {"token": live.token, "method": method, "path": path, "body": body or {}, "timeout": timeout}
        try:
            out = self._sh(["exec", "-i", h.name, "python", "-m", "profilehub.runtime.ctl"], input=json.dumps(req),
                           timeout=timeout + 30)
        except subprocess.TimeoutExpired:
            return {"status": 0, "body": {"error": "timeout"}}
        try:
            return json.loads(out.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            return {"status": 0, "body": {"error": live.redact((out.stdout + out.stderr)[-300:])}}

    def push_grant(self, h: Any, grant: dict[str, Any]) -> bool:
        live = self.live.get(str(h.grant.runtime_id))
        if live is None or live.proc is None:
            return False
        return self.ctl(h, "POST", "/ph/grant", grant, timeout=5).get("status") == 200

    # -- what the worker daemon uses beyond the agent --

    def close(self, h: Any, timeout: float = 90) -> dict[str, Any]:
        """The runner's close barrier, then wait for the container to exit.
        Returns the CLOSED payload (clean, receipt) or {} if none came."""
        live = self.live.get(str(h.grant.runtime_id))
        if live is None or live.proc is None:
            return {}
        r = self.ctl(h, "POST", "/ph/close", timeout=60)
        try:
            live.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            pass
        body = r.get("body") if r.get("status") == 200 else None
        return body or live.closed or {}

    def export_overlay(self, h: Any) -> dict[str, Any]:
        r = self.ctl(h, "POST", "/ph/overlay", timeout=120)
        if r.get("status") != 200:
            raise LaunchError(f"overlay export failed: {r.get('body')}")
        return r["body"]["state"]

    def pack(self, h: Any, expected_receipt: dict[str, Any]) -> tuple[bytes | None, dict[str, Any]]:
        """In the runtime image, the volume READ-ONLY, bound to the receipt this close must have produced."""
        engine = self.live[str(h.grant.runtime_id)].material["engine"]
        r = self._sh(self._runtime_cmd(engine, "pack", engine, "/run/ph/profile", json.dumps(expected_receipt),
                                       volume=self.volume_name(h.grant.runtime_id), read_only_volume=True),
                     binary=True, timeout=600)
        err = r.stderr.decode("utf-8", "replace").strip()
        manifest = json.loads(err.splitlines()[-1]) if err else {}
        return (r.stdout if r.returncode == 0 else None), manifest

    def generate_identity(self, engine: str, request: dict[str, Any]) -> dict[str, Any]:
        """A new profile's identity, generated OFFLINE (`--network none`) in the
        engine's runtime image: the same image that will run it (ADR-004)."""
        image, plat = self._image(engine)
        # fingerprint-chromium starts the browser once, headless, to check the
        # seed's font names (engines/fingerprint_chromium.py): same sandbox
        # profile and shared memory as a runtime, still no network.
        args = ["run", "--rm", "--platform", plat, "--network", "none", "-e", "PH_NO_DISPLAY=1", "--read-only",
                "--cap-drop=ALL", "--security-opt", "no-new-privileges", "--shm-size", "1g",
                "--tmpfs", "/run/ph:uid=10001,gid=10001,mode=0700", "--tmpfs", "/tmp:mode=1777"]
        if self.cfg.seccomp_profile is not None:
            args += ["--security-opt", f"seccomp={self.cfg.seccomp_profile}"]
        args += [image,
                "python", "-m", "profilehub.runtime.gen_identity", engine, request["target_os"], request["locale"],
                request["timezone"]]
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
        r = self._sh(args, timeout=300)
        if r.returncode != 0:
            raise LaunchError(f"identity generation failed: {r.stderr.strip()[-300:]}")
        data = json.loads(r.stdout)
        data.pop("checksum", None)
        return data

    def finish(self, runtime_id: Any, keep_volume: bool = False) -> None:
        """After the stop proof: logs to the state dir. The volume goes when the
        final full is committed (that snapshot is the source now); otherwise it is
        KEPT and recorded under kept-volumes/ for recovery."""
        live = self.live.pop(str(runtime_id), None)
        if live is not None:
            logs = self.cfg.state_dir / "logs"
            logs.mkdir(parents=True, exist_ok=True, mode=0o700)
            (logs / f"ph-rt-{runtime_id}.log").write_text("\n".join(live.lines) + "\n")
        if keep_volume:
            kept = self.cfg.state_dir / "kept-volumes"
            kept.mkdir(parents=True, exist_ok=True, mode=0o700)
            (kept / f"{runtime_id}.json").write_text(json.dumps({"volume": self.volume_name(runtime_id),
                                                                 "kept_at": time.time()}))
            self._note("volume_kept", runtime=str(runtime_id))
            return
        self._sh(["volume", "rm", "-f", self.volume_name(runtime_id)])
