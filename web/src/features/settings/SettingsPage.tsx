import { useQueryClient } from "@tanstack/react-query";
import { Activity, Check, ChevronRight, Clock, Copy, Download, KeyRound, Laptop, LogOut, Monitor, Moon, RefreshCw, RotateCcw, Rows2, Rows4, ShieldCheck, Sun } from "lucide-react";
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { errorMessage, isApiError, setMfaResetInProgress } from "../../api/client";
import {
  formatInstallerMb,
  useChangePassword,
  useClientInstallers,
  useMeta,
  useMfaConfirm,
  useMfaReset,
  useMyRuntimes,
  useRevokeOtherSessions,
  useRevokeSession,
  useSessions,
  useSyncEngines,
} from "../../api/hooks";
import type { MfaEnrollment } from "../../api/types";
import { Avatar } from "../../components/Avatar";
import { Badge } from "../../components/Badge";
import { Button } from "../../components/Button";
import { ConfirmDialog, Modal } from "../../components/Dialog";
import { Field } from "../../components/Field";
import { Segmented } from "../../components/Segmented";
import { ApiErrorAlert, EmptyState, ErrorState, InlineAlert, LoadingBlock } from "../../components/States";
import { useToast } from "../../components/Toast";
import { cx } from "../../lib/cx";
import { formatDateTime, formatFull, formatNumber, formatRelative } from "../../lib/format";
import { ENGINE_GLYPH, readinessInfo, ROLE_LABEL } from "../../lib/labels";
import { useUi, type Density, type ThemePref, type TimeMode } from "../../lib/ui";
import { CodeInput } from "../auth/CodeInput";
import { MfaEnrollPanel } from "../auth/MfaEnrollScreen";
import { useCurrentUser } from "../auth/CurrentUser";
import { useDesktopClient } from "../shell/useDesktopClient";
import { TelegramStorageCard } from "./TelegramStorageCard";
import { resetSavedViewsCache } from "../profiles/filters";
import { ENGINE_CAPABILITY, NOT_QUALIFIED_LABEL } from "../profiles/engineNotes";
import { useRuntimeAvailability } from "../runtime/MyRuntimes";
import { PageHeader } from "../shell/AppShell";

const PHASE_NOTE: Record<string, string> = {
  M1: "quản lý profile, proxy, nhân sự và quyền; chưa chạy trình duyệt.",
  M2: "mở và đóng profile trên máy chạy, lưu phiên khi đóng; xem từ xa có ở M3.",
};

function shortUserAgent(ua: string | null): string {
  if (!ua) return "Không rõ trình duyệt";
  if (ua.includes("Edg/")) return "Microsoft Edge";
  if (ua.includes("Chrome/")) return "Google Chrome / Chromium";
  if (ua.includes("Firefox/")) return "Firefox";
  if (ua.includes("Safari/")) return "Safari";
  return ua.slice(0, 48);
}

