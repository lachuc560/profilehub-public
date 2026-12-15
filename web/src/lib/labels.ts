/*
 * Vietnamese labels for API enums. Status is always icon + text + tone,
 * never color alone.
 */
import type { LucideIcon } from "lucide-react";
import {
  Activity,
  Ban,
  BadgeCheck,
  CircleCheck,
  CirclePlay,
  CircleX,
  CloudOff,
  FlaskConical,
  GitCompareArrows,
  Hourglass,
  LifeBuoy,
  Save,
  ServerOff,
  ShieldCheck,
  Unlink,
  Wrench,
} from "lucide-react";
import type {
  AuditResult,
  EngineId,
  ExitPolicy,
  LeaseState,
  LifecycleState,
  LoginState,
  PendingOperation,
  ProfileView,
  Readiness,
  Role,
  TargetOs,
} from "../api/types";

export type Tone = "neutral" | "success" | "info" | "warning" | "danger";

export interface StatusInfo {
  label: string;
  tone: Tone;
  icon: LucideIcon;
  description: string;
}

const PENDING_TEXT: Record<PendingOperation, string> = {
  initial: "khởi tạo lần đầu",
  import: "nhập dữ liệu phiên",
  restore: "khôi phục bản lưu",
  recovery: "khôi phục sau sự cố",
};

export function stateInfo(state: LifecycleState, pending: PendingOperation | null): StatusInfo {
  switch (state) {
    case "maintenance":
      if (pending === "initial") {
        return {
          label: "Đang khởi tạo",
          tone: "neutral",
          icon: Hourglass,
          description: "Chờ hệ thống sinh identity và lưu bản đầu tiên.",
        };
      }
      return {
        label: "Bảo trì",
        tone: "neutral",
        icon: Wrench,
        description: pending
          ? `Profile đang được giữ để ${PENDING_TEXT[pending]}; chưa mở được.`
          : "Profile đang được giữ để bảo trì; chưa mở được.",
      };
    case "ready":
      return { label: "Sẵn sàng", tone: "success", icon: CircleCheck, description: "Phiên cuối đã lưu xong; mở được." };
    case "starting":
      return { label: "Đang mở", tone: "info", icon: CirclePlay, description: "Đang khởi động trình duyệt từ bản lưu gần nhất." };
    case "running":
      return { label: "Đang sử dụng", tone: "info", icon: Activity, description: "Một người đang giữ quyền dùng profile này." };
    case "closing":
      return {
        label: "Đang lưu Telegram",
        tone: "info",
        icon: Save,
        description: "Đang đóng trình duyệt, xuất cookie và tải bản lưu mã hóa lên Telegram. Không tắt máy cho tới khi chuyển về Sẵn sàng.",
      };
    case "recovery_required":
      return {
        label: "Đã dừng, cần khôi phục",
        tone: "danger",
        icon: LifeBuoy,
        description: "Trình duyệt đã dừng nhưng thay đổi cuối chưa được lưu; cần quản trị khôi phục hoặc chấp nhận bản lưu gần nhất trước khi mở lại.",
      };
    case "sync_error":
      return { label: "Lỗi đồng bộ", tone: "danger", icon: CloudOff, description: "Không lưu được bản phiên mới; bản lưu trước vẫn còn." };
    case "conflict":
      return {
        label: "Xung đột phiên",
        tone: "danger",
        icon: GitCompareArrows,
        description: "Có hai bản phiên khác nhau; cần chọn bản giữ lại.",
      };
    case "binding_conflict":
      return {
        label: "Xung đột gán proxy",
        tone: "warning",
        icon: Unlink,
        description: "Proxy của profile đã gán cho profile khác; cần chọn proxy mới.",
      };
    case "runtime_incompatible":
      return {
        label: "Không có máy chạy phù hợp",
        tone: "warning",
        icon: ServerOff,
        description: "Chưa có máy chạy được engine/kiến trúc của profile này.",
      };
  }
}

/** Short label for the state filter (no pending_operation context there). */
export function stateFilterLabel(state: LifecycleState): string {
  if (state === "maintenance") return "Bảo trì / Đang khởi tạo";
  return stateInfo(state, null).label;
}

