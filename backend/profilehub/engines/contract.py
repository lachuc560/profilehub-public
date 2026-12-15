"""The contract every browser engine provider implements (ADR-004).

A provider knows how to turn a pinned identity into a running browser for one
engine, and how to tell what that browser really shows. It never decides
*whether* a browser may run: the coordinator owns leases, fencing tokens,
revisions and permissions, and calls the runner only with a valid grant.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

ENGINES = ("fingerprint_chromium", "shardx_chromium", "aliasmode_chromium", "aliasmode_firefox", "chromaphore_chromium")
TARGET_OS = ("windows", "macos", "linux")


class EngineError(RuntimeError):
    """A provider-level failure with a stable code for the UI and audit log."""

    code = "engine_error"


class IdentityInvalid(EngineError):
    """The stored identity is missing, damaged or fails validation.

    Launch is refused; the identity is never regenerated in its place.
    """

    code = "identity_invalid"


class IdentityDrift(EngineError):
    """The browser would run with values that differ from the pinned identity
    (e.g. a library upgrade changed a derived value)."""

    code = "identity_drift"


class CapabilityNotSupported(EngineError):
    code = "capability_not_supported"


class IncompatibleWorker(EngineError):
    code = "incompatible_worker"


class Capability(StrEnum):
    FULL_CONFIG_PIN = "full_config_pin"  # every presented value comes from the pinned identity
    TARGET_OS_FONTS = "target_os_fonts"  # fonts follow the target OS, not the host
    PROXY_HTTP_AUTH = "proxy_http_auth"
    PROXY_SOCKS5_AUTH = "proxy_socks5_auth"
    GEOLOCATION_PIN = "geolocation_pin"
    WEBRTC_BLOCK = "webrtc_block"
    OVERLAY_EXPORT = "overlay_export"  # storage-state checkpoint while running
    ARCH_ARM64 = "arch_arm64"
    ARCH_AMD64 = "arch_amd64"


class Readiness(StrEnum):
    EXPERIMENTAL = "experimental"
    DEV_VERIFIED = "dev_verified"
    QUALIFIED = "qualified"


@dataclass(frozen=True)
class EngineBuild:
    engine: str
    browser_version: str
    archive_sha256: dict[str, str]  # arch -> sha256 of the pinned archive
    adapter_version: str
    config_schema_version: int
    snapshot_format: str

    @property
    def id(self) -> str:
        return f"{self.engine}@{self.browser_version}+a{self.adapter_version}"


@dataclass(frozen=True)
class Geolocation:
    latitude: float
    longitude: float
    accuracy: float = 50.0

    def as_dict(self) -> dict[str, float]:
        return {"latitude": self.latitude, "longitude": self.longitude, "accuracy": self.accuracy}


@dataclass(frozen=True)
class IdentityRequest:
    target_os: str
    locale: str
    timezone: str
    geolocation: Geolocation | None = None
    brand: str | None = None  # fingerprint_chromium only: Chrome / Edge
    seed: int | None = None  # fingerprint_chromium only, for reproducible tests
    device: dict[str, Any] | None = None  # engines/devices.py: screen, cores, gpu, os_version to pin
    # ShardX only: the captured device to present. Chosen once at create time so two
    # profiles in a workspace never claim the same machine (services/profiles.py).
    persona: str | None = None


@dataclass(frozen=True)
class Identity:
    """One immutable identity version, as stored by the control plane."""

    engine: str
    engine_build_id: str
    config_schema_version: int
    target_os: str
    locale: str
    timezone: str
    geolocation: Geolocation | None
    payload: dict[str, Any]  # engine-specific pinned values

    def canonical(self) -> dict[str, Any]:
        return {
            "engine": self.engine,
            "engine_build_id": self.engine_build_id,
            "config_schema_version": self.config_schema_version,
            "target_os": self.target_os,
            "locale": self.locale,
            "timezone": self.timezone,
            "geolocation": self.geolocation.as_dict() if self.geolocation else None,
            "payload": self.payload,
        }

    @property
    def checksum(self) -> str:
        return canonical_sha256(self.canonical())

    @classmethod
    def from_canonical(cls, data: dict[str, Any]) -> Identity:
        try:
            geo = data.get("geolocation")
            identity = cls(
                engine=data["engine"],
                engine_build_id=data["engine_build_id"],
                config_schema_version=int(data["config_schema_version"]),
                target_os=data["target_os"],
                locale=data["locale"],
                timezone=data["timezone"],
                geolocation=Geolocation(**geo) if geo else None,
                payload=dict(data["payload"]),
            )
        except (KeyError, TypeError, ValueError) as e:
            raise IdentityInvalid(f"identity record is incomplete: {e}") from e
        if identity.engine not in ENGINES:
            raise IdentityInvalid(f"unknown engine {identity.engine!r}")
        if identity.target_os not in TARGET_OS:
            raise IdentityInvalid(f"unknown target OS {identity.target_os!r}")
        return identity


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def canonical_sha256(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ProxyConfig:
    """A proxy with its credential. `repr` never shows the password."""

    scheme: str  # http, https, socks5
    host: str
    port: int
    username: str | None = None
    password: str | None = field(default=None, repr=False)

    @property
    def display(self) -> str:
        user = f"{self.username}:***@" if self.username else ""
        return f"{self.scheme}://{user}{self.host}:{self.port}"

    def url(self) -> str:
        from urllib.parse import quote

        auth = ""
        if self.username:
            auth = quote(self.username, safe="")
            if self.password is not None:
                auth += ":" + quote(self.password, safe="")
            auth += "@"
        host = f"[{self.host}]" if ":" in self.host and not self.host.startswith("[") else self.host
        return f"{self.scheme}://{auth}{host}:{self.port}"


@dataclass(frozen=True)
class WorkerClass:
    id: str
    arch: str  # amd64 / arm64
    host_os: str = "linux"


@dataclass(frozen=True)
class CompatResult:
    level: str  # ok / warn / unsupported
    reasons: tuple[str, ...] = ()


@dataclass
class StopResult:
    clean: bool  # the context closed and the browser process exited by itself
    browser_exited: bool
    lock_files: list[str] = field(default_factory=list)
    detail: str = ""


@runtime_checkable
class BrowserEngineProvider(Protocol):
    engine_id: str
    build: EngineBuild

    def capabilities(self) -> frozenset[Capability]: ...

    def generate_identity(self, request: IdentityRequest) -> Identity: ...

    def validate_identity(self, identity: Identity) -> None: ...

    def check_compat(self, identity: Identity, worker: WorkerClass) -> CompatResult: ...

    def expected_observation(self, identity: Identity) -> dict[str, Any]: ...

    def session_exclusions(self) -> tuple[str, ...]: ...

    def lock_files(self, profile_dir: Path) -> list[str]: ...

    async def start(
        self,
        identity: Identity,
        profile_dir: Path,
        proxy: ProxyConfig | None,
        display: str | None,
        service_workers: str = "allow",  # "block" for the overlay apply launch (REVIEW_V5)
    ) -> Any: ...

    def reset_web_storage(self, profile_dir: Path) -> list[str]:
        """Drop every origin's localStorage and IndexedDB before an overlay is applied."""
        ...

    def web_storage_origins(self, profile_dir: Path) -> set[str]:
        """Origins with web storage on disk, as far as the engine's layout shows them."""
        ...

    async def stop(self) -> StopResult:
        """Close the context and end the browser. Also called after a start that
        was cancelled half-way (runner close barrier, V5-01): it must stop any
        launch still in progress, so no browser process can appear once it
        returns. The runner then kills any leftover browser process."""
        ...

    def diagnostics(self) -> dict[str, Any]: ...


def require(provider: BrowserEngineProvider, capability: Capability) -> None:
    if capability not in provider.capabilities():
        raise CapabilityNotSupported(f"{provider.engine_id} does not support {capability.value}")