function ChangePasswordModal({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const change = useChangePassword();
  const toast = useToast();
  const [cur, setCur] = useState("");
  const [nextPw, setNextPw] = useState("");
  const [confirm, setConfirm] = useState("");
  const [errors, setErrors] = useState<{ cur?: string; next?: string; confirm?: string }>({});

  const reset = () => {
    setCur("");
    setNextPw("");
    setConfirm("");
    setErrors({});
    change.reset();
  };

  const handleOpen = (o: boolean) => {
    onOpenChange(o);
    if (!o) window.setTimeout(reset, 200);
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (change.isPending) return;
    const errs: { cur?: string; next?: string; confirm?: string } = {};
    if (!cur) errs.cur = "Nhập mật khẩu hiện tại.";
    if (nextPw.length < 12) errs.next = "Mật khẩu mới cần ít nhất 12 ký tự.";
    else if (new Set(nextPw).size < 6) errs.next = "Mật khẩu mới cần ít nhất 6 ký tự khác nhau.";
    else if (nextPw === cur) errs.next = "Mật khẩu mới phải khác mật khẩu hiện tại.";
    if (confirm !== nextPw) errs.confirm = "Hai mật khẩu chưa khớp.";
    setErrors(errs);
    if (Object.keys(errs).length) return;

    change.mutate(
      { current_password: cur, new_password: nextPw },
      {
        onSuccess: (res) => {
          toast.notify({
            tone: "success",
            title: "Đã đổi mật khẩu",
            description: res.revoked_other_sessions > 0 ? `Đã đăng xuất ${res.revoked_other_sessions} phiên khác.` : undefined,
          });
          handleOpen(false);
        },
        onError: (err) => {
          if (!isApiError(err)) return;
          if (err.code === "invalid_password") setErrors({ cur: err.message });
          else if (err.code === "weak_password" || err.code === "same_password") setErrors({ next: err.message });
        },
      },
    );
  };

  return (
    <Modal
      open={open}
      onOpenChange={handleOpen}
      title="Đổi mật khẩu"
      description="Sau khi đổi mật khẩu, mọi phiên đăng nhập khác trên các thiết bị khác sẽ bị đăng xuất."
      size="sm"
      modalLock
      onSubmit={submit}
      footer={
        <>
          <Button variant="secondary" onClick={() => handleOpen(false)}>
            Hủy
          </Button>
          <Button type="submit" variant="primary" icon={KeyRound} loading={change.isPending}>
            Lưu mật khẩu mới
          </Button>
        </>
      }
    >
      <div className="stack-4">
        <Field label="Mật khẩu hiện tại" required error={errors.cur}>
          {(f) => (
            <input
              {...f}
              className="input"
              type="password"
              value={cur}
              autoFocus
              autoComplete="current-password"
              onChange={(e) => {
                setCur(e.target.value);
                if (errors.cur) setErrors((x) => ({ ...x, cur: undefined }));
              }}
            />
          )}
        </Field>
        <Field label="Mật khẩu mới" required error={errors.next} hint="Ít nhất 12 ký tự và 6 ký tự khác nhau.">
          {(f) => (
            <input
              {...f}
              className="input"
              type="password"
              value={nextPw}
              autoComplete="new-password"
              onChange={(e) => {
                setNextPw(e.target.value);
                if (errors.next) setErrors((x) => ({ ...x, next: undefined }));
              }}
            />
          )}
        </Field>
        <Field label="Nhập lại mật khẩu mới" required error={errors.confirm}>
          {(f) => (
            <input
              {...f}
              className="input"
              type="password"
              value={confirm}
              autoComplete="new-password"
              onChange={(e) => {
                setConfirm(e.target.value);
                if (errors.confirm) setErrors((x) => ({ ...x, confirm: undefined }));
              }}
            />
          )}
        </Field>
        {change.isError && !errors.cur && !errors.next && <ApiErrorAlert error={change.error} title="Không đổi được mật khẩu" />}
      </div>
    </Modal>
  );
}

function ResetMfaModal({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const resetMfa = useMfaReset();
  const confirm = useMfaConfirm();
  const toast = useToast();
  const [password, setPassword] = useState("");
  const [curCode, setCurCode] = useState("");
  const [secret, setSecret] = useState<MfaEnrollment | null>(null);
  const [qr, setQr] = useState<string | null>(null);
  const [newCode, setNewCode] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const codeRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    setMfaResetInProgress(Boolean(open && secret));
    return () => setMfaResetInProgress(false);
  }, [open, secret]);

  useEffect(() => {
    if (!secret) return;
    let alive = true;
    import("qrcode")
      .then((QRCode) => QRCode.toString(secret.otpauth_uri, { type: "svg", errorCorrectionLevel: "M", margin: 1 }))
      .then((svg) => {
        if (alive) setQr(`data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`);
      })
      .catch(() => {
        if (alive) setQr(null);
      });
    return () => {
      alive = false;
    };
  }, [secret]);

  const resetState = () => {
    setPassword("");
    setCurCode("");
    setSecret(null);
    setQr(null);
    setNewCode("");
    setErr(null);
    setCopied(false);
    resetMfa.reset();
    confirm.reset();
  };

  const handleOpen = (o: boolean) => {
    if (!o && secret) {
      // If user cancels after resetting seed, keep modal open or let them know they must confirm.
      return;
    }
    onOpenChange(o);
    if (!o) window.setTimeout(resetState, 200);
  };

  const submitReset = (e: FormEvent) => {
    e.preventDefault();
    if (resetMfa.isPending) return;
    if (!password) {
      setErr("Nhập mật khẩu hiện tại.");
      return;
    }
    if (curCode.length !== 6) {
      setErr("Nhập mã 6 số hiện tại từ ứng dụng xác thực.");
      return;
    }
    setErr(null);
    resetMfa.mutate(
      { password, code: curCode },
      {
        onSuccess: (data) => {
          setSecret(data);
          setPassword("");
          setCurCode("");
          window.setTimeout(() => codeRef.current?.focus(), 60);
        },
        onError: (e2) => {
          if (isApiError(e2)) setErr(e2.message);
        },
      },
    );
  };

  const submitConfirm = (e: FormEvent) => {
    e.preventDefault();
    if (confirm.isPending) return;
    if (newCode.length !== 6) {
      setErr("Mã xác nhận mới gồm 6 chữ số.");
      codeRef.current?.focus();
      return;
    }
    setErr(null);
    confirm.mutate(newCode, {
      onSuccess: () => {
        setSecret(null);
        setQr(null);
        toast.notify({ tone: "success", title: "Đã đặt lại xác thực hai lớp" });
        onOpenChange(false);
        window.setTimeout(resetState, 200);
      },
      onError: (e2) => {
        setNewCode("");
        if (isApiError(e2)) setErr(e2.message);
        codeRef.current?.focus();
      },
    });
  };

  const copySeed = async () => {
    if (!secret) return;
    try {
      await navigator.clipboard.writeText(secret.seed);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      toast.notify({ tone: "danger", title: "Trình duyệt chặn clipboard" });
    }
  };

  return (
    <Modal
      open={open}
      onOpenChange={handleOpen}
      title={secret ? "Quét mã 2FA mới và xác nhận" : "Đặt lại xác thực hai lớp (2FA)"}
      description={
        secret
          ? "Quét mã QR mới bằng ứng dụng xác thực rồi nhập mã 6 số để hoàn tất."
          : "Xác minh mật khẩu và mã 2FA hiện tại để tạo khóa mới. Mọi phiên đăng nhập khác sẽ bị đăng xuất."
      }
      modalLock
      onSubmit={secret ? submitConfirm : submitReset}
      footer={
        secret ? (
          <Button type="submit" variant="primary" icon={ShieldCheck} loading={confirm.isPending}>
            Xác nhận mã mới
          </Button>
        ) : (
          <>
            <Button variant="secondary" onClick={() => handleOpen(false)}>
              Hủy
            </Button>
            <Button type="submit" variant="danger" icon={RotateCcw} loading={resetMfa.isPending}>
              Tạo mã 2FA mới
            </Button>
          </>
        )
      }
    >
      {secret ? (
        <div className="stack-4">
          {qr && (
            <div style={{ display: "flex", justifyContent: "center" }}>
              <img src={qr} alt="Mã QR xác thực hai lớp mới" width={180} height={180} style={{ borderRadius: "8px", background: "#fff", padding: "8px" }} />
            </div>
          )}
          <div className="stack-2">
            <span className="field__label">Mã bí mật (nhập thủ công nếu không quét được)</span>
            <div style={{ display: "flex", gap: "8px", alignItems: "center" }}>
              <code className="mono" style={{ flex: 1, padding: "8px 10px", background: "var(--surface-2)", borderRadius: "6px", border: "1px solid var(--border)", wordBreak: "break-all" }}>
                {secret.seed}
              </code>
              <Button variant="secondary" icon={copied ? Check : Copy} onClick={() => void copySeed()}>
                {copied ? "Đã copy" : "Copy"}
              </Button>
            </div>
          </div>
          <Field label="Mã 6 số mới" required error={err ?? undefined}>
            {(f) => <CodeInput {...f} ref={codeRef} value={newCode} onChange={setNewCode} />}
          </Field>
        </div>
      ) : (
        <div className="stack-4">
          <Field label="Mật khẩu hiện tại" required>
            {(f) => (
              <input
                {...f}
                className="input"
                type="password"
                value={password}
                autoFocus
                autoComplete="current-password"
                onChange={(e) => {
                  setPassword(e.target.value);
                  if (err) setErr(null);
                }}
              />
            )}
          </Field>
          <Field label="Mã 6 số hiện tại" required error={err ?? undefined}>
            {(f) => <CodeInput {...f} value={curCode} onChange={setCurCode} />}
          </Field>
        </div>
      )}
    </Modal>
  );
}

