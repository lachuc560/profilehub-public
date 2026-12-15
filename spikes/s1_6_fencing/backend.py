"""The S1.6 container backend for profilehub.agent.fencing.Agent (DEV Docker).

create = `docker create` (synchronous, labelled with worker and runtime) on an
         isolated network with no route anywhere,
start  = `docker start -ai` + launch spec on stdin; on STARTED (browser up,
         overlay applied and verified) attach the proxy network and tell the
         runner, which runs its proxy preflight (the site's /_egress must see
         the proxy's address); wait READY; open the heartbeat page on the
         test site. Containers run with PH_DEPLOYMENT=dev, the only setting in
         which the runner accepts the plain-HTTP DEV fixture probe,
push   = POST /ph/grant through the runner's control API.
Inspect, kill, remove and list come from profilehub.agent.docker (tri-state).

Every runtime container runs with --cap-drop=ALL, no-new-privileges, a
read-only root, the browser seccomp profile and the internal network only.
"""

from __future__ import annotations

import json
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[0] / "s1_eng_slice"))
import slice as S  # noqa: E402

from profilehub.agent import clock as C  # noqa: E402
from profilehub.agent.docker import MANAGED_LABEL, DockerOps  # noqa: E402

CLOCK_HELPER = "phs16-clock"
ISOLATED_NET = "phs-isolated"  # internal, no inter-container traffic: nothing reachable before the gate opens


def ensure_isolated_network() -> str:
    if S.sh(["docker", "network", "inspect", ISOLATED_NET], check=False).returncode != 0:
        S.sh(["docker", "network", "create", "--internal", "-o", "com.docker.network.bridge.enable_icc=false",
              ISOLATED_NET])
    return ISOLATED_NET


def ensure_clock_helper() -> str:
    """A tiny container on Docker's VM whose /proc/uptime is the runners' boot clock."""
    image, plat = S.IMAGES["camoufox"]  # native arm64: fast exec
    st = S.sh(["docker", "inspect", "-f", "{{.State.Running}}", CLOCK_HELPER], check=False)
    if st.returncode != 0 or st.stdout.strip() != "true":
        S.sh(["docker", "rm", "-f", CLOCK_HELPER], check=False)
        S.sh(["docker", "run", "-d", "--name", CLOCK_HELPER, "--platform", plat, "--network", "none",
              "--read-only", "--cap-drop=ALL", "--entrypoint", "sleep", image, "infinity"])
    return CLOCK_HELPER


def proxy_exit_ips() -> list[str]:
    """Where the test site sees the proxy's traffic come from (its address on the site network)."""
    nets = json.loads(S.sh(["docker", "inspect", "-f", "{{json .NetworkSettings.Networks}}", S.PROXY]).stdout or "{}")
    return [nets[S.NET_EXT]["IPAddress"]]


def sandbox_detail(sb: dict) -> list[dict]:
    """Per-process fields of /ph/sandbox for the report (REVIEW_V6 §5): role, ids,
    seccomp, capabilities, namespace vs the runner, uid_map, AppArmor, raw args."""
    runner_userns = (sb.get("runner") or {}).get("ns", {}).get("user")
    return [{"pid": pr["pid"], "type": pr["type"], "apparmor": pr.get("apparmor"), "uid_map": pr.get("uid_map"),
             "own_user_namespace": pr["ns"].get("user") != runner_userns,
             **{k: pr["status"].get(k) for k in ("Uid", "Gid", "NoNewPrivs", "Seccomp", "Seccomp_filters",
                                                 "CapEff", "CapPrm", "CapBnd")},
             "args": pr.get("args")} for pr in sb.get("browser_processes") or []]


def clock_map() -> C.ClockMap:
    return C.ClockMap(C.docker_vm_clock(ensure_clock_helper()), samples=9)


