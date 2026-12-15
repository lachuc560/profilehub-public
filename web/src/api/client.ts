/*
 * Thin fetch wrapper for /api/v1.
 * - Session cookie is HttpOnly and sent automatically (same origin).
 * - Every mutation echoes the `ph_csrf` cookie in X-CSRF-Token.
 * - Errors become ApiError carrying the API's Vietnamese message.
 * Nothing here logs request or response bodies.
 */
import type { ApiErrorBody, ApiErrorEnvelope } from "./types";

const BASE = "/api/v1";
const TIMEOUT_MS = 20_000;
const CSRF_COOKIE = "ph_csrf";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly action: string | undefined;
  readonly extra: Readonly<Record<string, string | number | boolean>>;

  constructor(status: number, code: string, message: string, action?: string, extra: Record<string, string | number | boolean> = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.action = action;
    this.extra = extra;
  }
}

export function isApiError(e: unknown): e is ApiError {
  return e instanceof ApiError;
}

/** True when the session is gone or still needs MFA: the auth gate takes over. */
export function isAuthLoss(e: unknown): boolean {
  if (!isApiError(e)) return false;
  if (e.status === 401) return true;
  return e.status === 403 && (e.code === "mfa_required" || e.code === "mfa_enrollment_required");
}

function readCookie(name: string): string | null {
  const prefix = `${name}=`;
  for (const part of document.cookie.split(";")) {
    const item = part.trim();
    if (item.startsWith(prefix)) return decodeURIComponent(item.slice(prefix.length));
  }
  return null;
}

export type QueryValue = string | number | boolean | null | undefined;

export function buildQuery(params: Record<string, QueryValue> | undefined): string {
  if (!params) return "";
  const sp = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === "") continue;
    sp.set(key, String(value));
  }
  const s = sp.toString();
  return s ? `?${s}` : "";
}

function isErrorEnvelope(value: unknown): value is ApiErrorEnvelope {
  if (typeof value !== "object" || value === null || !("error" in value)) return false;
  const err = (value as { error: unknown }).error;
  return typeof err === "object" && err !== null && "code" in err && "message" in err;
}

function extraFields(body: ApiErrorBody): Record<string, string | number | boolean> {
  const out: Record<string, string | number | boolean> = {};
  for (const [k, v] of Object.entries(body)) {
    if (k === "code" || k === "message" || k === "action") continue;
    if (typeof v === "string" || typeof v === "number" || typeof v === "boolean") out[k] = v;
  }
  return out;
}

function combineSignals(
  external: AbortSignal | undefined,
  timeoutMs: number,
): { signal: AbortSignal; timedOut: () => boolean; done: () => void } {
  const controller = new AbortController();
  let didTimeout = false;
  const timer = window.setTimeout(() => {
    didTimeout = true;
    controller.abort();
  }, timeoutMs);
  const onAbort = () => controller.abort();
  if (external) {
    if (external.aborted) controller.abort();
    else external.addEventListener("abort", onAbort, { once: true });
  }
  return {
    signal: controller.signal,
    timedOut: () => didTimeout,
    done: () => {
      window.clearTimeout(timer);
      external?.removeEventListener("abort", onAbort);
    },
  };
}

export interface RequestOptions {
  query?: Record<string, QueryValue>;
  body?: unknown;
  signal?: AbortSignal;
}

export async function request<T>(method: "GET" | "POST" | "PATCH" | "PUT" | "DELETE", path: string, opts: RequestOptions = {}): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (opts.body !== undefined) headers["Content-Type"] = "application/json";
  if (method !== "GET") {
    const csrf = readCookie(CSRF_COOKIE);
    if (csrf) headers["X-CSRF-Token"] = csrf;
  }
  const sig = combineSignals(opts.signal, TIMEOUT_MS);
  let res: Response;
  try {
    res = await fetch(`${BASE}${path}${buildQuery(opts.query)}`, {
      method,
      headers,
      body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
      credentials: "same-origin",
      cache: "no-store",
      signal: sig.signal,
    });
  } catch (e) {
    sig.done();
    if (sig.timedOut()) {
      throw new ApiError(0, "timeout", "Máy chủ phản hồi quá lâu (hơn 20 giây). Thử lại sau ít phút.");
    }
    if (opts.signal?.aborted) throw e; // cancelled by the caller (React Query)
    throw new ApiError(0, "network", "Không kết nối được máy chủ ProfileHub. Kiểm tra mạng hoặc dịch vụ API rồi thử lại.");
  }
  sig.done();

  if (res.status === 204) return undefined as T;

  let data: unknown = null;
  const type = res.headers.get("content-type") ?? "";
  if (type.includes("application/json")) {
    try {
      data = await res.json();
    } catch {
      data = null;
    }
  }

  if (!res.ok) {
    if (isErrorEnvelope(data)) {
      const body = data.error;
      throw new ApiError(res.status, body.code, body.message, body.action, extraFields(body));
    }
    if (res.status === 422) {
      throw new ApiError(422, "validation", "Yêu cầu không hợp lệ: dữ liệu hoặc đường dẫn sai định dạng. Kiểm tra lại rồi thử lại.");
    }
    if (res.status >= 500) {
      throw new ApiError(res.status, `http_${res.status}`, `Máy chủ API gặp lỗi hoặc không phản hồi (HTTP ${res.status}). Thử lại sau.`);
    }
    throw new ApiError(res.status, `http_${res.status}`, `Yêu cầu không thành công (HTTP ${res.status}).`);
  }
  return data as T;
}

