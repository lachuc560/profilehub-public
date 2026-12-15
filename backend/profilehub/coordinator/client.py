"""How an agent talks to the coordinator (ADR-005).

`DbCoordinator` calls coordinator/core.py in one transaction per call (DEV,
spikes, tests). `HttpCoordinator` calls the worker API (`api/worker_app.py`)
with the worker's token. Same calls, same semantics: a CoordinatorError keeps
its code across HTTP; a transport failure or 5xx is CoordinatorUnavailable,
which the agent treats as a lost request (a renewal that does not arrive lets
the deadline run out; nothing is ever extended locally).
"""

from __future__ import annotations

import base64
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import date, datetime
from typing import Any
from uuid import UUID

from . import core

Tx = Callable[[], AbstractContextManager[Any]]


class CoordinatorUnavailable(RuntimeError):
    """No answer (network, timeout, 5xx). Not a refusal."""


class WorkerUnauthorized(core.CoordinatorError):
    def __init__(self) -> None:
        super().__init__("unauthorized", "worker token missing, unknown or revoked")


def to_json(value: Any) -> Any:
    """UUIDs, datetimes and bytes as JSON (bytes as {"b64": ...})."""
    if isinstance(value, dict):
        return {str(k): to_json(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [to_json(v) for v in value]
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, bytes):
        return {"b64": base64.b64encode(value).decode()}
    return value


def _b64(value: Any) -> bytes:
    return base64.b64decode(value["b64"])


def _uuid(value: Any) -> UUID | None:
    return None if value is None else UUID(str(value))


class DbCoordinator:
    """In-process coordinator calls (DEV/spikes/tests). With a master key, a
    store and a worker id it also serves the worker-only calls through the
    same coordinator code the worker API uses."""

    def __init__(self, tx: Tx, *, master_key: bytes | None = None, store: Any = None, worker_id: str | None = None):
        self.tx, self.master_key, self.store, self.worker_id = tx, master_key, store, worker_id

    def _call(self, fn: Callable, *a: Any, **kw: Any) -> Any:
        with self.tx() as c:
            return fn(c, *a, **kw)

    # agent
    def register_worker(self, worker_id: str, worker_class: str, arch: str, boot_id: str, agent_instance: str | None,
                        host_os: str = "linux"):
        self._call(core.register_worker, worker_id, worker_class, arch, boot_id, agent_instance=agent_instance,
                   host_os=host_os)

    def report_images(self, worker_id: str, image_digests: dict[str, str], capacity_slots: int | None = None,
                      cpu_count: int | None = None) -> None:
        self._call(core.report_images, worker_id, image_digests, capacity_slots, cpu_count)

    def report_telemetry(self, telemetry: dict[str, Any]) -> None:
        from ..services import monitor as monitor_service

        self._call(monitor_service.save_worker_telemetry, self._worker(), telemetry)

    def reconcile_held(self, worker_id: str, boot_id: str, agent_instance: str | None) -> list[dict]:
        with self.tx() as c:
            core.mark_reconciled(c, worker_id, boot_id, agent_instance)
            return core.unconfirmed_runtimes(c, worker_id)

    def renew(self, runtime_id: UUID, token: int, boot_id: str, sequence: int) -> core.RenewAck:
        return self._call(core.renew, runtime_id, token, boot_id, sequence)

    def activate(self, runtime_id: UUID, token: int, *, remote_url: str | None = None,
                 remote_token: str | None = None) -> None:
        secret_id = None
        if remote_url and remote_token and self.master_key is not None:
            from ..services.common import store_secret
            with self.tx() as c:
                ws = c.execute("SELECT p.workspace_id FROM runtime r JOIN browser_profile p ON p.id = r.profile_id WHERE r.id = %s",
                               (runtime_id,)).fetchone()
                if ws:
                    secret_id = store_secret(c, ws["workspace_id"], "runtime_control_token", remote_token)
        self._call(core.activate, runtime_id, token, remote_url=remote_url, remote_token_secret_id=secret_id)

    def mark_fenced(self, runtime_id: UUID, reason: str) -> None:
        self._call(core.mark_fenced, runtime_id, reason)

    def revoke_start(self, runtime_id: UUID) -> None:
        self._call(core.revoke_start, runtime_id)

    def confirm_stop(self, runtime_id: UUID, evidence: dict[str, Any]) -> str:
        return self._call(core.confirm_stop, runtime_id, evidence)

    def begin_snapshot_operation(self, runtime_id: UUID, token: int, kind: str) -> tuple[UUID, int | None]:
        return self._call(core.begin_snapshot_operation, runtime_id, token, kind)

    # snapshot pipeline
    def resolve_operation(self, operation_id: UUID) -> dict[str, Any]:
        return self._call(core.resolve_operation, operation_id)

    def register_snapshot(self, operation_id: UUID, snapshot_id: UUID, **fields: Any) -> dict:
        if self.master_key is not None and self.worker_id is not None:
            from . import worker_ops

            env, key = fields.pop("envelope"), fields.pop("object_key")
            return self._call(worker_ops.register_snapshot, self.worker_id, operation_id, snapshot_id,
                              object_key_=key, envelope_=env, **fields)
        return self._call(core.register_snapshot, operation_id, snapshot_id, **fields)

    def bound_snapshot(self, operation_id: UUID) -> dict | None:
        return self._call(core.bound_snapshot, operation_id)

    def commit(self, operation_id: UUID, inside: Callable[[], None] | None = None) -> core.CommitResult:
        with self.tx() as c:
            result = core.commit(c, operation_id)
            if inside is not None:
                inside()  # a fault raised here rolls the commit back (tests)
            return result

    # worker-only (ADR-005)
    def _worker(self) -> str:
        if self.master_key is None or self.worker_id is None:
            raise RuntimeError("DbCoordinator needs master_key and worker_id for worker-channel calls")
        return self.worker_id

    def issue_artifact(self, operation_id: UUID) -> dict[str, Any]:
        from . import worker_ops

        return self._call(worker_ops.issue_artifact, self.master_key, self._worker(), operation_id)

    def presign(self, key: str) -> dict[str, dict]:
        from . import worker_ops

        return self._call(worker_ops.presign, self.store, self._worker(), key)

    def restore_material(self, runtime_id: UUID) -> dict[str, Any]:
        from . import worker_ops

        return self._call(worker_ops.restore_material, self.master_key, self._worker(), runtime_id)

    def launch_material(self, runtime_id: UUID) -> dict[str, Any]:
        """Same as over HTTP: the plan as a plain dict."""
        import dataclasses

        from . import worker_ops

        m = self._call(worker_ops.launch_material, self.master_key, self._worker(), runtime_id)
        m["restore"] = {**m["restore"], "plan": to_json(dataclasses.asdict(m["restore"]["plan"]))}
        return m

    def submit_identity(self, profile_id: UUID | str, identity: dict[str, Any]) -> dict[str, Any]:
        """As the worker API does: accept (one tx), then r0 (its own transactions)."""
        import tempfile
        from pathlib import Path

        from . import initial

        pid = UUID(str(profile_id))
        op = self._call(initial.accept_identity, self._worker(), pid, identity)
        result = initial.commit_r0(self.tx, self.store, Path(tempfile.gettempdir()) / "ph-coordinator-quarantine",
                                   self.master_key, pid, op)
        return {"profile_id": str(pid), "rev": result.rev}

    def poll(self, wait_s: float = 0.0) -> list[dict[str, Any]]:
        from . import worker_ops

        return [to_json(r) for r in worker_ops.wait_for_commands(self.tx, self._worker(), wait_s)]

    def ack(self, command_id: Any, result: dict[str, Any]) -> None:
        from . import worker_ops

        self._call(worker_ops.ack_command, self._worker(), UUID(str(command_id)), result)


class _RequestsHttpClient:
    """Lightweight requests.Session adapter matching the subset of httpx.Client used by HttpCoordinator."""

    def __init__(self, base_url: str, timeout_s: float) -> None:
        import requests
        from requests.adapters import HTTPAdapter

        self._base_url = base_url.rstrip("/")
        self._timeout_s = timeout_s
        self._session = requests.Session()
        adapter = HTTPAdapter(pool_connections=64, pool_maxsize=64)
        self._session.mount("http://", adapter)
        self._session.mount("https://", adapter)

    def post(
        self,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        json: Any = None,
        timeout: float | None = None,
    ) -> Any:
        return self._session.post(
            f"{self._base_url}{path}",
            headers=headers,
            json=json,
            timeout=self._timeout_s if timeout is None else timeout,
            allow_redirects=False,
        )

    def close(self) -> None:
        self._session.close()


class HttpCoordinator:
    """The worker API client. `http` is an httpx.Client (FastAPI's TestClient
    in tests). The token is sent as a bearer header and never logged."""

    def __init__(self, base_url: str, token: str, *, http: Any = None, timeout_s: float = 15.0) -> None:
        self._own_http = http is None
        if http is not None:
            self._http = http
        else:
            try:
                import httpx

                self._http = httpx.Client(
                    base_url=base_url,
                    timeout=timeout_s,
                    follow_redirects=False,
                    limits=httpx.Limits(max_connections=128, max_keepalive_connections=64),
                )
            except ImportError:
                self._http = _RequestsHttpClient(base_url, timeout_s)
        self._auth = {"Authorization": f"Bearer {token}"}

    def _post(self, path: str, body: dict[str, Any] | None = None, timeout: float | None = None) -> Any:
        kw: dict[str, Any] = {"headers": self._auth, "json": to_json(body or {})}
        if timeout is not None and self._own_http:
            kw["timeout"] = timeout
        try:
            r = self._http.post(f"/worker/v1{path}", **kw)
        except Exception as e:  # network, TLS, timeout
            raise CoordinatorUnavailable(f"{path}: {type(e).__name__}") from e
        if r.status_code == 401:
            raise WorkerUnauthorized()
        if r.status_code >= 500:
            raise CoordinatorUnavailable(f"{path}: HTTP {r.status_code}")
        data = r.json() if r.content else {}
        if r.status_code >= 400:
            err = data.get("error") or {}
            raise core.CoordinatorError(err.get("code") or f"http_{r.status_code}", err.get("message") or "")
        return data

    # agent
    def register_worker(self, worker_id: str, worker_class: str, arch: str, boot_id: str, agent_instance: str | None,
                        host_os: str = "linux"):
        self._post("/register", {"worker_id": worker_id, "worker_class": worker_class, "arch": arch,
                                 "boot_id": boot_id, "agent_instance": agent_instance, "host_os": host_os})

    def report_images(self, worker_id: str, image_digests: dict[str, str], capacity_slots: int | None = None,
                      cpu_count: int | None = None) -> None:
        self._post("/images", {"worker_id": worker_id, "image_digests": image_digests, "capacity_slots": capacity_slots,
                               "cpu_count": cpu_count})

    def report_telemetry(self, telemetry: dict[str, Any]) -> None:
        self._post("/telemetry", {"telemetry": telemetry})

    def reconcile_held(self, worker_id: str, boot_id: str, agent_instance: str | None) -> list[dict]:
        rows = self._post("/reconcile", {"worker_id": worker_id, "boot_id": boot_id,
                                         "agent_instance": agent_instance})["held"]
        return [{**r, "id": _uuid(r["id"]), "profile_id": _uuid(r["profile_id"])} for r in rows]

    def renew(self, runtime_id: UUID, token: int, boot_id: str, sequence: int) -> core.RenewAck:
        d = self._post(f"/runtimes/{runtime_id}/renew", {"token": token, "boot_id": boot_id, "sequence": sequence})
        return core.RenewAck(d["accepted"], d["sequence"], d.get("ttl_s", 0), d.get("reason", ""))

    def activate(self, runtime_id: UUID, token: int, *, remote_url: str | None = None,
                 remote_token: str | None = None) -> None:
        body: dict[str, Any] = {"token": token}
        if remote_url and remote_token:
            body["remote_url"] = remote_url
            body["remote_token"] = remote_token
        self._post(f"/runtimes/{runtime_id}/activate", body)

    def mark_fenced(self, runtime_id: UUID, reason: str) -> None:
        self._post(f"/runtimes/{runtime_id}/fenced", {"reason": reason})

    def revoke_start(self, runtime_id: UUID) -> None:
        self._post(f"/runtimes/{runtime_id}/revoke-start")

    def confirm_stop(self, runtime_id: UUID, evidence: dict[str, Any]) -> str:
        return self._post(f"/runtimes/{runtime_id}/stop-proof", {"evidence": evidence})["state"]

    def begin_snapshot_operation(self, runtime_id: UUID, token: int, kind: str) -> tuple[UUID, int | None]:
        d = self._post(f"/runtimes/{runtime_id}/operations", {"token": token, "kind": kind})
        return UUID(d["operation_id"]), d["expected_base_rev"]

    # snapshot pipeline
    def resolve_operation(self, operation_id: UUID) -> dict[str, Any]:
        d = self._post(f"/operations/{operation_id}/resolve")
        for k in ("snapshot_id", "profile_id", "runtime_id"):
            d[k] = _uuid(d.get(k))
        return d

    def register_snapshot(self, operation_id: UUID, snapshot_id: UUID, **fields: Any) -> dict:
        return self._post(f"/operations/{operation_id}/snapshot", {"snapshot_id": snapshot_id, **fields})

    def bound_snapshot(self, operation_id: UUID) -> dict | None:
        d = self._post(f"/operations/{operation_id}/bound")["bound"]
        if d is not None:
            d["snapshot_id"] = UUID(d["snapshot_id"])
        return d

    def commit(self, operation_id: UUID, inside: Callable[[], None] | None = None) -> core.CommitResult:
        d = self._post(f"/operations/{operation_id}/commit")
        return core.CommitResult(d["rev"], d["already_committed"], d.get("orphaned", False))

    # worker-only
    def issue_artifact(self, operation_id: UUID) -> dict[str, Any]:
        d = self._post(f"/operations/{operation_id}/artifact")
        return {**d, "snapshot_id": UUID(d["snapshot_id"]), "dek": _b64(d["dek"]),
                "workspace_id": UUID(d["workspace_id"]), "profile_id": UUID(d["profile_id"])}

    def presign(self, key: str) -> dict[str, dict]:
        return self._post("/objects/presign", {"key": key})["urls"]

    def restore_material(self, runtime_id: UUID) -> dict[str, Any]:
        d = self._post(f"/runtimes/{runtime_id}/restore")
        return {"workspace_id": UUID(d["workspace_id"]), "plan": d["plan"],
                "keys": {k: _b64(v) for k, v in d["keys"].items()}}

    def launch_material(self, runtime_id: UUID) -> dict[str, Any]:
        d = self._post(f"/runtimes/{runtime_id}/launch")
        r = d["restore"]
        d["restore"] = {"workspace_id": UUID(r["workspace_id"]), "plan": r["plan"],
                        "keys": {k: _b64(v) for k, v in r["keys"].items()}}
        for k in ("runtime_id", "profile_id"):
            d[k] = UUID(d[k])
        return d

    def submit_identity(self, profile_id: UUID | str, identity: dict[str, Any]) -> dict[str, Any]:
        return self._post(f"/profiles/{profile_id}/identity", {"identity": identity})

    def poll(self, wait_s: float = 20.0) -> list[dict[str, Any]]:
        return self._post("/poll", {"wait_s": wait_s}, timeout=wait_s + 10)["commands"]

    def ack(self, command_id: UUID | str, result: dict[str, Any]) -> None:
        self._post(f"/commands/{command_id}/ack", {"result": result})


def as_client(tx_or_client: Any) -> Any:
    """Old call sites pass a transaction factory; wrap it."""
    return tx_or_client if hasattr(tx_or_client, "resolve_operation") else DbCoordinator(tx_or_client)
