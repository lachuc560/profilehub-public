"""Open / close / runtime status for the team (M2-2).

Permissions and audit live here; placement and the lease rules live in
coordinator/placement.py and coordinator/core.py. Refusals say plainly why,
in the words the staff screens use.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg

from ..coordinator import core, placement
from . import rbac
from .common import Conflict, Ctx, Forbidden, NotFound, ServiceError, audit

MESSAGES = {
    "profile_not_found": (NotFound, "Không tìm thấy profile."),
    "already_open": (Conflict, "Profile đang mở ở nơi khác."),
    "queued_by_other": (Conflict, "Người khác đang chờ mở profile này."),
    "not_ready": (Conflict, "Profile chưa sẵn sàng để mở."),
    "quota_exceeded": (Conflict, "Bạn đã dùng hết số profile được mở cùng lúc. Đóng bớt một profile rồi thử lại."),
    "not_open": (Conflict, "Profile không đang mở."),
    "not_holder": (Forbidden, "Chỉ người đang mở profile hoặc admin mới đóng được."),
    "lease_held": (Conflict, "Profile đang bận (đang lưu hoặc khôi phục)."),
    "runtime_unconfirmed": (Conflict, "Phiên trước chưa được xác nhận đã dừng."),
    "not_home_machine": (Conflict, "Hãy mở ứng dụng ProfileHub trên máy của bạn để chạy profile này."),
    "host_mismatch": (Conflict, "Profile này chỉ mở trên agent cùng hệ điều hành với persona: mở trên hệ điều hành "
                                "khác sẽ đổi phiên bản trình duyệt giữa hai lần đăng nhập."),
    "no_roaming_machine": (Conflict, "Chưa có máy nào của bạn đang chạy agent cho hệ điều hành của profile này."),
    "preferred_worker_forbidden": (Forbidden, "Bạn không có quyền mở profile trên máy này."),
    "preferred_worker_offline": (Conflict, "Máy này đang kết nối lại với máy chủ. Đợi vài giây rồi bấm Mở lại."),
    "preferred_worker_missing_engine": (Conflict, "Máy này đang tải hoặc chưa có nhân trình duyệt của profile này. Đợi tải xong rồi bấm Mở lại."),
    "preferred_worker_busy": (Conflict, "Máy này đã dùng hết slot chạy đồng thời. Đóng bớt một trình duyệt rồi thử lại."),
}


def _refuse(e: placement.PlacementError) -> ServiceError:
    cls, message = MESSAGES.get(e.code, (Conflict, "Không thực hiện được."))
    return cls(e.code, message)


def open_profile(conn: psycopg.Connection, ctx: Ctx, profile_id: UUID, *, allow_experimental: bool,
                 preferred_worker_id: str | None = None) -> dict[str, Any]:
    rbac.require(conn, ctx, profile_id, "can_run")
    row = conn.execute("""SELECT proxy_id, allow_direct_egress FROM browser_profile
                          WHERE id = %s AND deleted_at IS NULL""", (profile_id,)).fetchone()
    if row is None:
        raise NotFound("profile_not_found", "Không tìm thấy profile.")
    if row["proxy_id"] is None and not row["allow_direct_egress"]:
        raise Conflict("proxy_required",
                       "Profile chưa có proxy. Gán một proxy riêng, hoặc bật “Cho phép ra mạng trực tiếp” "
                       "cho profile này rồi mở lại.")
    try:
        out = placement.request_open(conn, profile_id, ctx.operator_id, allow_experimental=allow_experimental,
                                     preferred_worker_id=preferred_worker_id, is_admin=ctx.is_admin)
    except placement.PlacementError as e:
        raise _refuse(e) from e
    audit(conn, ctx, "runtime.open_requested", target_kind="profile", target_id=profile_id, profile_id=profile_id,
          details={"placed": out["runtime"] is not None,
                   "position": out["queued"]["position"] if out["queued"] else None})
    return out


def close_profile(conn: psycopg.Connection, ctx: Ctx, profile_id: UUID) -> dict[str, Any]:
    rbac.require(conn, ctx, profile_id, "can_run")
    try:
        out = placement.request_close(conn, profile_id, ctx.operator_id, ctx.is_admin)
    except placement.PlacementError as e:
        raise _refuse(e) from e
    audit(conn, ctx, "runtime.close_requested", target_kind="profile", target_id=profile_id, profile_id=profile_id)
    return out


def runtime_status(conn: psycopg.Connection, ctx: Ctx, profile_id: UUID) -> dict[str, Any]:
    rbac.require(conn, ctx, profile_id, "can_view")
    return placement.status(conn, profile_id)


def my_runtimes(conn: psycopg.Connection, ctx: Ctx) -> dict[str, Any]:
    return placement.mine(conn, ctx.operator_id)


def availability(conn: psycopg.Connection) -> dict[str, Any]:
    return {"workers_online": placement.workers_online(conn), "free_slots": placement.free_slots(conn)}


def heartbeat(conn: psycopg.Connection, ctx: Ctx) -> dict[str, Any]:
    """The holder's app is open: their runtimes are in use (M2-5 idle close)."""
    return {"runtimes": placement.heartbeat(conn, ctx.operator_id)}