class SpikeBackend(DockerOps):
    def __init__(self, engine: str, identity: dict, worker_id: str, *, tag: str, profile_id: str,
                 proxy: dict, pre_delay_s: float = 0.0, env: dict[str, str] | None = None) -> None:
        super().__init__(env=env)
        self.engine, self.identity, self.worker_id, self.tag = engine, identity, worker_id, tag
        self.profile_id, self.proxy, self.pre_delay_s = profile_id, proxy, pre_delay_s
        self.image, self.platform = S.IMAGES[engine]
        self.runtimes: dict[str, S.Runtime] = {}
        self.log: list[dict[str, Any]] = []
        self.create_called = threading.Event()
        self.start_called = threading.Event()
        # S1.7: a staged restore prepares the volume (and an overlay) per runtime before the start.
        self.prepared_volumes: dict[str, str] = {}
        self.overlays: dict[str, dict] = {}
        # REVIEW_V6 §5 negative scenarios replace (or, with None, drop) launch-spec keys.
        self.spec_overrides: dict[str, Any] = {}

    def _note(self, event: str, **kw: Any) -> None:
        self.log.append({"t": time.time(), "event": event, **kw})

    def rt(self, h) -> S.Runtime | None:
        return self.runtimes.get(h.name)

    # -- create / start --

    def create(self, h) -> None:
        self.create_called.set()
        self._note("create_called", name=h.name)
        if self.pre_delay_s:
            time.sleep(self.pre_delay_s)  # a slow image pull / restore before the container exists
            self._note("slow_start_delay", s=self.pre_delay_s)
        vol = self.prepared_volumes.get(str(h.grant.runtime_id)) or S.volume(f"{h.name}-vol")
        rt = S.Runtime(self.engine, h.name, vol, self.identity, self.proxy)
        self.runtimes[h.name] = rt
        self.sh_create(h, rt)
        self._note("container_created", name=h.name)

    def sh_create(self, h, rt: S.Runtime) -> None:
        S.sh(["docker", "create", "-i", "--name", h.name, "--platform", self.platform, "--network", ensure_isolated_network(),
              "--label", f"{MANAGED_LABEL}=1", "--label", f"ph.worker={self.worker_id}",
              "--label", f"ph.runtime_id={h.grant.runtime_id}", "--label", "ph.spike=s16",
              "--read-only", "--tmpfs", "/run/ph:uid=10001,gid=10001,mode=0700", "--tmpfs", "/tmp:mode=1777",
              "-v", f"{rt.volume}:/run/ph/profile", "-e", f"PH_SCREEN={rt.screen()}", "-e", "PH_DEPLOYMENT=dev",
              "--shm-size", "1g",
              "--cap-drop=ALL", "--security-opt", "no-new-privileges", "--security-opt", f"seccomp={S.SECCOMP}",
              "--memory", "3g", self.image])

    def start(self, h, grant: dict[str, Any], timeout: float = 300) -> bool:
        rt = self.runtimes[h.name]
        spec = {"identity": rt.identity, "proxy": rt.proxy, "control_token": rt.token, "page_control": True,
                "restore_tabs": False, "control_port": 9300, "runtime_id": str(h.grant.runtime_id),
                "profile_id": self.profile_id, "fencing_token": h.grant.fencing_token, "grant": grant,
                "preflight": {"url": f"http://{S.SITE}:8000/_egress", "scope": "dev_fixture",
                              "expect": {"egress_ip_in": proxy_exit_ips()}}}
        overlay = self.overlays.get(str(h.grant.runtime_id))
        if overlay is not None:
            spec["overlay"] = overlay
        for k, v in self.spec_overrides.items():
            if v is None:
                spec.pop(k, None)
            else:
                spec[k] = v
        self.start_called.set()
        self._note("start_called", name=h.name, grant_deadline=grant["deadline"])
        rt.started_at = time.time()
        rt.proc = subprocess.Popen(["docker", "start", "-ai", h.name], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True, bufsize=1)
        try:
            rt.proc.stdin.write(json.dumps(spec) + "\n")
            rt.proc.stdin.flush()
            rt.proc.stdin.close()
        except (BrokenPipeError, OSError):
            pass
        threading.Thread(target=rt._pump, daemon=True).start()
        end = time.time() + timeout
        while time.time() < end:
            try:
                tag, payload = rt.events.get(timeout=1)
            except queue.Empty:
                if rt.proc.poll() is not None:
                    self._note("start_exited", code=rt.proc.returncode)
                    return False
                continue
            if tag == "STARTED":
                nets = S.sh(["docker", "inspect", "-f", "{{json .NetworkSettings.Networks}}", h.name], check=False)
                self._note("runner_started", overlay=(payload or {}).get("overlay"),
                           networks_at_started=sorted(json.loads(nets.stdout or "{}").keys()))
                self.open_network(h, rt)
                continue
            if tag == "READY":
                self._note("runner_ready", grant_remaining_s=(payload or {}).get("grant_remaining_s"),
                           overlay=(payload or {}).get("overlay"), preflight=(payload or {}).get("preflight"))
                rt.page("navigate", url=f"http://{S.SITE}:8000/beat?rt={h.grant.runtime_id}")
                self._note("heartbeat_opened")
                return True
            if tag in ("LAUNCH_FAILED", "DEADMAN"):
                self._note("start_failed", tag=tag, payload=payload)
                return False
        return False

    def open_network(self, h, rt: S.Runtime) -> None:
        """The gate: only now can anything in the container reach the proxy."""
        S.sh(["docker", "network", "connect", S.NET_INT, h.name], check=False)
        S.sh(["docker", "network", "disconnect", ISOLATED_NET, h.name], check=False)
        r = rt.ctl("POST", "/ph/network", timeout=10)
        self._note("network_attached", status=r.get("status"))

    def sandbox(self, h) -> dict:
        rt = self.runtimes.get(h.name)
        r = rt.ctl("GET", "/ph/sandbox", timeout=30) if rt else {}
        return r.get("body") or {}

    def push_grant(self, h, grant: dict[str, Any]) -> bool:
        rt = self.runtimes.get(h.name)
        if rt is None or rt.proc is None:
            return False
        r = rt.ctl("POST", "/ph/grant", grant, timeout=5)
        ok = r.get("status") == 200
        self._note("grant_pushed" if ok else "grant_refused", seq=grant["sequence"], deadline=grant["deadline"],
                   body=r.get("body"))
        return ok

    def close(self, h) -> None:
        rt = self.runtimes.get(h.name)
        if rt is not None and rt.proc is not None:
            rt.ctl("POST", "/ph/close", timeout=60)
            rt.wait_exit(60)

    def health(self, h) -> dict:
        rt = self.runtimes.get(h.name)
        return rt.ctl("GET", "/ph/health", timeout=10) if rt else {}

    def finish(self, log_prefix: str = "s16", keep_volumes: bool = False) -> None:
        for name, rt in self.runtimes.items():
            S.log_path(f"{log_prefix}-{name}").write_text("\n".join(rt.lines) + "\n")
            S.sh(["docker", "rm", "-f", name], check=False)
            if not keep_volumes:
                S.sh(["docker", "volume", "rm", "-f", rt.volume], check=False)
