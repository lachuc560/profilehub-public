"""Control-plane settings.

Values come from the environment, optionally loaded from a secret env file
(`PROFILEHUB_ENV_FILE`, default `~/.secrets/profilehub.env`) that must be
mode 0600. The master key is a file path, never a value in the environment.
"""

from __future__ import annotations

import base64
import os
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path


class ConfigError(RuntimeError):
    pass


def _posix_modes_enforced() -> bool:
    """Windows reports every file as 0666 and protects it with ACLs instead; checking
    POSIX bits there refuses a correctly installed env file (measured 04/11/2026)."""
    return sys.platform != "win32"


def _load_env_file(path: Path) -> None:
    if not path.exists():
        return
    mode = path.stat().st_mode
    if _posix_modes_enforced() and mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise ConfigError(f"{path} must not be readable by group/others (chmod 600)")
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    database_url: str
    master_key_file: Path | None
    environment: str = "dev"  # dev / test / production
    session_idle_minutes: int = 30
    session_absolute_hours: int = 12
    cookie_secure: bool = True
    allowed_origins: tuple[str, ...] = ()
    allow_experimental_engines: bool = True
    login_rate_limit: int = 10  # attempts per 15 minutes per email+ip
    trusted_proxy_hops: int = 0
    # Object store (S3 API: R2 in production, SeaweedFS in DEV). Only the
    # coordinator holds these; workers get per-key signed URLs (ADR-005).
    s3_endpoint: str | None = None
    s3_access_key: str | None = None
    s3_secret_key: str | None = None
    s3_bucket: str | None = None
    # Local mode: a directory that holds snapshots instead of an S3 bucket.
    local_objects: Path | None = None
    # Coordinator-side working files (the quarantine of snapshots it seals itself, e.g. r0).
    state_dir: Path = Path("~/.local/share/profilehub").expanduser()
    idle_close_minutes: int = 30  # a live runtime without a holder heartbeat this long is closed (M2-5)
    worker_api_url: str = "http://127.0.0.1:18081"
    extra: dict[str, str] = field(default_factory=dict)

    def object_store(self):  # noqa: ANN201
        from .coordinator.store import LocalObjectStore, ObjectStore

        if self.local_objects:
            # One-PC install: snapshots live on this disk, still sealed with the master key.
            return LocalObjectStore(self.local_objects)
        if not (self.s3_endpoint and self.s3_access_key and self.s3_secret_key and self.s3_bucket):
            raise ConfigError("PROFILEHUB_S3_ENDPOINT/ACCESS_KEY/SECRET_KEY/BUCKET are not set "
                              "(or set PROFILEHUB_LOCAL_OBJECTS for a local install)")
        return ObjectStore(self.s3_endpoint, self.s3_access_key, self.s3_secret_key, self.s3_bucket)

    def master_key(self) -> bytes:
        if self.master_key_file is None:
            raise ConfigError("PROFILEHUB_MASTER_KEY_FILE is not set")
        path = self.master_key_file
        mode = path.stat().st_mode
        if _posix_modes_enforced() and mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise ConfigError(f"{path} must be mode 0600")
        key = base64.b64decode(path.read_text(encoding="ascii").strip())
        if len(key) != 32:
            raise ConfigError("master key must be 32 bytes (base64)")
        return key


def load_settings() -> Settings:
    env_file = Path(os.environ.get("PROFILEHUB_ENV_FILE", "~/.secrets/profilehub.env")).expanduser()
    _load_env_file(env_file)
    url = os.environ.get("PROFILEHUB_DATABASE_URL")
    if not url:
        raise ConfigError("PROFILEHUB_DATABASE_URL is not set")
    key_file = os.environ.get("PROFILEHUB_MASTER_KEY_FILE")
    origins = tuple(o.strip() for o in os.environ.get("PROFILEHUB_ALLOWED_ORIGINS", "").split(",") if o.strip())
    environment = os.environ.get("PROFILEHUB_ENV", "dev")
    if environment == "production" and not origins:
        # Without an allow-list the desktop origin check cannot pass, and a server that
        # silently starts anyway hides the misconfiguration (review 20/11, item 7).
        raise ConfigError("PROFILEHUB_ALLOWED_ORIGINS is empty: a production server refuses every browser origin")
    return Settings(
        database_url=url,
        master_key_file=Path(key_file).expanduser() if key_file else None,
        environment=environment,
        session_idle_minutes=int(os.environ.get("PROFILEHUB_SESSION_IDLE_MINUTES", "30")),
        session_absolute_hours=int(os.environ.get("PROFILEHUB_SESSION_ABSOLUTE_HOURS", "12")),
        cookie_secure=_bool("PROFILEHUB_COOKIE_SECURE", True),
        allowed_origins=origins,
        allow_experimental_engines=_bool("PROFILEHUB_ALLOW_EXPERIMENTAL_ENGINES", environment != "production"),
        s3_endpoint=os.environ.get("PROFILEHUB_S3_ENDPOINT") or None,
        s3_access_key=os.environ.get("PROFILEHUB_S3_ACCESS_KEY") or None,
        s3_secret_key=os.environ.get("PROFILEHUB_S3_SECRET_KEY") or None,
        s3_bucket=os.environ.get("PROFILEHUB_S3_BUCKET") or None,
        # The local install has no S3: local_mode.ensure() exports this path and the
        # object store is a directory (coordinator/store.py::LocalObjectStore).
        local_objects=(Path(os.environ["PROFILEHUB_LOCAL_OBJECTS"]).expanduser()
                       if os.environ.get("PROFILEHUB_LOCAL_OBJECTS") else None),
        state_dir=Path(os.environ.get("PROFILEHUB_STATE_DIR", "~/.local/share/profilehub")).expanduser(),
        idle_close_minutes=int(os.environ.get("PROFILEHUB_IDLE_CLOSE_MINUTES", "30")),
        worker_api_url=os.environ.get("PROFILEHUB_WORKER_API_URL", "http://127.0.0.1:18081"),
    )
