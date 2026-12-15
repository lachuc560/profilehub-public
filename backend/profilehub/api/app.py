"""FastAPI application for the control plane (M1).

Auth is the operator session cookie (`ph_session`, HttpOnly, Secure,
SameSite=Strict) plus the CSRF header on every mutation. All business rules
live in profilehub.services; routes only translate HTTP to service calls.
"""


import contextlib
import ipaddress
import os
from collections.abc import AsyncIterator, Iterator
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends, FastAPI, File, Form, Query, Request, Response, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StrictBool

from .. import db
from ..config import Settings, load_settings
import logging

from ..coordinator import initial, worker_ops
from ..coordinator.placement import max_cpu_count
from ..engines import ENGINE_LABELS, ENGINE_ROLES, devices
from ..services import auth, client_update, cookies, operators, presets, profile_bundle, profiles, proxies, rbac, runtimes, vault
from ..services import machines as machine_service
from ..services import monitor as monitor_service
from ..services import remote as remote_service
from ..services import telegram_storage as tg_storage
from ..services.common import Ctx, ServiceError, audit, set_master_key

log = logging.getLogger("profilehub.api")
SESSION_COOKIE = "ph_session"
CSRF_COOKIE = "ph_csrf"
API = "/api/v1"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        set_master_key(settings.master_key())
        db.init_pool(settings.database_url)
        try:
            yield
        finally:
            db.close_pool()

    is_prod = settings.environment == "production"
    app = FastAPI(
        title="ProfileHub API",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None if is_prod else f"{API}/docs",
        openapi_url=None if is_prod else f"{API}/openapi.json",
        redoc_url=None,
    )
    app.state.settings = settings

    @app.exception_handler(ServiceError)
    async def service_error(_request: Request, exc: ServiceError) -> JSONResponse:
        body: dict[str, Any] = {"code": exc.code, "message": exc.message}
        if exc.action:
            body["action"] = exc.action
        body.update({k: v for k, v in exc.extra.items() if isinstance(v, str | int | bool)})
        return JSONResponse({"error": body}, status_code=exc.status, headers={"Cache-Control": "no-store"})

    @app.middleware("http")
    async def security_headers(request: Request, call_next):  # type: ignore[no-untyped-def]
        # Mutations from a browser must come from an allowed origin (CSRF / DNS rebinding).
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            if origin and settings.allowed_origins and origin not in settings.allowed_origins:
                return JSONResponse({"error": {"code": "bad_origin", "message": "Nguồn yêu cầu không được phép."}},
                                    status_code=403)
        response = await call_next(request)
        response.headers.setdefault("Cache-Control", "no-store")
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self' ws: wss:; "
            "frame-ancestors 'none'; object-src 'none'; base-uri 'none'",
        )
        if settings.cookie_secure and settings.environment == "production":
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response

    # -- dependencies --------------------------------------------------------

    def conn() -> Iterator[Any]:
        with db.tx() as c:
            yield c

    # scope="function": the transaction COMMITs before the response is sent, so an
    # answer (an ACK to a worker, a 200 to a person) always means it is durable.
    Conn = Annotated[Any, Depends(conn, scope="function")]

    def _ip(request: Request) -> str | None:
        host = request.client.host if request.client else None
        try:
            return str(ipaddress.ip_address(host)) if host else None
        except ValueError:
            return None

    def session_any(request: Request, c: Conn) -> auth.SessionInfo:
        info = auth.resolve_session(c, request.cookies.get(SESSION_COOKIE), settings.session_idle_minutes)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            auth.check_csrf(info, request.headers.get("x-csrf-token"))
        return info

    SessionAny = Annotated[auth.SessionInfo, Depends(session_any)]

    def ctx_dep(info: SessionAny) -> Ctx:
        auth.require_mfa_passed(info)
        return info.ctx

    CtxDep = Annotated[Ctx, Depends(ctx_dep)]

    def set_session_cookies(response: Response, new: auth.NewSession) -> None:
        max_age = settings.session_absolute_hours * 3600
        response.set_cookie(SESSION_COOKIE, new.token, max_age=max_age, httponly=True,
                            secure=settings.cookie_secure, samesite="strict", path="/")
        response.set_cookie(CSRF_COOKIE, new.csrf, max_age=max_age, httponly=False,
                            secure=settings.cookie_secure, samesite="strict", path="/")

    def me_payload(info: auth.SessionInfo) -> dict[str, Any]:
        return {
            "operator": {"id": info.ctx.operator_id, "name": info.ctx.name, "email": info.email, "role": info.ctx.role},
            "mfa": {"passed": info.mfa_passed, "enabled": info.mfa_enabled, "required": info.mfa_required},
        }

    # -- auth ------------------------------------------------------------------

    class LoginBody(BaseModel):
        email: str = Field(max_length=254)
        password: str = Field(max_length=256)

    @app.post(f"{API}/auth/login")
    def login(body: LoginBody, request: Request, response: Response, c: Conn) -> dict[str, Any]:
        new = auth.login(c, body.email, body.password, _ip(request), request.headers.get("user-agent"),
                         settings.session_idle_minutes, settings.session_absolute_hours)
        set_session_cookies(response, new)
        return me_payload(new.info)

    @app.post(f"{API}/auth/logout")
    def logout(info: SessionAny, response: Response, c: Conn) -> dict[str, bool]:
        auth.logout(c, info)
        response.delete_cookie(SESSION_COOKIE, path="/")
        response.delete_cookie(CSRF_COOKIE, path="/")
        return {"ok": True}

    @app.get(f"{API}/auth/me")
    def me(info: SessionAny) -> dict[str, Any]:
        return me_payload(info)

    class CodeBody(BaseModel):
        code: str = Field(max_length=12)

    @app.post(f"{API}/auth/mfa/verify")
    def mfa_verify(body: CodeBody, response: Response, info: SessionAny, c: Conn) -> dict[str, Any]:
        tokens = auth.verify_mfa(c, info, body.code)
        set_session_cookies(response, auth.NewSession(tokens[0], tokens[1], info))
        return {"ok": True}

    @app.post(f"{API}/auth/mfa/enroll")
    def mfa_enroll(info: SessionAny, c: Conn) -> dict[str, Any]:
        return auth.start_enrollment(c, info)

    @app.post(f"{API}/auth/mfa/confirm")
    def mfa_confirm(body: CodeBody, response: Response, info: SessionAny, c: Conn) -> dict[str, Any]:
        tokens = auth.confirm_enrollment(c, info, body.code)
        set_session_cookies(response, auth.NewSession(tokens[0], tokens[1], info))
        return {"ok": True}

    class ChangePasswordBody(BaseModel):
        current_password: str = Field(max_length=256)
        new_password: str = Field(max_length=256)

    @app.post(f"{API}/auth/change-password")
    def change_password(body: ChangePasswordBody, response: Response, info: SessionAny, c: Conn) -> dict[str, Any]:
        auth.require_mfa_passed(info)
        out = auth.change_password(c, info, body.current_password, body.new_password)
        tokens = out.pop("_tokens", None)
        if tokens:
            set_session_cookies(response, auth.NewSession(tokens[0], tokens[1], info))
        return out

    class MfaResetBody(BaseModel):
        password: str = Field(max_length=256)
        code: str = Field(max_length=12)

    @app.post(f"{API}/auth/mfa/reset")
    def mfa_reset(body: MfaResetBody, info: SessionAny, c: Conn) -> JSONResponse:
        auth.require_mfa_passed(info)
        return JSONResponse(
            auth.reset_mfa(c, info, body.password, body.code),
            headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
        )

    @app.get(f"{API}/auth/sessions")
    def list_sessions(info: SessionAny, c: Conn) -> dict[str, Any]:
        auth.require_mfa_passed(info)
        return {"items": auth.list_sessions(c, info)}

    @app.delete(f"{API}/auth/sessions/others")
    def revoke_other_sessions(info: SessionAny, c: Conn) -> dict[str, Any]:
        auth.require_mfa_passed(info)
        return auth.revoke_other_sessions(c, info)

    @app.delete(f"{API}/auth/sessions/{{session_id}}")
    def revoke_session(session_id: UUID, info: SessionAny, c: Conn) -> dict[str, Any]:
        auth.require_mfa_passed(info)
        return auth.revoke_session(c, info, session_id)

    # -- meta ------------------------------------------------------------------

    @app.get(f"{API}/meta")
    def meta(ctx: CtxDep, c: Conn) -> dict[str, Any]:
        # The build each engine runs now (an upgrade leaves the old row, retired).
        builds = c.execute("""SELECT DISTINCT ON (engine) * FROM engine_build
                              ORDER BY engine, enabled_for_new DESC, created_at DESC""").fetchall()
        fixture = c.execute("SELECT bool_or(fixture) AS f FROM browser_profile WHERE workspace_id = %s AND deleted_at IS NULL",
                            (ctx.workspace_id,)).fetchone()["f"]
        return {
            "engines": [
                {
                    "engine": b["engine"],
                    "label": ENGINE_LABELS[b["engine"]],
                    "build_id": b["id"],
                    "browser_version": b["browser_version"],
                    "readiness": b["readiness"],
                    "enabled_for_new": b["enabled_for_new"],
                    "role": ENGINE_ROLES.get(b["engine"], "profiles"),
                    "arches": sorted(b["archive_sha256"].keys()),
                    "notes": b["notes"],
                }
                for b in builds
            ],
            "allow_experimental_engines": settings.allow_experimental_engines,
            # True only when a reconciled worker polled recently (coordinator/placement.py).
            "runtime_available": runtimes.availability(c)["workers_online"] > 0,
            "free_slots": runtimes.availability(c)["free_slots"],
            "phase": "M2",
            "has_fixture_data": bool(fixture),
            "environment": settings.environment,
        }

    @app.post(f"{API}/engines/sync")
    def sync_engines(ctx: CtxDep, c: Conn) -> dict[str, Any]:
        rbac.require_admin(ctx)
        from .. import cli as cli_mod

        synced = cli_mod.sync_engine_builds(c)
        audit(c, ctx, "engines.sync", target_kind="workspace", target_id=ctx.workspace_id,
              details={"builds": synced})
        return {"synced": synced, "count": len(synced)}

    @app.get(f"{API}/machines")
    def machines(ctx: CtxDep, c: Conn) -> dict[str, Any]:
        """Desktop machines and (for admins) server workers + issued tokens."""
        return machine_service.list_machines(c, ctx)

    class WorkerTokenCreate(BaseModel):
        worker_id: str = Field(max_length=64)
        owner_operator_id: UUID | None = None

    @app.post(f"{API}/machines/tokens", status_code=201)
    def create_machine_token(body: WorkerTokenCreate, ctx: CtxDep, c: Conn) -> JSONResponse:
        out = machine_service.create_worker_token(c, ctx, body.worker_id, body.owner_operator_id)
        return JSONResponse(out, status_code=201, headers={"Cache-Control": "no-store", "Pragma": "no-cache"})

    @app.delete(f"{API}/machines/{{worker_id}}/tokens")
    def revoke_machine_tokens(worker_id: str, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return machine_service.revoke_worker_tokens(c, ctx, worker_id)

    class PairSelfBody(BaseModel):
        hostname: str = Field(default="pc", max_length=64)
        arch: str = Field(default="", max_length=32)
        os: str = Field(default="", max_length=32)
        rotate: bool = True

    @app.post(f"{API}/machines/pair-self", status_code=201)
    def pair_self_machine(body: PairSelfBody, ctx: CtxDep, c: Conn) -> JSONResponse:
        out = machine_service.pair_self(
            c,
            ctx,
            hostname=body.hostname,
            arch=body.arch,
            os_name=body.os,
            rotate=body.rotate,
            worker_api_url=settings.worker_api_url,
        )
        return JSONResponse(out, status_code=201, headers={"Cache-Control": "no-store", "Pragma": "no-cache"})

    @app.get(f"{API}/monitor")
    def system_monitor(ctx: CtxDep, c: Conn) -> dict[str, Any]:
        """Control Plane + online/offline agent CPU, RAM, disk, and active runtime usage."""
        return monitor_service.get_system_monitor(c, ctx)

    @app.get(f"{API}/device-catalog")
    def device_catalog(ctx: CtxDep, c: Conn) -> dict[str, Any]:
        """Device presets for the create form (engines/devices.py). max_cores:
        the most CPUs an online worker of each engine has (null: unknown)."""
        return {**devices.catalog(), "max_cores": {e: max_cpu_count(c, e) for e in ENGINE_LABELS}}

    # -- profiles --------------------------------------------------------------

    @app.get(f"{API}/profiles")
    def list_profiles(
        ctx: CtxDep,
        c: Conn,
        q: str | None = Query(None, max_length=120),
        engine: str | None = None,
        group_id: UUID | None = None,
        ungrouped: bool = False,
        state: str | None = None,
        assignee_id: UUID | None = None,
        tag: str | None = Query(None, max_length=40),
        view: str = "all",
        platform: str | None = Query(None, max_length=40),
        target_os: str | None = None,
        trash: bool = False,
        sort: str = "name",
        page: int = Query(1, ge=1),
        page_size: int = Query(50, ge=1, le=100),
    ) -> dict[str, Any]:
        return profiles.list_profiles(c, ctx, q=q, engine=engine, group_id=group_id, ungrouped=ungrouped,
                                      state=state, assignee_id=assignee_id, tag=tag, view=view, platform=platform,
                                      target_os=target_os, trash=trash, sort=sort, page=page, page_size=page_size)

    @app.get(f"{API}/profiles/overview")
    def profiles_overview(ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return profiles.overview(c, ctx)

    class BulkBody(BaseModel):
        ids: list[UUID] = Field(min_length=1, max_length=100)
        action: str
        params: dict[str, Any] = Field(default_factory=dict)

    @app.post(f"{API}/profiles/bulk")
    def profiles_bulk(body: BulkBody, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return profiles.bulk(c, ctx, body.ids, body.action, body.params)

    class GeoBody(BaseModel):
        latitude: float
        longitude: float
        accuracy: float = 50

    class ScreenBody(BaseModel):
        width: int = Field(ge=320, le=8192)
        height: int = Field(ge=240, le=8192)

    class DeviceBody(BaseModel):
        kind: str = Field(max_length=20)
        screen: ScreenBody
        cores: int = Field(ge=1, le=128)
        gpu: str | None = Field(None, max_length=40)
        os_version: str | None = Field(None, max_length=20)

    class ProfileCreate(BaseModel):
        name: str = Field(max_length=120)
        engine: str = "aliasmode_chromium"
        target_os: str | None = None       # a preset fills it; required without one
        locale: str | None = Field(None, max_length=20)
        timezone: str | None = Field(None, max_length=64)
        geolocation: GeoBody | None = None
        brand: str | None = None
        device: DeviceBody | None = None  # None: a random device (engines/devices.py)
        start_urls: list[str] = Field(default_factory=list, max_length=10)
        group_id: UUID | None = None
        tags: list[str] = Field(default_factory=list, max_length=20)
        note: str = Field("", max_length=4000)
        assignee_id: UUID | None = None
        proxy_id: UUID | None = None
        # No proxy on purpose: the launch goes straight to the network (migration 0017).
        allow_direct_egress: bool = False
        # Desktop profile that follows the person between machines (migration 0018).
        roaming: bool = False
        # ShardX only: lift the host lock, the persona's OS may differ from the machine's (0020).
        allow_host_drift: bool = False
        runtime_mode: str = "server"  # "desktop": runs on a person's own Mac / PC (ADR-006)
        home_worker_id: str | None = Field(None, max_length=100)
        # A marketplace bundle (GET /presets): fills whatever the form leaves empty.
        preset: str | None = Field(None, max_length=40)
        preset_id: str | None = Field(None, max_length=40)
        device_kind: str | None = None
        platform_version: str | None = None
        # Make the identity now (engines that need no browser for it): Ready when this call returns.
        initialize_now: bool = False

    class BatchItem(BaseModel):
        name: str = Field(max_length=120)
        proxy_text: str | None = Field(None, max_length=600)
        proxy_id: UUID | None = None
        proxy_country: str | None = Field(None, max_length=2)
        locale: str | None = Field(None, max_length=20)
        timezone: str | None = Field(None, max_length=64)
        geolocation: GeoBody | None = None
        device: DeviceBody | None = None

    class ProfileBatch(BaseModel):
        engine: str = "aliasmode_chromium"
        target_os: str | None = None
        locale: str | None = Field(None, max_length=20)
        timezone: str | None = Field(None, max_length=64)
        geolocation: GeoBody | None = None
        brand: str | None = None
        group_id: UUID | None = None
        tags: list[str] = Field(default_factory=list, max_length=20)
        note: str = Field("", max_length=4000)
        assignee_id: UUID | None = None
        exit_policy: str | None = None
        proxy_country: str | None = Field(None, max_length=2)
        start_urls: list[str] = Field(default_factory=list, max_length=10)
        runtime_mode: str = "server"
        home_worker_id: str | None = Field(None, max_length=100)
        allow_direct_egress: bool = False
        preset: str | None = Field(None, max_length=40)
        preset_id: str | None = Field(None, max_length=40)
        device_kind: str | None = None
        platform_version: str | None = None
        initialize_now: bool = False
        items: list[BatchItem] = Field(min_length=1, max_length=100)

    def _init_inline(profile_id: UUID) -> None:
        """Ready at once when possible; any failure leaves the worker's identity job to do it."""
        try:
            initial.initialize_inline(db.tx, object_store(), settings.state_dir / "coordinator-quarantine",
                                      settings.master_key(), profile_id)
        except Exception as exc:  # noqa: BLE001
            log.warning("inline init skipped for %s: %s", profile_id, type(exc).__name__)

    @app.get(f"{API}/presets")
    def list_presets(ctx: CtxDep) -> dict[str, Any]:
        """Marketplace bundles (OS, locale, timezone, screen class, start URLs)."""
        return {"items": presets.catalog()}

    @app.post(f"{API}/profiles/batch", status_code=201)
    def create_profiles_batch(body: ProfileBatch, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        data = body.model_dump()
        items = data.pop("items")
        init_now = data.pop("initialize_now", False)
        if not init_now:
            return profiles.create_batch(c, ctx, data, items, settings.allow_experimental_engines)
        with db.tx() as tx_c:
            out = profiles.create_batch(tx_c, ctx, data, items, settings.allow_experimental_engines)
        for item in out["created"]:
            _init_inline(UUID(str(item["id"])))
        return out

    @app.post(f"{API}/profiles", status_code=201)
    def create_profile(body: ProfileCreate, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        data = body.model_dump()
        init_now = data.pop("initialize_now", False)
        if not init_now:
            return profiles.create(c, ctx, data, settings.allow_experimental_engines)
        with db.tx() as tx_c:
            created = profiles.create(tx_c, ctx, data, settings.allow_experimental_engines)
        _init_inline(UUID(str(created["id"])))
        with db.tx() as tx_c:
            return profiles.get(tx_c, ctx, UUID(str(created["id"])))

    @app.post(f"{API}/profiles/trash/empty")
    def empty_trash(ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return profiles.empty_trash(c, ctx)

    @app.get(f"{API}/profiles/{{profile_id}}")
    def get_profile(profile_id: UUID, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return profiles.get(c, ctx, profile_id)

    class ProfilePatch(BaseModel):
        # Unknown fields are still accepted and ignored by the service (as before); the
        # ones it does read are typed, so a wrong type is a 422 and never reaches SQL.
        model_config = {"extra": "allow"}
        name: str | None = Field(None, max_length=120)
        group_id: UUID | None = None
        tags: list[str] | None = Field(None, max_length=20)
        note: str | None = Field(None, max_length=4000)
        assignee_id: UUID | None = None
        proxy_id: UUID | None = None
        start_urls: list[str] | None = Field(None, max_length=10)
        allow_direct_egress: StrictBool | None = None
        roaming: StrictBool | None = None
        allow_host_drift: StrictBool | None = None

    @app.patch(f"{API}/profiles/{{profile_id}}")
    def patch_profile(profile_id: UUID, body: ProfilePatch, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return profiles.update(c, ctx, profile_id, body.model_dump(exclude_unset=True))

    @app.delete(f"{API}/profiles/{{profile_id}}", status_code=204)
    def delete_profile(profile_id: UUID, ctx: CtxDep, c: Conn) -> Response:
        profiles.delete(c, ctx, profile_id)
        return Response(status_code=204)

    @app.post(f"{API}/profiles/{{profile_id}}/align-geo")
    def align_profile_geo(profile_id: UUID, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        """Set timezone + locale from the profile's measured proxy exit."""
        return profiles.align_geo(c, ctx, profile_id)

    class UpdateLocationIn(BaseModel):
        timezone: str | None = Field(default=None, max_length=120)
        locale: str | None = Field(default=None, max_length=32)

    @app.patch(f"{API}/profiles/{{profile_id}}/location")
    def update_profile_location(profile_id: UUID, body: UpdateLocationIn, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        """Admin: update timezone and/or locale of a closed profile."""
        return profiles.update_location(c, ctx, profile_id, body.model_dump(exclude_none=True))

    class ProfileProxy(BaseModel):
        proxy_id: UUID | None = None  # absent: the next free proxy, same country first

    @app.post(f"{API}/profiles/{{profile_id}}/proxy")
    def set_profile_proxy(profile_id: UUID, body: ProfileProxy, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        """Attach or replace the proxy of a closed profile (audited)."""
        return proxies.replace_for_profile(c, ctx, profile_id, body.model_dump())

    @app.delete(f"{API}/profiles/{{profile_id}}/proxy")
    def clear_profile_proxy(profile_id: UUID, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return proxies.unassign_profile(c, ctx, profile_id)

    @app.post(f"{API}/profiles/{{profile_id}}/restore")
    def restore_profile(profile_id: UUID, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return profiles.restore(c, ctx, profile_id)

    @app.delete(f"{API}/profiles/{{profile_id}}/purge", status_code=204)
    def purge_profile(profile_id: UUID, ctx: CtxDep, c: Conn) -> Response:
        profiles.purge(c, ctx, profile_id)
        return Response(status_code=204)

    @app.get(f"{API}/profiles/{{profile_id}}/snapshots")
    def profile_snapshots(profile_id: UUID, ctx: CtxDep, c: Conn, limit: int = Query(50, ge=1, le=200)) -> dict[str, Any]:
        return {"items": profiles.list_snapshots(c, ctx, profile_id, limit=limit)}

    class OpenProfileBody(BaseModel):
        preferred_worker_id: str | None = Field(None, max_length=100)

    @app.post(f"{API}/profiles/{{profile_id}}/open")
    def open_profile(profile_id: UUID, request: Request, ctx: CtxDep, c: Conn,
                     body: OpenProfileBody | None = None) -> dict[str, Any]:
        preferred = (body.preferred_worker_id if body and body.preferred_worker_id else None) \
            or request.headers.get("x-profilehub-worker-id") or None
        return runtimes.open_profile(c, ctx, profile_id, allow_experimental=settings.allow_experimental_engines,
                                     preferred_worker_id=preferred)

    @app.post(f"{API}/profiles/{{profile_id}}/close")
    def close_profile(profile_id: UUID, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return runtimes.close_profile(c, ctx, profile_id)

    # -- cookies and moving a desktop profile (D3, services/cookies.py) --

    store_holder: dict[str, Any] = {}

    def object_store() -> Any:
        if "store" not in store_holder:
            try:
                base = settings.object_store()
                store_holder["store"] = tg_storage.HybridObjectStore(base, settings.database_url, settings.master_key())
            except Exception:  # noqa: BLE001 - not configured: the export says so
                store_holder["store"] = None
        return store_holder["store"]

    @app.post(f"{API}/profiles/{{profile_id}}/cookies/export")
    def export_profile_cookies(profile_id: UUID, ctx: CtxDep, c: Conn) -> JSONResponse:
        """POST (CSRF-checked): the response carries session cookies."""
        out = cookies.export_cookies(c, ctx, profile_id, object_store())
        return JSONResponse(out, headers={"Cache-Control": "no-store"})

    class CookieImportBody(BaseModel):
        text: str = Field(max_length=cookies.MAX_TEXT)

    @app.post(f"{API}/profiles/{{profile_id}}/cookies/import", status_code=201)
    def import_profile_cookies(profile_id: UUID, body: CookieImportBody, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return cookies.import_cookies(c, ctx, profile_id, body.text)

    @app.get(f"{API}/profiles/{{profile_id}}/cookies/imports")
    def profile_cookie_imports(profile_id: UUID, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return {"imports": cookies.pending_imports(c, ctx, profile_id)}

    @app.delete(f"{API}/profiles/{{profile_id}}/cookies/imports/{{import_id}}", status_code=204)
    def cancel_cookie_import(profile_id: UUID, import_id: UUID, ctx: CtxDep, c: Conn) -> Response:
        cookies.cancel_import(c, ctx, profile_id, import_id)
        return Response(status_code=204)

    class ExportBundleBody(BaseModel):
        include_proxy: bool = False
        passphrase: str | None = Field(None, max_length=200)

    @app.post(f"{API}/profiles/{{profile_id}}/export")
    def export_profile_bundle(profile_id: UUID, body: ExportBundleBody, ctx: CtxDep, c: Conn) -> Response:
        data, filename, _meta = profile_bundle.export_bundle(
            c, ctx, profile_id, object_store(), include_proxy=body.include_proxy, passphrase=body.passphrase
        )
        return Response(
            content=data,
            media_type="application/octet-stream",
            headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"},
        )

    @app.post(f"{API}/profiles/import", status_code=201)
    async def import_profile_bundle(
        ctx: CtxDep,
        file: UploadFile = File(...),
        passphrase: str | None = Form(None),
        name: str | None = Form(None),
        home_worker_id: str | None = Form(None),
        group_id: str | None = Form(None),
        import_proxy: bool = Form(True),
        allow_direct_egress: bool | None = Form(None),
    ) -> dict[str, Any]:
        raw = await file.read(profile_bundle.MAX_BUNDLE_BYTES + 1)
        if len(raw) > profile_bundle.MAX_BUNDLE_BYTES:
            raise ServiceError("bundle_too_large", "File .phprofile vượt quá giới hạn 512 MB.")
        gid = UUID(group_id) if group_id and group_id.strip() else None
        qdir = settings.state_dir / "quarantine"
        return await run_in_threadpool(
            profile_bundle.import_bundle,
            db.tx,
            ctx,
            raw,
            object_store(),
            qdir,
            settings.master_key(),
            passphrase=passphrase,
            name=name,
            home_worker_id=home_worker_id or None,
            group_id=gid,
            import_proxy=import_proxy,
            allow_direct_egress=allow_direct_egress,
        )

    class TransferBody(BaseModel):
        worker_id: str = Field(max_length=100)

    @app.post(f"{API}/profiles/{{profile_id}}/transfer")
    def transfer_profile(profile_id: UUID, body: TransferBody, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        cookies.transfer(c, ctx, profile_id, body.worker_id)
        return profiles.get(c, ctx, profile_id)

    @app.get(f"{API}/profiles/{{profile_id}}/runtime")
    def profile_runtime(profile_id: UUID, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return runtimes.runtime_status(c, ctx, profile_id)

    @app.get(f"{API}/runtimes/mine")
    def my_runtimes(ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return runtimes.my_runtimes(c, ctx)

    @app.post(f"{API}/runtimes/heartbeat")
    def runtime_heartbeat(ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return runtimes.heartbeat(c, ctx)

    class NoteBody(BaseModel):
        note: str = Field(max_length=500)

    @app.post(f"{API}/profiles/{{profile_id}}/accept-head")
    def accept_head(profile_id: UUID, body: NoteBody, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return runtimes.accept_head(c, ctx, profile_id, body.note)

    class PowerOffBody(BaseModel):
        provider_record: str = Field(max_length=500)

    @app.post(f"{API}/runtimes/{{runtime_id}}/power-off-proof")
    def power_off_proof(runtime_id: UUID, body: PowerOffBody, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return runtimes.power_off_proof(c, ctx, runtime_id, body.provider_record)

    @app.get(f"{API}/profiles/{{profile_id}}/audit")
    def profile_audit(profile_id: UUID, ctx: CtxDep, c: Conn, limit: int = Query(50, ge=1, le=200)) -> dict[str, Any]:
        rbac.effective(c, ctx, profile_id)
        rows = c.execute(
            """SELECT e.id, e.at, e.action, e.result, e.details, o.name AS actor_name, e.actor_kind
               FROM audit_event e LEFT JOIN operator o ON o.id = e.actor_id
               WHERE e.profile_id = %s ORDER BY e.at DESC, e.id DESC LIMIT %s""", (profile_id, limit)).fetchall()
        return {"items": [dict(r) for r in rows]}

    # -- vault (IMPLEMENTATION_PLAN §4.1) --------------------------------------

    @app.get(f"{API}/profiles/{{profile_id}}/accounts")
    def list_accounts(profile_id: UUID, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return {"items": vault.list_accounts(c, ctx, profile_id)}

    class AccountCreate(BaseModel):
        platform: str = Field(max_length=40)
        handle: str = Field(max_length=200)
        display_label: str | None = Field(None, max_length=120)
        login_id: str | None = Field(None, max_length=200)
        password: str | None = Field(None, max_length=500)
        totp_seed: str | None = Field(None, max_length=200)
        recovery: str | None = Field(None, max_length=2000)

    @app.post(f"{API}/profiles/{{profile_id}}/accounts", status_code=201)
    def add_account(profile_id: UUID, body: AccountCreate, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return vault.add_account(c, ctx, profile_id, body.model_dump())

    class CredentialPatch(BaseModel):
        login_id: str | None = Field(None, max_length=200)
        password: str | None = Field(None, max_length=500)
        totp_seed: str | None = Field(None, max_length=200)
        recovery: str | None = Field(None, max_length=2000)

    @app.patch(f"{API}/accounts/{{account_id}}")
    def patch_account(account_id: UUID, body: CredentialPatch, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return vault.update_credentials(c, ctx, account_id, body.model_dump(exclude_unset=True))

    @app.delete(f"{API}/accounts/{{account_id}}", status_code=204)
    def unbind_account(account_id: UUID, ctx: CtxDep, c: Conn) -> Response:
        vault.unbind(c, ctx, account_id)
        return Response(status_code=204)

    class LoginStatusBody(BaseModel):
        state: str

    @app.put(f"{API}/accounts/{{account_id}}/login-status")
    def put_login_status(account_id: UUID, body: LoginStatusBody, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return vault.set_login_status(c, ctx, account_id, body.state)

    @app.post(f"{API}/vault/accounts/{{account_id}}/reveal-password")
    def reveal_password(account_id: UUID, ctx: CtxDep, c: Conn) -> JSONResponse:
        return JSONResponse(vault.reveal_password(c, ctx, account_id),
                            headers={"Cache-Control": "no-store", "Pragma": "no-cache"})

    @app.get(f"{API}/vault/accounts/{{account_id}}/current-totp")
    def current_totp(account_id: UUID, ctx: CtxDep, c: Conn) -> JSONResponse:
        return JSONResponse(vault.current_totp(c, ctx, account_id),
                            headers={"Cache-Control": "no-store", "Pragma": "no-cache"})

    class InjectCredentialBody(BaseModel):
        account_id: UUID
        field: str = Field(pattern="^(login_id|password|totp)$")

    @app.post(f"{API}/runtimes/{{runtime_id}}/inject-credential")
    async def inject_credential(runtime_id: UUID, body: InjectCredentialBody, ctx: CtxDep) -> dict[str, Any]:
        import aiohttp

        def _prepare() -> tuple[str, str, str]:
            with db.tx() as c:
                return remote_service.prepare_credential_injection(
                    c, ctx, runtime_id, body.account_id, body.field
                )

        paste_url, token, text = await run_in_threadpool(_prepare)
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
                async with session.post(
                    paste_url,
                    json={"text": text},
                    headers={"X-PH-Token": token},
                ) as resp:
                    if resp.status >= 400:
                        raise ServiceError("paste_failed", "Không dán được vào trình duyệt đang mở.", status=502)
        except aiohttp.ClientError as exc:
            raise ServiceError("paste_failed", f"Không kết nối được tới runner: {type(exc).__name__}", status=502) from exc
        return {"ok": True}

    @app.websocket(f"{API}/runtimes/{{runtime_id}}/remote")
    async def runtime_remote_ws(websocket: WebSocket, runtime_id: UUID) -> None:
        import asyncio
        import contextlib
        import aiohttp

        origin = websocket.headers.get("origin")
        if origin and settings.allowed_origins and origin not in settings.allowed_origins:
            await websocket.close(code=4403, reason="bad_origin")
            return

        token = websocket.cookies.get(SESSION_COOKIE)

        def _auth_and_resolve() -> tuple[dict[str, Any], Ctx]:
            with db.tx() as c:
                info = auth.resolve_session(c, token, settings.session_idle_minutes)
                auth.require_mfa_passed(info)
                resolved = remote_service.resolve_remote_target(c, info.ctx, runtime_id)
                return resolved, info.ctx

        try:
            target, op_ctx = await run_in_threadpool(_auth_and_resolve)
        except ServiceError as exc:
            await websocket.close(code=4401 if exc.status == 401 else 4403, reason=exc.code)
            return

        await websocket.accept()
        try:
            async with aiohttp.ClientSession() as session:
                async with session.ws_connect(
                    target["ws_url"],
                    headers={"X-PH-Token": target["token"]},
                    heartbeat=20.0,
                    max_msg_size=4 * 1024 * 1024,
                ) as runner_ws:
                    async def browser_to_runner() -> None:
                        while True:
                            msg = await websocket.receive_text()
                            await runner_ws.send_str(msg)

                    async def runner_to_browser() -> None:
                        async for msg in runner_ws:
                            if msg.type == aiohttp.WSMsgType.BINARY:
                                await websocket.send_bytes(msg.data)
                            elif msg.type == aiohttp.WSMsgType.TEXT:
                                await websocket.send_text(msg.data)
                            elif msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.ERROR):
                                break

                    async def heartbeat_loop() -> None:
                        def _beat() -> None:
                            with db.tx() as c:
                                runtimes.heartbeat(c, op_ctx)

                        while True:
                            await asyncio.sleep(60)
                            await run_in_threadpool(_beat)

                    t1 = asyncio.create_task(browser_to_runner())
                    t2 = asyncio.create_task(runner_to_browser())
                    t3 = asyncio.create_task(heartbeat_loop())
                    done, pending = await asyncio.wait(
                        {t1, t2, t3},
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    for task in pending:
                        task.cancel()
                    for task in done:
                        with contextlib.suppress(WebSocketDisconnect, asyncio.CancelledError, Exception):
                            task.result()
        except WebSocketDisconnect:
            pass
        except Exception:
            with contextlib.suppress(Exception):
                await websocket.close(code=1011, reason="runner_unreachable")
        finally:
            with contextlib.suppress(Exception):
                await websocket.close()

    # -- proxies ---------------------------------------------------------------

    @app.get(f"{API}/proxies")
    def list_proxies(ctx: CtxDep, c: Conn, q: str | None = Query(None, max_length=120), assigned: bool | None = None,
                     page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100)) -> dict[str, Any]:
        return proxies.list_proxies(c, ctx, q=q, assigned=assigned, page=page, page_size=page_size)

    class ProxyCreate(BaseModel):
        text: str | None = Field(None, max_length=600)
        protocol: str | None = None
        host: str | None = Field(None, max_length=253)
        port: int | None = None
        username: str | None = Field(None, max_length=200)
        password: str | None = Field(None, max_length=300)
        label: str | None = Field(None, max_length=120)
        exit_policy: str | None = None
        expected_country: str | None = Field(None, max_length=2)
        note: str | None = Field(None, max_length=2000)
        # What the vendor sold (P1): shows in the list and drives the filters.
        provider: str | None = Field(None, max_length=80)
        kind: str | None = None      # datacenter | isp | residential | mobile
        rotation: str | None = None  # static | sticky | rotating
        expires_at: datetime | None = None

    @app.post(f"{API}/proxies", status_code=201)
    def create_proxy(body: ProxyCreate, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return proxies.create(c, ctx, body.model_dump())

    class ProxyBulk(BaseModel):
        lines: list[str] = Field(min_length=1, max_length=500)
        label_prefix: str | None = Field(None, max_length=80)
        provider: str | None = Field(None, max_length=80)
        kind: str | None = None
        rotation: str | None = None
        exit_policy: str | None = None
        expected_country: str | None = Field(None, max_length=2)
        note: str | None = Field(None, max_length=2000)
        expires_at: datetime | None = None

    @app.post(f"{API}/proxies/bulk")
    def create_proxies_bulk(body: ProxyBulk, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return proxies.create_bulk(c, ctx, body.model_dump())

    class ProxyCheckMany(BaseModel):
        ids: list[UUID] = Field(min_length=1, max_length=50)

    @app.post(f"{API}/proxies/check")
    def check_proxies(body: ProxyCheckMany, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return proxies.check_many(c, ctx, body.ids)

    class ProxyProbeBody(BaseModel):
        text: str = Field(max_length=600)

    @app.post(f"{API}/proxies/probe")
    def probe_proxy_text(body: ProxyProbeBody, ctx: CtxDep) -> dict[str, Any]:
        """Measure a pasted proxy line before anything is saved (nothing is stored, nothing echoed back)."""
        return proxies.probe_text(ctx, body.text)

    @app.post(f"{API}/proxies/{{proxy_id}}/check")
    def check_proxy(proxy_id: UUID, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return proxies.check(c, ctx, proxy_id)

    class ProxyAssign(BaseModel):
        profile_ids: list[UUID] = Field(min_length=1, max_length=500)
        proxy_ids: list[UUID] | None = Field(None, max_length=500)
        prefer_country: bool = True

    @app.post(f"{API}/proxies/assign")
    def assign_proxies(body: ProxyAssign, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return proxies.assign(c, ctx, body.model_dump())

    @app.get(f"{API}/proxies/{{proxy_id}}")
    def get_proxy(proxy_id: UUID, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return proxies.get(c, ctx, proxy_id)

    class ProxyPatch(BaseModel):
        label: str | None = Field(None, max_length=120)
        exit_policy: str | None = None
        expected_country: str | None = Field(None, max_length=2)
        note: str | None = Field(None, max_length=2000)
        password: str | None = Field(None, max_length=300)

    @app.patch(f"{API}/proxies/{{proxy_id}}")
    def patch_proxy(proxy_id: UUID, body: ProxyPatch, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return proxies.update(c, ctx, proxy_id, body.model_dump(exclude_unset=True))

    @app.delete(f"{API}/proxies/{{proxy_id}}", status_code=204)
    def delete_proxy(proxy_id: UUID, ctx: CtxDep, c: Conn) -> Response:
        proxies.delete(c, ctx, proxy_id)
        return Response(status_code=204)

    # -- storage (S3 / Telegram Cloud) ---------------------------------------

    @app.get(f"{API}/storage/config")
    def get_storage_config(ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return tg_storage.get_config(c, ctx)

    class StorageConfigPatch(BaseModel):
        backend: str | None = Field(None, pattern="^(s3|telegram)$")
        keep_versions: int | None = Field(None, ge=1, le=50)
        chat_id: str | None = Field(None, max_length=100)

    @app.patch(f"{API}/storage/config")
    def patch_storage_config(body: StorageConfigPatch, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return tg_storage.update_config(
            c, ctx, backend=body.backend, keep_versions=body.keep_versions, chat_id=body.chat_id
        )

    class TelegramQrStartBody(BaseModel):
        api_id: int | None = Field(None, ge=1)
        api_hash: str | None = Field(None, max_length=128)

    @app.post(f"{API}/storage/telegram/qr/start")
    def start_telegram_qr(body: TelegramQrStartBody, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return tg_storage.start_qr_login(c, ctx, body.api_id, body.api_hash)

    @app.get(f"{API}/storage/telegram/qr/{{login_id}}")
    def poll_telegram_qr(login_id: str, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return tg_storage.poll_qr_login(c, ctx, login_id)

    class TelegramPasswordBody(BaseModel):
        password: str = Field(min_length=1, max_length=256)

    @app.post(f"{API}/storage/telegram/qr/{{login_id}}/password")
    def submit_telegram_password(login_id: str, body: TelegramPasswordBody, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return tg_storage.submit_qr_password(c, ctx, login_id, body.password)

    @app.post(f"{API}/storage/telegram/test")
    def test_telegram_storage(ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return tg_storage.test_connection(c, ctx)

    @app.post(f"{API}/storage/telegram/disconnect")
    def disconnect_telegram_storage(ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return tg_storage.disconnect(c, ctx)

    # -- operators, groups, grants -------------------------------------------

    @app.get(f"{API}/operators")
    def list_operators(ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return {"items": operators.list_operators(c, ctx)}

    class OperatorCreate(BaseModel):
        email: str = Field(max_length=254)
        name: str = Field(max_length=120)
        role: str
        password: str = Field(max_length=256)
        max_runtimes: int = Field(default=50, ge=1, le=200)

    @app.post(f"{API}/operators", status_code=201)
    def create_operator(body: OperatorCreate, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return operators.create_operator(
            c, ctx, ctx.workspace_id, body.email, body.name, body.role, body.password, max_runtimes=body.max_runtimes
        )

    class OperatorPatch(BaseModel):
        disabled: bool | None = None
        role: str | None = None
        max_runtimes: int | None = Field(default=None, ge=1, le=200)

    @app.patch(f"{API}/operators/{{operator_id}}")
    def patch_operator(operator_id: UUID, body: OperatorPatch, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        rbac.require_admin(ctx)
        result: dict[str, Any] = {}
        if body.role is not None:
            result = operators.set_role(c, ctx, operator_id, body.role)
        if body.disabled is not None:
            result = operators.set_disabled(c, ctx, operator_id, body.disabled)
        if body.max_runtimes is not None:
            result = operators.set_max_runtimes(c, ctx, operator_id, body.max_runtimes)
        return result

    @app.delete(f"{API}/operators/{{operator_id}}", status_code=204)
    def delete_operator(operator_id: UUID, ctx: CtxDep, c: Conn) -> Response:
        operators.delete_operator(c, ctx, operator_id)
        return Response(status_code=204)

    @app.get(f"{API}/operators/{{operator_id}}/grants")
    def get_grants(operator_id: UUID, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return {"items": operators.list_grants(c, ctx, operator_id)}

    class GrantBody(BaseModel):
        target_kind: str
        target_id: UUID
        can_run: bool = False
        can_view_credentials: bool = False
        can_edit_config: bool = False
        can_export_session: bool = False

    @app.put(f"{API}/operators/{{operator_id}}/grants")
    def put_grant(operator_id: UUID, body: GrantBody, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return operators.upsert_grant(c, ctx, operator_id, body.model_dump())

    @app.delete(f"{API}/grants/{{grant_id}}", status_code=204)
    def delete_grant(grant_id: UUID, ctx: CtxDep, c: Conn) -> Response:
        operators.delete_grant(c, ctx, grant_id)
        return Response(status_code=204)

    @app.get(f"{API}/groups")
    def list_groups(ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return {"items": operators.list_groups(c, ctx)}

    class GroupBody(BaseModel):
        name: str = Field(max_length=80)

    @app.post(f"{API}/groups", status_code=201)
    def create_group(body: GroupBody, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return operators.create_group(c, ctx, body.name)

    @app.patch(f"{API}/groups/{{group_id}}")
    def rename_group(group_id: UUID, body: GroupBody, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return operators.rename_group(c, ctx, group_id, body.name)

    @app.delete(f"{API}/groups/{{group_id}}")
    def delete_group(group_id: UUID, ctx: CtxDep, c: Conn) -> dict[str, Any]:
        return operators.delete_group(c, ctx, group_id)

    # -- audit -----------------------------------------------------------------

    @app.get(f"{API}/audit")
    def list_audit(ctx: CtxDep, c: Conn, action: str | None = Query(None, max_length=60),
                   actor_id: UUID | None = None, profile_id: UUID | None = None,
                   page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100)) -> dict[str, Any]:
        rbac.require_admin(ctx)
        where = ["e.workspace_id = %(ws)s"]
        params: dict[str, Any] = {"ws": ctx.workspace_id}
        if action:
            where.append("e.action LIKE %(action)s")
            params["action"] = action.replace("%", "") + "%"
        if actor_id:
            where.append("e.actor_id = %(actor)s")
            params["actor"] = actor_id
        if profile_id:
            where.append("e.profile_id = %(profile)s")
            params["profile"] = profile_id
        clause = " WHERE " + " AND ".join(where)
        total = c.execute("SELECT count(*) AS n FROM audit_event e" + clause, params).fetchone()["n"]
        params.update(limit=page_size, offset=(page - 1) * page_size)
        rows = c.execute(
            """SELECT e.id, e.at, e.action, e.result, e.target_kind, e.target_id, e.profile_id, e.details,
                      e.actor_kind, o.name AS actor_name, bp.name AS profile_name
               FROM audit_event e LEFT JOIN operator o ON o.id = e.actor_id
               LEFT JOIN browser_profile bp ON bp.id = e.profile_id""" + clause
            + " ORDER BY e.at DESC, e.id DESC LIMIT %(limit)s OFFSET %(offset)s", params).fetchall()
        return {"items": [dict(r) for r in rows], "total": total, "page": page, "page_size": page_size}

    @app.get(f"{API}/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get(f"{API}/client/version")
    def client_version() -> JSONResponse:
        b = client_update.get_bundle()
        return JSONResponse(
            {
                "version": b.version,
                "sha256": b.sha256,
                "size": b.size,
                "bundle_url": f"{API}/client/bundle.zip",
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.get(f"{API}/client/bundle.zip")
    def client_bundle_zip() -> Response:
        b = client_update.get_bundle()
        return Response(
            content=b.data,
            media_type="application/zip",
            headers={
                "X-Bundle-SHA256": b.sha256,
                "ETag": f'"{b.version}"',
                "Cache-Control": "no-cache",
            },
        )

    def _require_client_auth(request: Request, c: Any) -> None:
        """Engine archives are for signed-in operators or paired desktop workers only."""
        header = request.headers.get("authorization") or ""
        if header.lower().startswith("bearer "):
            if worker_ops.authenticate(c, header[7:].strip()) is not None:
                return
        auth.resolve_session(c, request.cookies.get(SESSION_COOKIE), settings.session_idle_minutes)

    @app.get(f"{API}/client/engines")
    def client_engines(request: Request, c: Conn, os: str = Query("windows", max_length=16),
                       arch: str = Query("amd64", max_length=16)) -> JSONResponse:
        _require_client_auth(request, c)
        items = [
            {
                "engine": a.engine,
                "version": a.version,
                "folder": a.folder,
                "filename": a.filename,
                "size": a.size,
                "sha256": a.sha256,
                "download_url": f"{API}/client/engines/{a.engine}?os={os}&arch={arch}",
            }
            for a in client_update.list_engine_archives(os, arch)
        ]
        return JSONResponse({"items": items}, headers={"Cache-Control": "no-store"})

    @app.get(f"{API}/client/engines/{{engine_id}}")
    def client_engine_download(engine_id: str, request: Request, c: Conn, os: str = Query("windows", max_length=16),
                               arch: str = Query("amd64", max_length=16)) -> Response:
        _require_client_auth(request, c)
        found = client_update.get_engine_archive(engine_id, os, arch)
        if found is None:
            return JSONResponse({"error": {"code": "engine_archive_not_found",
                                           "message": "Máy chủ chưa có gói nhân này."}}, status_code=404)
        return FileResponse(found.path, media_type="application/zip", filename=found.filename,
                            headers={"X-Engine-SHA256": found.sha256, "Cache-Control": "no-store"})

    _INSTALLER_TARGETS: dict[str, tuple[str, str, str]] = {
        "windows-exe": (
            "ProfileHub-Setup-Windows-x64.exe",
            "application/vnd.microsoft.portable-executable",
            "Windows (64-bit .exe)",
        ),
        "windows-zip": (
            "ProfileHub-Client-windows-x64.zip",
            "application/zip",
            "Windows (Portable .zip)",
        ),
        "macos-arm64-dmg": (
            "ProfileHub-Client-macos-arm64.dmg",
            "application/x-apple-diskimage",
            "macOS Apple Silicon (.dmg)",
        ),
        "macos-x64-dmg": (
            "ProfileHub-Client-macos-x86_64.dmg",
            "application/x-apple-diskimage",
            "macOS Intel (.dmg)",
        ),
        "macos-zip": (
            "ProfileHub-Client-macOS-installer.zip",
            "application/zip",
            "macOS (Apple Silicon & Intel)",
        ),
    }

    def _find_installer(filename: str) -> Path | None:
        candidates: list[Path] = []
        env_dir = os.environ.get("PROFILEHUB_INSTALLERS_DIR", "").strip()
        if env_dir:
            candidates.append(Path(env_dir).expanduser() / filename)
        candidates.append(settings.state_dir / "downloads" / filename)
        candidates.append(Path(__file__).resolve().parents[3] / "build" / filename)
        for cand in candidates:
            if cand.is_file():
                return cand
        return None

    @app.get(f"{API}/client/installers")
    def client_installers() -> JSONResponse:
        items = []
        for tid, (filename, _mime, label) in _INSTALLER_TARGETS.items():
            path = _find_installer(filename)
            if path is not None:
                items.append(
                    {
                        "id": tid,
                        "label": label,
                        "filename": filename,
                        "size": path.stat().st_size,
                        "download_url": f"{API}/client/installers/{tid}",
                    }
                )
        return JSONResponse({"items": items}, headers={"Cache-Control": "no-store"})

    @app.get(f"{API}/client/installers/{{target}}")
    def client_installer_download(target: str) -> Response:
        spec = _INSTALLER_TARGETS.get(target)
        if spec is None:
            return JSONResponse({"error": {"code": "installer_not_found", "message": "Không tìm thấy gói cài đặt này."}}, status_code=404)
        filename, mime, _label = spec
        path = _find_installer(filename)
        if path is None:
            return JSONResponse({"error": {"code": "installer_not_found", "message": "Máy chủ chưa có gói cài đặt này."}}, status_code=404)
        return FileResponse(path, media_type=mime, filename=filename, headers={"Cache-Control": "no-cache"})

    # The packaged desktop app serves the built dashboard from the same origin as
    # the API, so the session and CSRF cookies stay first-party and no Vite server
    # is needed on a user's machine. Dev keeps using Vite (PROFILEHUB_WEB_DIR unset).
    web_dir = os.environ.get("PROFILEHUB_WEB_DIR")
    if web_dir and Path(web_dir).is_dir():
        _mount_dashboard(app, Path(web_dir))

    _ = audit  # re-exported for routes added later
    return app


def _mount_dashboard(app: FastAPI, root: Path) -> None:
    """Serve `web/dist`: real files when they exist, index.html for SPA routes.
    API paths are registered before this catch-all, so they never reach it."""
    from fastapi.responses import FileResponse

    index = root / "index.html"
    assets = root / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> Response:
        candidate = (root / path).resolve()
        if path and candidate.is_file() and root.resolve() in candidate.parents:
            return FileResponse(candidate)
        return FileResponse(index, headers={"Cache-Control": "no-store"})