const REASONS: Record<string, string> = {
  waiting_for_worker: "Chờ hệ thống chạy trình duyệt",
  proxy_reassigned: "Proxy đã được gán cho profile khác khi khôi phục từ thùng rác",
};

export function reasonLabel(reason: string | null): string | null {
  if (!reason) return null;
  // "accepted_head_by_admin:<admin id>:<note>" (backend core.accept_head)
  if (reason.startsWith("accepted_head_by_admin:")) {
    const note = reason.split(":").slice(2).join(":").trim();
    return note ? `Quản trị đã chấp nhận bản lưu gần nhất: “${note}”` : "Quản trị đã chấp nhận bản lưu gần nhất";
  }
  return REASONS[reason] ?? reason;
}

export function pendingLabel(p: PendingOperation | null): string {
  if (!p) return "Không có";
  return {
    initial: "Khởi tạo (initial)",
    import: "Nhập phiên (import)",
    restore: "Khôi phục (restore)",
    recovery: "Khôi phục sự cố (recovery)",
  }[p];
}

export function readinessInfo(r: Readiness): StatusInfo {
  switch (r) {
    case "experimental":
      return { label: "Thử nghiệm", tone: "warning", icon: FlaskConical, description: "Chưa qua gate; chỉ dùng môi trường thử nghiệm." };
    case "dev_verified":
      return {
        label: "Đã kiểm DEV",
        tone: "neutral",
        icon: BadgeCheck,
        description: "Đã chạy được trên máy DEV; chưa qualify production.",
      };
    case "qualified":
      return { label: "Đã qualify", tone: "success", icon: ShieldCheck, description: "Đã kiểm đạt trên máy chạy chính thức." };
  }
}

export function resultInfo(r: AuditResult): StatusInfo {
  switch (r) {
    case "ok":
      return { label: "Thành công", tone: "success", icon: CircleCheck, description: "" };
    case "denied":
      return { label: "Bị từ chối", tone: "danger", icon: Ban, description: "" };
    case "error":
      return { label: "Lỗi", tone: "danger", icon: CircleX, description: "" };
  }
}

export const TARGET_OS_LABEL: Record<TargetOs, string> = { windows: "Windows", macos: "macOS", linux: "Linux" };

export const EXIT_POLICY_LABEL: Record<ExitPolicy, string> = {
  static_ip: "IP cố định",
  country: "Theo quốc gia",
  sticky_unpinned: "Sticky không ghim",
};

export const EXIT_POLICY_HINT: Record<ExitPolicy, string> = {
  static_ip: "Luôn ra cùng một IP.",
  country: "IP có thể đổi nhưng luôn trong một quốc gia.",
  sticky_unpinned: "IP giữ trong một phiên nhưng không cam kết cố định.",
};

export const ROLE_LABEL: Record<Role, string> = { admin: "Quản trị", staff: "Nhân viên" };