def accept_head(conn: psycopg.Connection, ctx: Ctx, profile_id: UUID, note: str) -> dict[str, Any]:
    """Admin or self-owner: accept the last committed head for a profile that needs recovery
    (later, unsaved changes are lost). Audited with the operator's note."""
    rbac.require_admin_or_self_owned(conn, ctx, profile_id)
    note = (note or "").strip()
    if len(note) < 5:
        raise ServiceError("note_required", "Ghi rõ lý do (ít nhất 5 ký tự).")
    rbac.effective(conn, ctx, profile_id)
    try:
        state = core.accept_head(conn, profile_id, ctx.operator_id, note)
    except core.CoordinatorError as e:
        if e.code == "lease_held":
            unconfirmed = conn.execute(
                "SELECT 1 FROM runtime WHERE profile_id = %s AND stop_confirmed_at IS NULL LIMIT 1",
                (profile_id,),
            ).fetchone()
            if unconfirmed is not None:
                raise Conflict(
                    "lease_held",
                    "Phiên trước chưa xác nhận đã dừng. Hãy yêu cầu worker xác nhận dừng (hoặc xác nhận máy đã tắt nếu worker ngoại tuyến) trước khi chấp nhận bản lưu.",
                ) from e
        message = {"runtime_unconfirmed": "Phiên trước chưa có xác nhận đã dừng. Cần worker xác nhận hoặc xác nhận tắt máy.",
                   "lease_held": "Profile đang bận.", "no_head": "Chưa có bản lưu nào để quay về."}.get(e.code, str(e))
        raise Conflict(e.code, message) from e
    audit(conn, ctx, "profile.accept_head", target_kind="profile", target_id=profile_id, profile_id=profile_id,
          details={"note": note[:200], "state": state})
    return placement.status(conn, profile_id)


def power_off_proof(conn: psycopg.Connection, ctx: Ctx, runtime_id: UUID, provider_record: str) -> dict[str, Any]:
    """Admin: the worker that ran this runtime is powered off (e.g. a provider
    console record). Only when that worker is not online: an online worker
    proves its own stops. The data verdict stays separate (core.confirm_stop)."""
    rbac.require_admin(ctx)
    record = (provider_record or "").strip()
    if len(record) < 5:
        raise ServiceError("record_required", "Ghi mã sự kiện tắt máy của nhà cung cấp (ít nhất 5 ký tự).")
    rt = conn.execute("""SELECT r.*, w.last_seen_at > now() - make_interval(secs => %s) AS worker_online
                         FROM runtime r JOIN worker w ON w.id = r.worker_id WHERE r.id = %s""",
                      (placement.WORKER_FRESH_S, runtime_id)).fetchone()
    if rt is None:
        raise NotFound("runtime_not_found", "Không tìm thấy phiên.")
    rbac.effective(conn, ctx, rt["profile_id"])
    if rt["worker_online"]:
        raise Conflict("worker_online", "Worker vẫn đang hoạt động: hãy để worker tự xác nhận đã dừng.")
    try:
        state = core.confirm_stop(conn, runtime_id, {"kind": "power_off", "admin_id": str(ctx.operator_id),
                                                     "provider_record": record[:200]})
    except core.CoordinatorError as e:
        raise Conflict(e.code, str(e)) from e
    audit(conn, ctx, "runtime.power_off_proof", target_kind="runtime", target_id=runtime_id, profile_id=rt["profile_id"],
          details={"provider_record": record[:200], "state": state})
    return placement.status(conn, rt["profile_id"])
