"""Worker configuration (one TOML file per worker host, mode 0600).

    worker_id = "w-dev-1"
    worker_class = "dev-arm64"
    arch = "arm64"
    coordinator_url = "https://coordinator.internal:8081"
    token_file = "~/.secrets/ph-worker-w-dev-1.token"
    state_dir = "~/.local/share/profilehub-worker"
    deployment = "production"            # "dev" only on a DEV host (runner accepts the DEV fixture probe)
    capacity_slots = 50
    proxy_network = "ph-proxy-net"        # the only route out: to the proxies
    isolated_network = "ph-isolated"      # internal, no inter-container traffic: until the gate opens
    seccomp_profile = "/opt/profilehub/runtime/seccomp/browser-userns.json"
    memory = "3g"
    checkpoint_every_s = 600

    [images]
    fingerprint_chromium = "ph-runtime-fpchromium:2026.10.10-amd64"

    [platforms]
    fingerprint_chromium = "linux/amd64"

    [preflight]
    url = "https://probe.example.net/ip"   # answers {"ip"} directly, CORS *, no redirect (REVIEW_V7)
    scope = "production"                    # "dev_fixture" only with deployment = "dev"
    direct_egress_ips = ["203.0.113.10", "2001:db8::10"]   # this worker's own exits, IPv4 and IPv6

A desktop agent (ADR-006) runs the browser on the person's own Mac / PC:

    backend = "native"
    worker_id = "mac-an"   worker_class = "desktop-macos-arm64"   arch = "arm64"
    coordinator_url / token_file / state_dir / deployment / preflight as above
    [executables]
    fingerprint_chromium = "/Applications/ProfileHub/Chromium.app/Contents/MacOS/Chromium"

Its direct egress is measured at each start (home and office addresses
change), so `direct_egress_ips` is optional there.
"""

from __future__ import annotations

import stat
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import platform_ops


class WorkerConfigError(RuntimeError):
    pass


BACKENDS = ("docker", "native")


@dataclass(frozen=True)
class WorkerConfig:
    worker_id: str
    worker_class: str
    arch: str
    coordinator_url: str
    token_file: Path
    state_dir: Path
    images: dict[str, str] = field(default_factory=dict)
    platforms: dict[str, str] = field(default_factory=dict)
    proxy_network: str = ""
    backend: str = "docker"
    executables: dict[str, str] = field(default_factory=dict)  # native: engine -> browser executable
    window: str = "normal"  # native: "offscreen" keeps DEV test windows off the screen (DEV only)
    isolated_network: str = "ph-isolated"
    seccomp_profile: Path | None = None
    deployment: str = "production"
    capacity_slots: int = 50
    memory: str = "3g"
    checkpoint_every_s: int = 600
    preflight_url: str = ""
    preflight_scope: str = "production"
    direct_egress_ips: tuple[str, ...] = ()
    extra: dict[str, Any] = field(default_factory=dict)

    def token(self) -> str:
        # Windows has ACLs, not POSIX mode bits: every file would look 0666 and the
        # check would refuse a machine that is actually fine. The token is protected
        # by the profile directory's ACL instead (README of the Windows build).
        if not platform_ops.IS_WINDOWS and self.token_file.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise WorkerConfigError(f"{self.token_file} must be mode 0600")
        return self.token_file.read_text().strip()

    def preflight(self, expected_ip: str | None, direct_ips: list[str] | tuple[str, ...] = ()) -> dict[str, Any]:
        """The managed launch's probe (runtime/preflight.py): the proxy's pinned
        exit when it has one, and never this worker's own addresses (a desktop
        agent passes the ones it just measured)."""
        expect: dict[str, list[str]] = {}
        if expected_ip:
            expect["egress_ip_in"] = [expected_ip]
        own = sorted(set(self.direct_egress_ips) | set(direct_ips))
        if own:
            expect["egress_ip_not_in"] = own
        return {"url": self.preflight_url, "scope": self.preflight_scope, "expect": expect}


def load(path: str | Path) -> WorkerConfig:
    p = Path(path).expanduser()
    if not platform_ops.IS_WINDOWS and p.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise WorkerConfigError(f"{p} must be mode 0600")
    data = tomllib.loads(p.read_text())
    pf = data.pop("preflight", {}) or {}
    backend = data.get("backend", "docker")
    if backend not in BACKENDS:
        raise WorkerConfigError(f"backend must be one of {', '.join(BACKENDS)}")
    native = backend == "native"
    try:
        cfg = WorkerConfig(
            worker_id=data["worker_id"], worker_class=data["worker_class"], arch=data["arch"],
            coordinator_url=data["coordinator_url"], token_file=Path(data["token_file"]).expanduser(),
            state_dir=Path(data["state_dir"]).expanduser(),
            images=dict(data.get("images", {}) if native else data["images"]),
            platforms=dict(data.get("platforms", {}) if native else data["platforms"]),
            proxy_network=data.get("proxy_network", "") if native else data["proxy_network"],
            backend=backend, executables=dict(data.get("executables", {})),
            window=data.get("window", "normal"),
            isolated_network=data.get("isolated_network", "ph-isolated"),
            seccomp_profile=Path(data["seccomp_profile"]).expanduser() if data.get("seccomp_profile") else None,
            deployment=data.get("deployment", "production"), capacity_slots=int(data.get("capacity_slots", 50)),
            memory=data.get("memory", "3g"), checkpoint_every_s=int(data.get("checkpoint_every_s", 600)),
            preflight_url=pf.get("url", ""), preflight_scope=pf.get("scope", "production"),
            direct_egress_ips=tuple(pf.get("direct_egress_ips", ())))
    except KeyError as e:
        raise WorkerConfigError(f"missing setting {e}") from e
    if cfg.deployment == "production" and (cfg.preflight_scope != "production" or not cfg.preflight_url.startswith("https://")):
        raise WorkerConfigError("production workers need an HTTPS preflight probe with scope 'production'")
    if cfg.deployment == "production" and not cfg.direct_egress_ips and not native:
        raise WorkerConfigError("production workers must list their direct egress IPs (IPv4 and IPv6)")
    if native and not cfg.executables:
        raise WorkerConfigError("a native (desktop) agent needs [executables]")
    if cfg.window not in ("normal", "offscreen") or (cfg.window == "offscreen" and cfg.deployment != "dev"):
        raise WorkerConfigError("window = 'offscreen' is for DEV tests only")
    return cfg