async function throwFailedResponse(res: Response): Promise<never> {
  let data: unknown = null;
  const type = res.headers.get("content-type") ?? "";
  if (type.includes("application/json")) {
    try {
      data = await res.json();
    } catch {
      data = null;
    }
  }
  if (isErrorEnvelope(data)) {
    const body = data.error;
    throw new ApiError(res.status, body.code, body.message, body.action, extraFields(body));
  }
  if (res.status === 422) {
    throw new ApiError(422, "validation", "Yêu cầu không hợp lệ: dữ liệu hoặc đường dẫn sai định dạng. Kiểm tra lại rồi thử lại.");
  }
  if (res.status >= 500) {
    throw new ApiError(res.status, `http_${res.status}`, `Máy chủ API gặp lỗi hoặc không phản hồi (HTTP ${res.status}). Thử lại sau.`);
  }
  throw new ApiError(res.status, `http_${res.status}`, `Yêu cầu không thành công (HTTP ${res.status}).`);
}

async function postBlob(path: string, body: unknown, timeoutMs = 180_000): Promise<{ blob: Blob; filename: string | null }> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  const csrf = readCookie(CSRF_COOKIE);
  if (csrf) headers["X-CSRF-Token"] = csrf;
  const sig = combineSignals(undefined, timeoutMs);
  let res: Response;
  try {
    res = await fetch(`${BASE}${path}`, {
      method: "POST",
      headers,
      body: JSON.stringify(body ?? {}),
      credentials: "same-origin",
      cache: "no-store",
      signal: sig.signal,
    });
  } catch (e) {
    sig.done();
    if (sig.timedOut()) {
      throw new ApiError(0, "timeout", "Xuất file quá lâu. Thử lại sau.");
    }
    throw new ApiError(0, "network", "Không kết nối được máy chủ ProfileHub.");
  }
  sig.done();
  if (!res.ok) await throwFailedResponse(res);
  const disp = res.headers.get("content-disposition") ?? "";
  const m = disp.match(/filename="([^"]+)"/);
  return { blob: await res.blob(), filename: m?.[1] ?? null };
}

async function postForm<T>(path: string, formData: FormData, timeoutMs = 180_000): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  const csrf = readCookie(CSRF_COOKIE);
  if (csrf) headers["X-CSRF-Token"] = csrf;
  const sig = combineSignals(undefined, timeoutMs);
  let res: Response;
  try {
    res = await fetch(`${BASE}${path}`, {
      method: "POST",
      headers,
      body: formData,
      credentials: "same-origin",
      cache: "no-store",
      signal: sig.signal,
    });
  } catch (e) {
    sig.done();
    if (sig.timedOut()) {
      throw new ApiError(0, "timeout", "Tải lên file quá lâu. Thử lại sau.");
    }
    throw new ApiError(0, "network", "Không kết nối được máy chủ ProfileHub.");
  }
  sig.done();
  if (!res.ok) await throwFailedResponse(res);
  return (await res.json()) as T;
}

export const api = {
  get: <T>(path: string, query?: Record<string, QueryValue>, signal?: AbortSignal) => request<T>("GET", path, { query, signal }),
  post: <T>(path: string, body?: unknown) => request<T>("POST", path, { body: body ?? {} }),
  patch: <T>(path: string, body: unknown) => request<T>("PATCH", path, { body }),
  put: <T>(path: string, body: unknown) => request<T>("PUT", path, { body }),
  del: <T = void>(path: string) => request<T>("DELETE", path),
  postBlob,
  postForm,
};

/** What the user can do next, from the API `action` field. */
export function actionHint(action: string | undefined): string | null {
  switch (action) {
    case "login":
      return "Đăng nhập lại";
    case "close_first":
      return "Đóng profile trước";
    case "contact_admin":
      return "Liên hệ quản trị";
    case "choose_other_proxy":
      return "Chọn proxy khác";
    case "wait_for_m2":
      return "Đợi máy chạy trình duyệt trực tuyến";
    case "wait_for_m3":
      return "Xem từ xa có ở M3";
    case "reload":
      return "Tải lại trang rồi thử lại";
    case "enroll_mfa":
      return "Bật xác thực hai lớp";
    case "verify_mfa":
      return "Nhập mã xác thực hai lớp";
    case "wait":
      return "Đợi một lúc rồi thử lại";
    case "open_existing":
      return "Dùng proxy đã có";
    case "unassign":
      return "Gỡ proxy khỏi profile trước";
    default:
      return null;
  }
}

export function errorMessage(e: unknown): string {
  if (isApiError(e)) return e.message;
  return "Đã xảy ra lỗi không xác định. Thử lại hoặc tải lại trang.";
}

let mfaResetInProgress = false;
export function setMfaResetInProgress(active: boolean): void {
  mfaResetInProgress = active;
}
export function isMfaResetInProgress(): boolean {
  return mfaResetInProgress;
}