function SettingRow({ title, desc, children }: { title: string; desc?: string; children: ReactNode }) {
  return (
    <div className="setting-row">
      <div className="setting-row__text">
        <p className="setting-row__title">{title}</p>
        {desc && <p className="setting-row__desc">{desc}</p>}
      </div>
      <div className="setting-row__control">{children}</div>
    </div>
  );
}

export function SettingsPage() {
  const me = useCurrentUser();
  const qc = useQueryClient();
  const desktop = useDesktopClient();
  const [serverDraft, setServerDraft] = useState("");
  const [slotsDraft, setSlotsDraft] = useState("");
  useEffect(() => {
    if (desktop.server_url && !serverDraft) {
      setServerDraft(desktop.server_url);
    }
  }, [desktop.server_url, serverDraft]);
  useEffect(() => {
    if (typeof desktop.capacity_slots === "number" && !slotsDraft) {
      setSlotsDraft(String(desktop.capacity_slots));
    }
  }, [desktop.capacity_slots, slotsDraft]);
  const meta = useMeta();
  const installers = useClientInstallers();
  const syncEngines = useSyncEngines();
  const toast = useToast();
  const ui = useUi();
  const [enrolling, setEnrolling] = useState(false);
  const [pwOpen, setPwOpen] = useState(false);
  const [mfaResetOpen, setMfaResetOpen] = useState(false);
  const [revokeOthersOpen, setRevokeOthersOpen] = useState(false);
  const sessions = useSessions(true);
  const revokeOne = useRevokeSession();
  const revokeOthers = useRevokeOtherSessions();
  const avail = useRuntimeAvailability();
  const quota = useMyRuntimes((d) => d.quota).data;
  const sessionList = sessions.data ?? [];
  const otherCount = sessionList.filter((s) => !s.current).length;

  return (
    <>
      <PageHeader title="Cài đặt" />
      <div className="page page--narrow">
        <section className="card" aria-labelledby="s-account">
          <h2 className="card__title" id="s-account">
            Tài khoản của bạn
          </h2>
          <div className="account-head">
            <Avatar name={me.operator.name} size="lg" />
            <span className="stack-0">
              <span className="strong">{me.operator.name}</span>
              <span className="muted small">{me.operator.email}</span>
            </span>
            <Badge tone="neutral">{ROLE_LABEL[me.operator.role]}</Badge>
          </div>
          <SettingRow title="Mật khẩu" desc="Đổi mật khẩu định kỳ và tự động đăng xuất các thiết bị khác.">
            <Button size="sm" variant="secondary" icon={KeyRound} onClick={() => setPwOpen(true)}>
              Đổi mật khẩu
            </Button>
          </SettingRow>
          <SettingRow title="Xác thực hai lớp (2FA)" desc="Cần để copy mật khẩu hoặc xem mã 2FA trong tab Tài khoản. Bắt buộc với quản trị viên.">
            {me.mfa.enabled ? (
              <div style={{ display: "flex", gap: "8px", alignItems: "center" }}>
                <Badge tone="success" icon={ShieldCheck}>
                  Đã bật
                </Badge>
                <Button size="sm" variant="ghost" icon={RotateCcw} onClick={() => setMfaResetOpen(true)}>
                  Đặt lại 2FA
                </Button>
              </div>
            ) : (
              <Badge tone="warning">Chưa bật</Badge>
            )}
          </SettingRow>
          {!me.mfa.enabled && (
            <div className="stack-3">
              {enrolling ? (
                <div className="subcard">
                  <MfaEnrollPanel
                    onEnrolled={() => {
                      setEnrolling(false);
                      toast.notify({ tone: "success", title: "Đã bật xác thực hai lớp" });
                    }}
                  />
                </div>
              ) : (
                <Button icon={ShieldCheck} variant="primary" onClick={() => setEnrolling(true)} className="self-start">
                  Bật xác thực hai lớp
                </Button>
              )}
            </div>
          )}
        </section>

        <section className="card" aria-labelledby="s-sessions">
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "12px", marginBottom: "8px" }}>
            <h2 className="card__title" id="s-sessions" style={{ margin: 0 }}>
              Phiên đăng nhập đang hoạt động
            </h2>
            {otherCount > 0 && (
              <Button size="sm" variant="danger-ghost" icon={LogOut} onClick={() => setRevokeOthersOpen(true)}>
                Đăng xuất tất cả phiên khác ({formatNumber(otherCount)})
              </Button>
            )}
          </div>
          {sessions.isPending ? (
            <LoadingBlock lines={3} />
          ) : sessions.isError ? (
            <ErrorState error={sessions.error} onRetry={() => void sessions.refetch()} compact />
          ) : sessionList.length === 0 ? (
            <EmptyState icon={Laptop} title="Không có phiên nào" compact />
          ) : (
            <div className="stack-2">
              {sessionList.map((s) => (
                <div key={s.id} className="setting-row">
                  <div className="setting-row__text">
                    <p className="setting-row__title" style={{ display: "flex", alignItems: "center", gap: "8px" }}>
                      <span>{shortUserAgent(s.user_agent)}</span>
                      {s.current && (
                        <Badge tone="success" dot>
                          Phiên hiện tại
                        </Badge>
                      )}
                    </p>
                    <p className="setting-row__desc">
                      IP: <span className="mono">{s.ip ?? "—"}</span> · Hoạt động{" "}
                      <span title={formatFull(s.last_seen_at)}>{formatRelative(s.last_seen_at)}</span> · Tạo lúc{" "}
                      <span>{formatDateTime(s.created_at)}</span>
                    </p>
                  </div>
                  <div className="setting-row__control">
                    {!s.current && (
                      <Button
                        size="sm"
                        variant="ghost"
                        icon={LogOut}
                        loading={revokeOne.isPending && revokeOne.variables === s.id}
                        onClick={() => {
                          revokeOne.mutate(s.id, {
                            onSuccess: () => toast.notify({ tone: "success", title: "Đã đăng xuất phiên đó" }),
                            onError: (e) => toast.notify({ tone: "danger", title: "Không đăng xuất được", description: errorMessage(e) }),
                          });
                        }}
                      >
                        Đăng xuất
                      </Button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>

        <section className="card" aria-labelledby="s-ui">
          <h2 className="card__title" id="s-ui">
            Giao diện
          </h2>
          <SettingRow title="Chủ đề" desc="Theo hệ thống sẽ đổi sáng/tối cùng máy của bạn.">
            <Segmented<ThemePref>
              ariaLabel="Chủ đề giao diện"
              size="sm"
              value={ui.theme}
              onValueChange={ui.setTheme}
              options={[
                { value: "light", label: "Sáng", icon: Sun },
                { value: "dark", label: "Tối", icon: Moon },
                { value: "system", label: "Theo hệ thống", icon: Monitor },
              ]}
            />
          </SettingRow>
          <SettingRow title="Mật độ bảng" desc="Thoải mái: dòng 48px. Gọn: dòng 36px, thấy nhiều profile hơn.">
            <Segmented<Density>
              ariaLabel="Mật độ bảng"
              size="sm"
              value={ui.density}
              onValueChange={ui.setDensity}
              options={[
                { value: "comfortable", label: "Thoải mái", icon: Rows2 },
                { value: "compact", label: "Gọn", icon: Rows4 },
              ]}
            />
          </SettingRow>
          <SettingRow title="Cách hiện thời gian" desc="Dạng còn lại luôn có trong chú thích khi rê chuột.">
            <Segmented<TimeMode>
              ariaLabel="Cách hiện thời gian"
              size="sm"
              value={ui.timeMode}
              onValueChange={ui.setTimeMode}
              options={[
                { value: "relative", label: "3 giờ trước", icon: Clock },
                { value: "absolute", label: "29/09 05:34" },
              ]}
            />
          </SettingRow>
          <SettingRow
            title="Đặt lại tùy chọn giao diện"
            desc="Xóa chủ đề, mật độ, cột, số dòng mỗi trang, chế độ xem đã lưu và mẫu tạo nhanh trên trình duyệt này. Không có dữ liệu bí mật nào được lưu ở đây."
          >
            <Button
              icon={RotateCcw}
              onClick={() => {
                ui.resetPrefs();
                resetSavedViewsCache();
                toast.notify({ tone: "info", title: "Đã đặt lại tùy chọn giao diện" });
              }}
            >
              Đặt lại
            </Button>
          </SettingRow>
        </section>

        <section className="card" aria-labelledby="s-system">
          <h2 className="card__title" id="s-system">
            Hệ thống
          </h2>
          {meta.isPending ? (
            <LoadingBlock lines={4} />
          ) : meta.isError ? (
            <ErrorState error={meta.error} onRetry={() => void meta.refetch()} compact />
          ) : (
            <dl className="dl">
              <div className="dl__row">
                <dt>Môi trường</dt>
                <dd>
                  <span className="env-badge">{meta.data.environment.toUpperCase()}</span>
                </dd>
              </div>
              <div className="dl__row">
                <dt>Giai đoạn</dt>
                <dd>
                  <span className="mono">{meta.data.phase}</span>
                  {PHASE_NOTE[meta.data.phase] && <span className="muted"> — {PHASE_NOTE[meta.data.phase]}</span>}
                </dd>
              </div>
              <div className="dl__row">
                <dt>Máy chạy (worker)</dt>
                <dd>
                  {avail.online ? (
                    <Badge tone="success" dot>
                      {avail.workers !== null ? `${formatNumber(avail.workers)} máy trực tuyến` : "Có máy trực tuyến"}
                    </Badge>
                  ) : (
                    <Badge tone="warning" dot>
                      Chưa có máy nào trực tuyến
                    </Badge>
                  )}{" "}
                  <span className="muted">
                    · {avail.freeSlots === null ? "—" : formatNumber(avail.freeSlots)} slot trống
                    {!avail.online && " · profile mở sẽ chờ slot"}
                  </span>
                </dd>
              </div>
              <div className="dl__row">
                <dt>Lượt mở cùng lúc của bạn</dt>
                <dd>
                  {quota ? (
                    <>
                      <span className="num strong">
                        {formatNumber(quota.used)}/{formatNumber(quota.limit)}
                      </span>{" "}
                      <span className="muted">
                        · {formatNumber(quota.live)} đang mở, {formatNumber(quota.queued)} đang chờ slot
                      </span>
                    </>
                  ) : (
                    <span className="muted">—</span>
                  )}
                </dd>
              </div>
              <div className="dl__row">
                <dt>Engine thử nghiệm</dt>
                <dd>
                  {meta.data.allow_experimental_engines ? (
                    <Badge tone="warning">Được phép tạo profile (chỉ môi trường thử nghiệm)</Badge>
                  ) : (
                    <Badge tone="neutral">Không cho phép</Badge>
                  )}
                </dd>
              </div>
              <div className="dl__row">
                <dt>Dữ liệu mẫu</dt>
                <dd>{meta.data.has_fixture_data ? <Badge tone="warning">Có dữ liệu mẫu (fixture)</Badge> : <Badge tone="neutral">Không có</Badge>}</dd>
              </div>
            </dl>
          )}
        </section>

        <section className="card" aria-labelledby="s-engines">
          <div className="card__head">
            <h2 className="card__title" id="s-engines">
              Engine và bản build
            </h2>
            {me.operator.role === "admin" && (
              <Button
                variant="secondary"
                size="sm"
                icon={RefreshCw}
                loading={syncEngines.isPending}
                style={{ marginLeft: "auto" }}
                onClick={async () => {
                  try {
                    const res = await syncEngines.mutateAsync();
                    toast.notify({
                      tone: "success",
                      title: `Đã đồng bộ ${formatNumber(res.count)} phiên bản nhân trình duyệt`,
                    });
                  } catch (e) {
                    toast.notify({ tone: "danger", title: "Không đồng bộ được nhân", description: errorMessage(e) });
                  }
                }}
              >
                Cập nhật phiên bản nhân
              </Button>
            )}
          </div>
          {meta.isPending ? (
            <LoadingBlock lines={4} />
          ) : meta.isError ? (
            <ErrorState error={meta.error} onRetry={() => void meta.refetch()} compact />
          ) : (
            <ul className="engine-list">
              {meta.data.engines.map((e) => {
                const r = readinessInfo(e.readiness);
                return (
                  <li key={e.build_id} className="engine-list__item">
                    <div className="engine-list__head">
                      <span className={cx("engine-glyph engine-glyph--lg", `engine-glyph--${e.engine}`)} aria-hidden>
                        {ENGINE_GLYPH[e.engine]}
                      </span>
                      <span className="stack-0">
                        <strong>{e.label}</strong>
                        <span className="mono small muted">{e.browser_version}</span>
                      </span>
                      <span className="grow" />
                      <Badge tone={r.tone} icon={r.icon}>
                        {r.label}
                      </Badge>
                      <Badge tone="neutral">{e.enabled_for_new ? "Bật cho profile mới" : "Không dùng cho profile mới"}</Badge>
                    </div>
                    {e.readiness !== "qualified" && (
                      <InlineAlert tone="warning" live={false}>
                        {NOT_QUALIFIED_LABEL}. {r.description}
                      </InlineAlert>
                    )}
                    <dl className="dl dl--compact">
                      <div className="dl__row">
                        <dt>Build</dt>
                        <dd className="mono small">{e.build_id}</dd>
                      </div>
                      <div className="dl__row">
                        <dt>Kiến trúc</dt>
                        <dd>
                          {e.arches.map((a) => (
                            <span key={a} className="os-tag">
                              {a}
                            </span>
                          ))}
                        </dd>
                      </div>
                      <div className="dl__row">
                        <dt>Font</dt>
                        <dd>{ENGINE_CAPABILITY[e.engine].fonts}</dd>
                      </div>
                      {e.notes && (
                        <div className="dl__row">
                          <dt>Ghi chú</dt>
                          <dd>{e.notes}</dd>
                        </div>
                      )}
                    </dl>
                  </li>
                );
              })}
            </ul>
          )}
        </section>
        <section className="card" aria-label="Ứng dụng máy tính" style={{ marginTop: "16px" }}>
          <div className="card__head">
            <h2 className="card__title">Ứng dụng máy tính (Desktop Client)</h2>
            <span className="tag" style={{ marginLeft: "auto" }}>
              {desktop.is_desktop_client
                ? desktop.state === "running"
                  ? "Đang chạy trên máy này"
                  : desktop.state === "provisioning"
                    ? "Đang tải nhân trình duyệt…"
                    : desktop.state === "pairing"
                      ? "Đang kết nối…"
                      : desktop.state === "error"
                        ? "Lỗi kết nối"
                        : "Đang chờ"
                : "Đang mở qua trình duyệt web"}
            </span>
          </div>
          {desktop.is_desktop_client ? (
            <dl className="dl" style={{ marginTop: "8px" }}>
              <div className="dl__row">
                <dt>Mã máy (Worker)</dt>
                <dd>{desktop.worker_id ?? "Đang khởi tạo…"}</dd>
              </div>
              <div className="dl__row">
                <dt>Engine sẵn sàng</dt>
                <dd>{desktop.engines.length > 0 ? desktop.engines.join(", ") : "Chưa phát hiện"}</dd>
              </div>
              <div className="dl__row">
                <dt>Mở cùng lúc tối đa (slot máy này)</dt>
                <dd>
                  <div style={{ display: "flex", gap: "8px", alignItems: "center", flexWrap: "wrap" }}>
                    <input
                      type="number"
                      min={1}
                      max={200}
                      className="input num"
                      style={{ width: "96px" }}
                      value={slotsDraft}
                      onChange={(e) => setSlotsDraft(e.target.value)}
                      placeholder="50"
                      aria-label="Mở cùng lúc tối đa trên máy này"
                    />
                    <Button
                      variant="secondary"
                      size="sm"
                      disabled={desktop.savingConfig || !slotsDraft.trim()}
                      onClick={async () => {
                        const parsed = Number(slotsDraft.trim());
                        if (!Number.isInteger(parsed) || parsed < 1 || parsed > 200) {
                          toast.notify({
                            tone: "danger",
                            title: "Số slot không hợp lệ",
                            description: "Nhập số nguyên từ 1 đến 200.",
                          });
                          return;
                        }
                        try {
                          await desktop.updateCapacitySlots(parsed);
                          setSlotsDraft(String(parsed));
                          void qc.invalidateQueries({ queryKey: ["runtimes"] });
                          void qc.invalidateQueries({ queryKey: ["meta"] });
                          toast.notify({
                            tone: "success",
                            title: "Đã lưu giới hạn slot máy này",
                            description: `Tối đa ${parsed} profile mở cùng lúc trên máy này.`,
                          });
                        } catch (err) {
                          toast.notify({
                            tone: "danger",
                            title: "Không lưu được giới hạn slot",
                            description: err instanceof Error ? err.message : "Giá trị không hợp lệ.",
                          });
                        }
                      }}
                    >
                      {desktop.savingConfig ? "Đang lưu…" : "Lưu slot"}
                    </Button>
                    <span className="muted small">Khuyến nghị 20–50 tùy RAM/CPU máy (1–200).</span>
                  </div>
                </dd>
              </div>
              <div className="dl__row">
                <dt>Máy chủ kết nối</dt>
                <dd>
                  <div style={{ display: "flex", gap: "8px", alignItems: "center", flexWrap: "wrap" }}>
                    <input
                      className="input"
                      style={{ minWidth: "260px", flex: 1 }}
                      value={serverDraft}
                      onChange={(e) => setServerDraft(e.target.value)}
                      placeholder="https://your-server.example"
                    />
                    <Button
                      variant="secondary"
                      size="sm"
                      disabled={desktop.savingConfig || !serverDraft.trim()}
                      onClick={async () => {
                        try {
                          await desktop.updateServerUrl(serverDraft.trim());
                          toast.notify({
                            tone: "success",
                            title: "Đã lưu địa chỉ máy chủ",
                            description: "Ứng dụng sẽ kết nối tới máy chủ mới.",
                          });
                        } catch (err) {
                          toast.notify({
                            tone: "danger",
                            title: "Không lưu được máy chủ",
                            description: err instanceof Error ? err.message : "Địa chỉ không hợp lệ.",
                          });
                        }
                      }}
                    >
                      {desktop.savingConfig ? "Đang lưu…" : "Lưu máy chủ"}
                    </Button>
                  </div>
                </dd>
              </div>
              {desktop.error && (
                <div className="dl__row">
                  <dt>Chi tiết lỗi</dt>
                  <dd style={{ color: "var(--danger)" }}>{desktop.error}</dd>
                </div>
              )}
              <div className="dl__row">
                <dt>Phiên bản ứng dụng</dt>
                <dd className="mono">{desktop.client_version ?? "Bản cài gốc"}</dd>
              </div>
              <div className="dl__row">
                <dt>Thao tác</dt>
                <dd>
                  <div style={{ display: "flex", gap: "8px", flexWrap: "wrap" }}>
                    <Button
                      variant="secondary"
                      size="sm"
                      disabled={desktop.reconnecting}
                      onClick={() => void desktop.reconnect()}
                    >
                      {desktop.reconnecting ? "Đang kết nối lại…" : "Kết nối lại máy này"}
                    </Button>
                    <Button
                      variant="secondary"
                      size="sm"
                      disabled={desktop.checkingUpdate}
                      onClick={async () => {
                        try {
                          const res = await desktop.checkUpdate();
                          if (res?.updated) {
                            toast.notify({
                              tone: "success",
                              title: `Đã tải bản cập nhật ${res.version}`,
                              description: "Đóng và mở lại ứng dụng để áp dụng phiên bản mới.",
                            });
                          } else {
                            toast.notify({
                              tone: "info",
                              title: "Đang ở phiên bản mới nhất",
                              description: res?.version ? `Phiên bản: ${res.version}` : undefined,
                            });
                          }
                        } catch (err) {
                          toast.notify({
                            tone: "danger",
                            title: "Không kiểm tra được cập nhật",
                            description: err instanceof Error ? err.message : "Lỗi kết nối máy chủ.",
                          });
                        }
                      }}
                    >
                      {desktop.checkingUpdate ? "Đang kiểm tra…" : "Kiểm tra cập nhật"}
                    </Button>
                  </div>
                </dd>
              </div>
            </dl>
          ) : (
            <div className="stack-3" style={{ marginTop: "8px" }}>
              <p className="muted">
                Cài đặt và mở ứng dụng <strong>ProfileHub</strong> trên Windows hoặc macOS để tự động ghép nối máy, tải nhân trình duyệt và mở profile trực tiếp bằng máy tính của bạn.
              </p>
              {(installers.data?.length ?? 0) > 0 && (
                <div className="row" style={{ flexWrap: "wrap", gap: "8px" }}>
                  {installers.data
                    ?.filter((i) => i.id === "windows-exe" || i.id === "macos-zip")
                    .map((i) => (
                      <a key={i.id} href={i.download_url} download={i.filename} className="btn btn--secondary btn--sm">
                        <Download className="btn__icon" aria-hidden />
                        Tải {i.label} ({formatInstallerMb(i.size)})
                      </a>
                    ))}
                </div>
              )}
            </div>
          )}
        </section>
      </div>
      {me.operator.role === "admin" && (
        <div className="page page--narrow" style={{ paddingTop: 0 }}>
          <section className="card" aria-label="Hệ thống & giám sát" style={{ marginBottom: "16px" }}>
            <div className="settings-nav-list">
              <Link to="/machines" className="settings-nav-item">
                <span className="settings-nav-item__icon" aria-hidden>
                  <Monitor size={18} />
                </span>
                <span className="settings-nav-item__body">
                  <span className="settings-nav-item__title">Máy kết nối</span>
                  <span className="settings-nav-item__desc">Quản lý máy đang kết nối</span>
                </span>
                <ChevronRight size={16} className="settings-nav-item__chevron" aria-hidden />
              </Link>
              <Link to="/monitor" className="settings-nav-item">
                <span className="settings-nav-item__icon" aria-hidden>
                  <Activity size={18} />
                </span>
                <span className="settings-nav-item__body">
                  <span className="settings-nav-item__title">Giám sát hệ thống</span>
                  <span className="settings-nav-item__desc">Theo dõi RAM, CPU</span>
                </span>
                <ChevronRight size={16} className="settings-nav-item__chevron" aria-hidden />
              </Link>
            </div>
          </section>
          <TelegramStorageCard />
        </div>
      )}
      <ChangePasswordModal open={pwOpen} onOpenChange={setPwOpen} />
      <ResetMfaModal open={mfaResetOpen} onOpenChange={setMfaResetOpen} />
      <ConfirmDialog
        open={revokeOthersOpen}
        onOpenChange={setRevokeOthersOpen}
        title="Đăng xuất tất cả phiên khác?"
        confirmLabel="Đăng xuất phiên khác"
        danger
        onConfirm={async () => {
          try {
            const res = await revokeOthers.mutateAsync();
            toast.notify({ tone: "success", title: `Đã đăng xuất ${formatNumber(res.revoked)} phiên khác` });
          } catch (e) {
            toast.notify({ tone: "danger", title: "Không đăng xuất được", description: errorMessage(e) });
            throw e;
          }
        }}
      >
        <p>Mọi thiết bị và trình duyệt khác đang đăng nhập tài khoản của bạn sẽ phải đăng nhập lại.</p>
      </ConfirmDialog>
    </>
  );
}