const AUDIT_ACTIONS: Record<string, string> = {
  "auth.login": "Đăng nhập",
  "auth.logout": "Đăng xuất",
  "auth.mfa_verify": "Xác thực hai lớp",
  "auth.mfa_enroll_start": "Bắt đầu bật xác thực hai lớp",
  "auth.mfa_enroll": "Bật xác thực hai lớp",
  "auth.change_password": "Đổi mật khẩu",
  "auth.mfa_reset": "Đặt lại xác thực hai lớp",
  "auth.session_revoke": "Đăng xuất một phiên khác",
  "auth.session_revoke_others": "Đăng xuất mọi phiên khác",
  "profile.create": "Tạo profile",
  "profile.batch_create": "Tạo nhiều profile",
  "profile.update": "Sửa profile",
  "profile.delete": "Chuyển profile vào thùng rác",
  "profile.restore": "Khôi phục profile",
  "profile.purge": "Xóa vĩnh viễn profile",
  "profile.empty_trash": "Dọn thùng rác",
  "profile.bulk": "Thao tác hàng loạt",
  "profile.accept_head": "Chấp nhận bản lưu gần nhất",
  "profile.export_bundle": "Xuất trọn gói profile",
  "profile.import_bundle": "Nhập trọn gói profile",
  "profile.update_location": "Đổi múi giờ & ngôn ngữ",
  "profile.align_geo": "Khớp GEO theo proxy",
  "profile.auto_align_geo": "Tự khớp GEO theo proxy",
  "runtime.open_requested": "Yêu cầu mở",
  "runtime.close_requested": "Yêu cầu đóng",
  "runtime.auto_close_idle": "Tự đóng vì không hoạt động",
  "runtime.power_off_proof": "Xác nhận máy worker đã tắt",
  "proxy.create": "Thêm proxy",
  "proxy.update": "Sửa proxy",
  "proxy.delete": "Xóa proxy",
  "proxy.assign": "Gán proxy cho profile",
  "proxy.replace": "Đổi proxy cho profile",
  "proxy.unassign": "Gỡ proxy khỏi profile",
  "proxy.check": "Kiểm tra proxy",
  "proxy.check_bulk": "Kiểm tra nhiều proxy",
  "operator.create": "Tạo nhân sự",
  "operator.disable": "Khóa tài khoản",
  "operator.enable": "Mở khóa tài khoản",
  "operator.set_role": "Đổi vai trò",
  "operator.delete": "Xóa tài khoản",
  "operator.revoke_sessions": "Đăng xuất mọi phiên",
  "grant.upsert": "Gán quyền",
  "grant.delete": "Gỡ quyền",
  "group.create": "Tạo thư mục",
  "group.rename": "Đổi tên thư mục",
  "group.delete": "Xóa thư mục",
  "machine.token_create": "Tạo token máy chạy",
  "machine.token_revoke": "Thu hồi token máy chạy",
  "fixtures.seed": "Nạp dữ liệu mẫu",
  "vault.account_add": "Thêm tài khoản",
  "vault.credentials_update": "Cập nhật thông tin đăng nhập",
  "vault.account_unbind": "Gỡ tài khoản",
  "vault.login_status": "Đánh dấu trạng thái đăng nhập",
  "vault.reveal_password": "Copy mật khẩu",
  "vault.current_totp": "Xem mã 2FA",
};

export function auditActionLabel(action: string): string {
  return AUDIT_ACTIONS[action] ?? action;
}

export const AUDIT_ACTION_PREFIXES: { value: string; label: string }[] = [
  { value: "auth.", label: "Đăng nhập & xác thực" },
  { value: "profile.", label: "Profile" },
  { value: "runtime.", label: "Mở / đóng profile" },
  { value: "proxy.", label: "Proxy" },
  { value: "operator.", label: "Nhân sự" },
  { value: "grant.", label: "Quyền" },
  { value: "group.", label: "Thư mục" },
  { value: "machine.", label: "Máy chạy" },
  { value: "vault.", label: "Vault (tài khoản)" },
  { value: "fixtures.", label: "Dữ liệu mẫu" },
];

export const GRANT_FLAG_LABEL = {
  can_run: "Mở và dùng profile",
  can_view_credentials: "Xem thông tin đăng nhập",
  can_edit_config: "Sửa cấu hình",
  can_export_session: "Xuất phiên",
} as const;

/* Why "Mở" is unavailable (tooltip on the disabled button). The API stays the judge. */
export const RUN_NO_PROXY = "Chưa có proxy: gán một proxy riêng cho profile trước khi mở";
export const RUN_NO_PERMISSION = "Bạn chưa được cấp quyền mở profile này";
export const RUN_QUEUED_BY_OTHER = "Người khác đang chờ mở profile này";
/** Mở still works without a worker online: the open waits for a slot. */
export const RUN_NO_WORKER_HINT = "Máy này chưa mở ứng dụng ProfileHub Desktop (hoặc đang ngoại tuyến).";
export const RUN_CLOSING = "Đang đóng & lưu cookie lên Telegram…";
/** The backend closes (and saves) a live runtime after 30 min without a heartbeat from its holder's app. */
export const AUTO_CLOSE_HINT = "Tự đóng sau 30 phút không hoạt động";
export const AUTO_CLOSE_DETAIL =
  "Profile đang mở được tự đóng (lưu phiên như đóng thường) nếu ProfileHub không mở trên trình duyệt của bạn trong 30 phút. Để tab này mở là đủ.";
/** Remote view and paste-into-remote come with M3. */
export const REMOTE_VIEW_REASON = "Xem từ xa có ở M3";
export const PROXY_CHECK_DISABLED_REASON = "Chưa kiểm được: công cụ kiểm IP chưa bật";

