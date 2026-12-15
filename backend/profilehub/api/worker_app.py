"""The worker API (ADR-005): a separate ASGI app on a private listener.

Never mounted on the operator API and never published through Cloudflare
Access or the Internet. A worker authenticates with its bearer token; the
worker id comes from the credential. Each route calls one coordinator
function in one transaction, so the semantics reviewed for the in-process
calls (lease, fencing, receipt, data_state) hold unchanged over HTTP.

    uvicorn --factory profilehub.api.worker_app:create_worker_app --host <private-ip> --port 8081

No `from __future__ import annotations` here: FastAPI resolves the body
models declared inside create_worker_app from real annotations.
"""

import asyncio
import contextlib
import dataclasses
import logging
import threading
from collections.abc import AsyncIterator, Iterator
from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends, FastAPI, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .. import db
from ..config import Settings, load_settings
from ..coordinator import core, initial, placement, worker_ops
from ..coordinator.client import to_json

PREFIX = "/worker/v1"
log = logging.getLogger("profilehub.worker_api")


def _json(data: Any, status: int = 200) -> JSONResponse:
    return JSONResponse(to_json(data), status_code=status, headers={"Cache-Control": "no-store"})


def create_worker_app(settings: Settings | None = None, *, store: Any = None, scheduler: bool = True) -> FastAPI:
    settings = settings or load_settings()
    state: dict[str, Any] = {"store": store}

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        state["master_key"] = settings.master_key()  # stays in this process: never sent to a worker
        from ..services.common import set_master_key
        from ..services.telegram_storage import HybridObjectStore

        set_master_key(state["master_key"])
        if state["store"] is None:
            state["store"] = settings.object_store()
        if not isinstance(state["store"], HybridObjectStore):
            state["store"] = HybridObjectStore(state["store"], settings.database_url, state["master_key"])
        db.init_pool(settings.database_url)
        quarantine_dir = settings.state_dir / "coordinator-quarantine"
        state["quarantine_dir"] = quarantine_dir
        stop = threading.Event()
        if scheduler:  # lease expiry + queued opens (coordinator/placement.py)
            threading.Thread(target=placement.run_scheduler, args=(db.tx, stop), daemon=True,
                             kwargs={"allow_experimental": settings.allow_experimental_engines,
                                     "on_error": lambda e: log.warning("scheduler tick failed: %s", type(e).__name__),
                                     "r0": {"store": state["store"], "quarantine_dir": quarantine_dir,
                                            "master_key": state["master_key"]},
                                     "idle_minutes": settings.idle_close_minutes},
                             name="ph-scheduler").start()
        try:
            yield
        finally:
            stop.set()
            db.close_pool()

    app = FastAPI(title="ProfileHub worker API", version="0.1.0", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)

    @app.exception_handler(core.CoordinatorError)
    async def coordinator_error(_request: Request, exc: core.CoordinatorError) -> JSONResponse:
        status = 404 if isinstance(exc, worker_ops.WorkerForbidden) else 409
        text = str(exc)
        message = text[len(exc.code) + 2:] if text.startswith(exc.code + ": ") else ("" if text == exc.code else text)
        return _json({"error": {"code": exc.code, "message": message}}, status)

    def conn() -> Iterator[Any]:
        with db.tx() as c:
            yield c

    # scope="function": the transaction COMMITs before the response is sent, so an
    # answer (an ACK to a worker, a 200 to a person) always means it is durable.
    Conn = Annotated[Any, Depends(conn, scope="function")]

    class _Unauthorized(Exception):
        pass

    def worker(request: Request) -> str:
        header = request.headers.get("authorization", "")
        token = header[7:] if header.lower().startswith("bearer ") else None
        with db.tx() as c:
            worker_id = worker_ops.authenticate(c, token)
        if worker_id is None:
            raise _Unauthorized()
        return worker_id

    @app.exception_handler(_Unauthorized)
    async def unauthorized(_request: Request, _exc: Exception) -> JSONResponse:
        return _json({"error": {"code": "unauthorized", "message": "worker token missing, unknown or revoked"}}, 401)

    Worker = Annotated[str, Depends(worker)]

    def same_worker(claimed: str | None, worker_id: str) -> None:
        if claimed is not None and claimed != worker_id:
            raise core.CoordinatorError("worker_mismatch", "this token belongs to another worker id")

    # -- registration and reconcile -----------------------------------------------------

    class Register(BaseModel):
        worker_id: str = Field(max_length=100)
        worker_class: str = Field(max_length=100)
        arch: str = Field(max_length=20)
        boot_id: str = Field(max_length=200)
        agent_instance: str | None = Field(None, max_length=100)
        host_os: str = Field("linux", max_length=20)

    @app.post(f"{PREFIX}/register")
    def register(body: Register, worker_id: Worker, c: Conn) -> JSONResponse:
        same_worker(body.worker_id, worker_id)
        core.register_worker(c, worker_id, body.worker_class, body.arch, body.boot_id, agent_instance=body.agent_instance,
                             host_os=body.host_os)
        return _json({"worker_id": worker_id})

    class Images(BaseModel):
        worker_id: str = Field(max_length=100)
        image_digests: dict[str, str]
        capacity_slots: int | None = Field(None, ge=0, le=200)
        cpu_count: int | None = Field(None, ge=1, le=1024)

    @app.post(f"{PREFIX}/images")
    def images(body: Images, worker_id: Worker, c: Conn) -> JSONResponse:
        same_worker(body.worker_id, worker_id)
        core.report_images(c, worker_id, body.image_digests, body.capacity_slots, body.cpu_count)
        return _json({})

    class TelemetryBody(BaseModel):
        telemetry: dict[str, Any]

    @app.post(f"{PREFIX}/telemetry")
    def telemetry(body: TelemetryBody, worker_id: Worker, c: Conn) -> JSONResponse:
        from ..services import monitor as monitor_service

        monitor_service.save_worker_telemetry(c, worker_id, body.telemetry)
        return _json({"ok": True})

    class Reconcile(BaseModel):
        worker_id: str = Field(max_length=100)
        boot_id: str = Field(max_length=200)
        agent_instance: str | None = Field(None, max_length=100)

    @app.post(f"{PREFIX}/reconcile")
    def reconcile(body: Reconcile, worker_id: Worker, c: Conn) -> JSONResponse:
        same_worker(body.worker_id, worker_id)
        core.mark_reconciled(c, worker_id, body.boot_id, body.agent_instance)
        return _json({"held": core.unconfirmed_runtimes(c, worker_id)})

    # -- runtime lease ------------------------------------------------------------------

    class Renew(BaseModel):
        token: int
        boot_id: str = Field(max_length=200)
        sequence: int

    @app.post(f"{PREFIX}/runtimes/{{runtime_id}}/renew")
    def renew(runtime_id: UUID, body: Renew, worker_id: Worker, c: Conn) -> JSONResponse:
        worker_ops.runtime_of(c, worker_id, runtime_id)
        return _json(dataclasses.asdict(core.renew(c, runtime_id, body.token, body.boot_id, body.sequence)))

    class TokenBody(BaseModel):
        token: int
        remote_url: str | None = Field(None, max_length=300)
        remote_token: str | None = Field(None, max_length=300)

    @app.post(f"{PREFIX}/runtimes/{{runtime_id}}/activate")
    def activate(runtime_id: UUID, body: TokenBody, worker_id: Worker, c: Conn) -> JSONResponse:
        worker_ops.runtime_of(c, worker_id, runtime_id)
        remote_url = None
        secret_id = None
        if body.remote_url and body.remote_token:
            from ..services.common import store_secret
            from ..services.remote import validate_remote_url

            remote_url = validate_remote_url(body.remote_url)
            ws = c.execute(
                "SELECT p.workspace_id FROM runtime r JOIN browser_profile p ON p.id = r.profile_id WHERE r.id = %s",
                (runtime_id,),
            ).fetchone()
            if ws is not None:
                secret_id = store_secret(c, ws["workspace_id"], "runtime_control_token", body.remote_token)
        core.activate(c, runtime_id, body.token, remote_url=remote_url, remote_token_secret_id=secret_id)
        return _json({})

    class Fenced(BaseModel):
        reason: str = Field(max_length=200)

    @app.post(f"{PREFIX}/runtimes/{{runtime_id}}/fenced")
    def fenced(runtime_id: UUID, body: Fenced, worker_id: Worker, c: Conn) -> JSONResponse:
        worker_ops.runtime_of(c, worker_id, runtime_id)
        core.mark_fenced(c, runtime_id, body.reason)
        return _json({})

    @app.post(f"{PREFIX}/runtimes/{{runtime_id}}/revoke-start")
    def revoke_start(runtime_id: UUID, worker_id: Worker, c: Conn) -> JSONResponse:
        worker_ops.runtime_of(c, worker_id, runtime_id)
        core.revoke_start(c, runtime_id)
        return _json({})

    class StopProof(BaseModel):
        evidence: dict[str, Any]

    @app.post(f"{PREFIX}/runtimes/{{runtime_id}}/stop-proof")
    def stop_proof(runtime_id: UUID, body: StopProof, worker_id: Worker, c: Conn) -> JSONResponse:
        worker_ops.runtime_of(c, worker_id, runtime_id)
        same_worker(body.evidence.get("worker_id"), worker_id)
        if body.evidence.get("kind") not in ("same_boot", "new_boot"):
            # power_off is an admin's attestation (operator API), never a worker's.
            raise core.CoordinatorError("bad_evidence", "a worker proves only same_boot / new_boot stops")
        return _json({"state": core.confirm_stop(c, runtime_id, {**body.evidence, "worker_id": worker_id})})

    @app.post(f"{PREFIX}/runtimes/{{runtime_id}}/launch")
    def launch(runtime_id: UUID, worker_id: Worker, c: Conn) -> JSONResponse:
        m = worker_ops.launch_material(c, state["master_key"], worker_id, runtime_id)
        m["restore"] = {**m["restore"], "plan": dataclasses.asdict(m["restore"]["plan"])}
        return _json(m)

    @app.post(f"{PREFIX}/runtimes/{{runtime_id}}/restore")
    def restore(runtime_id: UUID, worker_id: Worker, c: Conn) -> JSONResponse:
        m = worker_ops.restore_material(c, state["master_key"], worker_id, runtime_id)
        return _json({**m, "plan": dataclasses.asdict(m["plan"])})

    # -- data operations ----------------------------------------------------------------

    class BeginOp(BaseModel):
        token: int
        kind: str = Field(pattern="^(checkpoint|close)$")

    @app.post(f"{PREFIX}/runtimes/{{runtime_id}}/operations")
    def begin_operation(runtime_id: UUID, body: BeginOp, worker_id: Worker, c: Conn) -> JSONResponse:
        worker_ops.runtime_of(c, worker_id, runtime_id)
        op_id, base = core.begin_snapshot_operation(c, runtime_id, body.token, body.kind)
        return _json({"operation_id": op_id, "expected_base_rev": base})

    @app.post(f"{PREFIX}/operations/{{operation_id}}/resolve")
    def resolve(operation_id: UUID, worker_id: Worker, c: Conn) -> JSONResponse:
        worker_ops.operation_of(c, worker_id, operation_id)
        return _json(core.resolve_operation(c, operation_id))

    @app.post(f"{PREFIX}/operations/{{operation_id}}/artifact")
    def artifact(operation_id: UUID, worker_id: Worker, c: Conn) -> JSONResponse:
        return _json(worker_ops.issue_artifact(c, state["master_key"], worker_id, operation_id))

    class Snapshot(BaseModel):
        snapshot_id: UUID
        fmt: str = Field(max_length=100)
        engine: str = Field(max_length=50)
        engine_build_id: str = Field(max_length=200)
        object_key: str | None = Field(None, max_length=500)
        ciphertext_sha256: str = Field(pattern="^[0-9a-f]{64}$")
        size: int = Field(ge=0)
        envelope: dict[str, Any]
        status: str = Field(pattern="^(quarantined|uploaded)$")
        receipt: dict[str, Any] | None = None
        base_full_rev: int | None = None

    @app.post(f"{PREFIX}/operations/{{operation_id}}/snapshot")
    def snapshot(operation_id: UUID, body: Snapshot, worker_id: Worker, c: Conn) -> JSONResponse:
        f = body.model_dump()
        sid, key, env = f.pop("snapshot_id"), f.pop("object_key"), f.pop("envelope")
        return _json(worker_ops.register_snapshot(c, worker_id, operation_id, sid, object_key_=key, envelope_=env, **f))

    @app.post(f"{PREFIX}/operations/{{operation_id}}/bound")
    def bound(operation_id: UUID, worker_id: Worker, c: Conn) -> JSONResponse:
        worker_ops.operation_of(c, worker_id, operation_id)
        return _json({"bound": core.bound_snapshot(c, operation_id)})

    @app.post(f"{PREFIX}/operations/{{operation_id}}/commit")
    def commit(operation_id: UUID, worker_id: Worker, c: Conn) -> JSONResponse:
        worker_ops.operation_of(c, worker_id, operation_id)
        return _json(dataclasses.asdict(core.commit(c, operation_id)))

    class Presign(BaseModel):
        key: str = Field(max_length=500)

    @app.post(f"{PREFIX}/objects/presign")
    def presign(body: Presign, request: Request, worker_id: Worker, c: Conn) -> JSONResponse:
        if settings.worker_api_url:
            base_url = settings.worker_api_url.rstrip("/")
        elif request.headers.get("x-forwarded-host"):
            proto = request.headers.get("x-forwarded-proto") or request.url.scheme or "https"
            base_url = f"{proto}://{request.headers['x-forwarded-host']}".rstrip("/")
        else:
            base_url = str(request.base_url).rstrip("/")
        return _json({"urls": worker_ops.presign(c, state["store"], worker_id, body.key, base_url=base_url)})

    @app.api_route(f"{PREFIX}/objects/blob", methods=["HEAD", "GET", "PUT"])
    async def object_blob(
        request: Request,
        key: str = Query(max_length=500),
        m: str = Query(pattern="^(head|get|put)$"),
        exp: int = Query(...),
        sig: str = Query(max_length=128),
    ) -> Response:
        from ..coordinator.store import StoreError
        from ..services.telegram_storage import verify_blob_sig

        if request.method.lower() != m or not verify_blob_sig(state["master_key"], m, key, exp, sig):
            return JSONResponse({"error": {"code": "forbidden", "message": "invalid or expired blob signature"}}, status_code=403)
        store = state["store"]
        try:
            if m == "head":
                ok = await run_in_threadpool(store.exists, key)
                return Response(status_code=200 if ok else 404)
            if m == "get":
                data = await run_in_threadpool(store.get, key)
                return Response(content=data, media_type="application/octet-stream", status_code=200)
            body = await request.body()
            await run_in_threadpool(store.put_verified, key, body)
            return Response(status_code=201)
        except StoreError as exc:
            return JSONResponse({"error": {"code": "store_error", "message": str(exc)[:200]}}, status_code=404 if m == "get" else 502)

    # -- new profiles: identity generated by the worker (M2-4) ---------------------------

    class IdentityBody(BaseModel):
        identity: dict[str, Any]

    @app.post(f"{PREFIX}/profiles/{{profile_id}}/identity")
    def submit_identity(profile_id: UUID, body: IdentityBody, worker_id: Worker) -> JSONResponse:
        with db.tx() as c:
            op = initial.accept_identity(c, worker_id, profile_id, body.identity)
        result = initial.commit_r0(db.tx, state["store"], state["quarantine_dir"], state["master_key"], profile_id, op)
        return _json({"profile_id": profile_id, "rev": result.rev})

    # -- commands -----------------------------------------------------------------------

    class Poll(BaseModel):
        wait_s: float = Field(20.0, ge=0, le=25)

    @app.post(f"{PREFIX}/poll")
    async def poll(body: Poll, worker_id: Worker) -> JSONResponse:
        """Long-poll without holding a worker thread while it waits: each round is
        a short DB call in the threadpool, the wait is an asyncio sleep."""
        end = asyncio.get_running_loop().time() + body.wait_s
        while True:
            rows = await run_in_threadpool(worker_ops.fetch_commands, db.tx, worker_id)
            if rows or asyncio.get_running_loop().time() >= end:
                return _json({"commands": rows})
            await asyncio.sleep(0.5)

    class Ack(BaseModel):
        result: dict[str, Any] = Field(default_factory=dict)

    @app.post(f"{PREFIX}/commands/{{command_id}}/ack")
    def ack(command_id: UUID, body: Ack, worker_id: Worker, c: Conn) -> JSONResponse:
        worker_ops.ack_command(c, worker_id, command_id, body.result)
        return _json({})

    return app