/** Labels a person sets; shown as "Nhân sự đánh dấu", never as a system state. */
export const LOGIN_STATE_LABEL: Record<LoginState, string> = {
  not_logged_in: "Chưa đăng nhập",
  logged_in_by_operator: "Đã đăng nhập",
  needs_relogin: "Cần đăng nhập lại",
  locked_or_restricted: "Bị khóa / hạn chế",
};

export const PLATFORM_SUGGESTIONS = [
  "facebook",
  "ebay",
  "etsy",
  "poshmark",
  "tiktokshop",
  "amazon",
  "instagram",
  "tiktok",
  "shopee",
  "lazada",
  "google",
  "zalo",
  "x",
  "youtube",
];

export function platformLabel(p: string): string {
  const known: Record<string, string> = {
    facebook: "Facebook",
    instagram: "Instagram",
    tiktok: "TikTok",
    shopee: "Shopee",
    lazada: "Lazada",
    google: "Google",
    zalo: "Zalo",
    x: "X",
    youtube: "YouTube",
    amazon: "Amazon",
    ebay: "eBay",
    etsy: "Etsy",
    poshmark: "Poshmark",
    tiktokshop: "TikTok Shop",
  };
  return known[p] ?? p;
}

export const INJECT_DISABLED_REASON = "Dán vào remote cần xem từ xa: có ở M3";

export const LEASE_LABEL: Record<LeaseState, string> = {
  starting: "Đang khởi động",
  active: "Đang chạy",
  closing: "Đang đóng và lưu",
  expired: "Mất liên lạc (hết hạn)",
};

/** Login-label tone for the small dots in list rows (operator labels, not verified). */
export function loginTone(state: LoginState | null): Tone {
  switch (state) {
    case "logged_in_by_operator":
      return "success";
    case "needs_relogin":
      return "warning";
    case "locked_or_restricted":
      return "danger";
    default:
      return "neutral";
  }
}

export const VIEW_LABEL: Record<ProfileView, string> = {
  all: "Tất cả",
  mine: "Của tôi",
  running: "Đang chạy",
  attention: "Cần xử lý",
  initializing: "Đang khởi tạo",
  no_proxy: "Chưa có proxy",
  needs_login: "Chưa đăng nhập",
};

export const VIEW_HINT: Record<ProfileView, string> = {
  all: "Mọi profile bạn được xem",
  mine: "Profile giao cho bạn phụ trách",
  running: "Đang mở, đang dùng hoặc đang đóng và lưu",
  attention: "Lỗi phiên/đồng bộ, xung đột, thiếu máy chạy, hoặc tài khoản cần đăng nhập lại / bị khóa",
  initializing: "Chờ hệ thống sinh identity và lưu bản đầu tiên",
  no_proxy: "Chưa gán proxy: chưa đủ cấu hình để mở",
  needs_login: "Có tài khoản chưa đăng nhập hoặc cần đăng nhập lại (theo nhân sự đánh dấu)",
};

export const ENGINE_SHORT: Record<EngineId, string> = {
  fingerprint_chromium: "fingerprint-chromium",
  shardx_chromium: "ShardX 158",
  aliasmode_chromium: "Aliasmode 159",
  aliasmode_firefox: "Aliasmode Firefox 159",
  chromaphore_chromium: "Chromaphore 158",
};
export const ENGINE_GLYPH: Record<EngineId, string> = {
  fingerprint_chromium: "F",
  shardx_chromium: "S",
  aliasmode_chromium: "A",
  aliasmode_firefox: "FX",
  chromaphore_chromium: "C",
};
export const ENGINE_IDS: readonly EngineId[] = [
  "aliasmode_chromium",
  "aliasmode_firefox",
  "shardx_chromium",
  "chromaphore_chromium",
  "fingerprint_chromium",
];
export const TARGET_OS_IDS: readonly TargetOs[] = ["windows", "macos", "linux"];

export const SNAPSHOT_KIND_LABEL: Record<string, string> = {
  initial: "Khởi tạo (r0)",
  checkpoint: "Checkpoint",
  close: "Đóng sạch",
  import: "Nhập cookie",
  restore: "Khôi phục",
  recovery: "Phục hồi sau sự cố",
};
