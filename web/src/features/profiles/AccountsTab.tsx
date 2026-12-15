/*
 * "Tài khoản" tab: platform accounts bound to a profile (vault, §4.1).
 *
 * Secret handling rules:
 * - Lists only show flags (has_password / has_totp / has_recovery), never values.
 * - Password, TOTP seed and recovery inputs are write-only; dialogs clear them on close.
 * - "Copy mật khẩu" fetches the password, writes it to the clipboard and drops
 *   it: it is never put in React state or in the DOM.
 * - The current 2FA code lives in component state only while its panel is open.
 */
import {
  ClipboardPaste,
  Copy,
  EyeOff,
  KeyRound,
  LifeBuoy,
  Link2Off,
  Pencil,
  Plus,
  RefreshCw,
  Smartphone,
  Timer,
  UserPen,
  UsersRound,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { isApiError } from "../../api/client";
import { useAccounts, useAddAccount, usePatchAccount, useSetLoginStatus, useUnbindAccount, vaultApi } from "../../api/hooks";
import {
  LOGIN_STATES,
  type Account,
  type AccountCreateRequest,
  type AccountPatchRequest,
  type CurrentTotp,
  type LoginState,
  type ProfileDetail,
} from "../../api/types";
import { Badge } from "../../components/Badge";
import { Button, DisabledAction } from "../../components/Button";
import { Checkbox } from "../../components/Checkbox";
import { ConfirmDialog, Modal } from "../../components/Dialog";
import { Field } from "../../components/Field";
import { Select } from "../../components/Select";
import { ApiErrorAlert, EmptyState, ErrorState, InlineAlert, LoadingBlock } from "../../components/States";
import { useToast } from "../../components/Toast";
import { ClipboardBlocked, copySecretToClipboard } from "../../lib/clipboard";
import { formatDateTime, formatFull, formatRelative } from "../../lib/format";
import { INJECT_DISABLED_REASON, LOGIN_STATE_LABEL, platformLabel, PLATFORM_SUGGESTIONS } from "../../lib/labels";
import { useCurrentUser } from "../auth/CurrentUser";

const COPIED_NOTICE = "Đã copy vào clipboard của máy bạn — thu hồi quyền sau này không lấy lại được.";
/** Auto refreshes of the 2FA code per opening (each read counts toward the 30/hour vault limit). */
const TOTP_AUTO_REFRESHES = 4;

interface Access {
  canManage: boolean;
  canReveal: boolean;
  mfaOk: boolean;
  canMark: boolean;
  isAdmin: boolean;
  revealBlockedReason: string | null;
}

// --- operator label ------------------------------------------------------------

function OperatorLabel({ status }: { status: Account["login_status"] }) {
  if (!status) {
    return <span className="muted small">Chưa ai đánh dấu trạng thái đăng nhập</span>;
  }
  return (
    <span className="operator-label">
      <span className="operator-label__badge" title="Do nhân sự tự đánh dấu, hệ thống không kiểm chứng">
        <UserPen className="operator-label__icon" aria-hidden />
        <span className="operator-label__prefix">Nhân sự đánh dấu:</span> {LOGIN_STATE_LABEL[status.state]}
      </span>
      <span className="muted small">
        {status.set_by ?? "Không rõ"} · <span title={formatFull(status.set_at)}>{formatRelative(status.set_at)}</span>
      </span>
    </span>
  );
}

// --- copy password ---------------------------------------------------------------

function CopyPasswordButton({ account, access }: { account: Account; access: Access }) {
  const [pending, setPending] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const timer = useRef<number | undefined>(undefined);

  useEffect(() => () => window.clearTimeout(timer.current), []);

  if (!account.has_password) return <DisabledAction label="Copy mật khẩu" icon={Copy} reason="Tài khoản chưa lưu mật khẩu" />;
  if (access.revealBlockedReason) return <DisabledAction label="Copy mật khẩu" icon={Copy} reason={access.revealBlockedReason} />;

  const run = async () => {
    if (pending) return;
    setPending(true);
    setError(null);
    setNotice(null);
    let ok = false;
    try {
      // The value goes straight to the clipboard and is not kept anywhere.
      await copySecretToClipboard(async () => (await vaultApi.revealPassword(account.id)).password);
      ok = true;
    } catch (e) {
      setError(e);
    } finally {
      setPending(false);
    }
    if (ok) {
      setNotice(COPIED_NOTICE);
      window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => setNotice(null), 10_000);
    }
  };

  return (
    <span className="vault-action">
      <Button size="sm" icon={Copy} loading={pending} onClick={() => void run()}>
        Copy mật khẩu
      </Button>
      <span className="vault-action__msg" role="status">
        {notice && <span className="vault-notice">{notice}</span>}
      </span>
      {error !== null && (
        <span className="vault-action__msg vault-action__msg--error" role="alert">
          {isApiError(error)
            ? error.message
            : error instanceof ClipboardBlocked
              ? "Trình duyệt đang chặn ghi clipboard cho trang này nên chưa lấy mật khẩu. Cho phép quyền clipboard cho trang (biểu tượng bên trái thanh địa chỉ) rồi thử lại."
              : "Đã lấy mật khẩu nhưng trình duyệt không cho ghi clipboard; mật khẩu không được hiển thị. Lần xem này đã được ghi nhật ký."}
        </span>
      )}
    </span>
  );
}

// --- current 2FA code --------------------------------------------------------------

/**
 * One read per account at a time: a double click (or React StrictMode's
 * mount/unmount/mount in dev) must not spend two logged vault reads.
 */
const totpInflight = new Map<string, Promise<CurrentTotp>>();

function fetchTotp(accountId: string): Promise<CurrentTotp> {
  const hit = totpInflight.get(accountId);
  if (hit) return hit;
  const p = vaultApi.currentTotp(accountId);
  totpInflight.set(accountId, p);
  const clear = () => window.setTimeout(() => totpInflight.delete(accountId), 1000);
  p.then(clear, clear);
  return p;
}

function TotpPanel({ account, onClose }: { account: Account; onClose: () => void }) {
  const [code, setCode] = useState<string | null>(null);
  const [expiresAt, setExpiresAt] = useState<number>(0);
  const [now, setNow] = useState(() => Date.now());
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(false);
  const [autoLeft, setAutoLeft] = useState(TOTP_AUTO_REFRESHES);
  const [copied, setCopied] = useState(false);
  const alive = useRef(true);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const r = await fetchTotp(account.id);
      if (!alive.current) return;
      setCode(r.code);
      setExpiresAt(Date.now() + r.valid_for_s * 1000);
      setCopied(false);
    } catch (e) {
      if (!alive.current) return;
      setCode(null);
      setError(e);
    } finally {
      if (alive.current) setLoading(false);
    }
  }, [account.id]);

  useEffect(() => {
    alive.current = true;
    void load();
    const t = window.setInterval(() => setNow(Date.now()), 500);
    return () => {
      // Panel closed or drawer gone: forget the code.
      alive.current = false;
      window.clearInterval(t);
      setCode(null);
    };
  }, [load]);

  const remaining = code ? Math.max(0, Math.ceil((expiresAt - now) / 1000)) : 0;

  // Refetch at 0 while the panel is open, a few times, then wait for a click.
  useEffect(() => {
    if (!code || remaining > 0 || loading) return;
    if (autoLeft > 0) {
      setAutoLeft((n) => n - 1);
      void load();
    } else {
      setCode(null);
    }
  }, [remaining, code, loading, autoLeft, load]);

  const [copyFailed, setCopyFailed] = useState(false);
  const copyCode = async () => {
    if (!code) return;
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      setCopyFailed(false);
    } catch {
      setCopied(false);
      setCopyFailed(true);
    }
  };

  return (
    <div className="totp" role="group" aria-label={`Mã 2FA hiện tại của ${account.handle}`}>
      {code ? (
        <>
          <span className="totp__code mono" aria-live="polite">
            {code.slice(0, 3)} {code.slice(3)}
          </span>
          <span className="totp__timer" aria-hidden>
            <Timer className="totp__timer-icon" />
            {remaining}s
            <span className="totp__bar">
              <span className="totp__bar-fill" style={{ width: `${Math.min(100, (remaining / 30) * 100)}%` }} />
            </span>
          </span>
          <span className="sr-only">Mã đổi sau khoảng {remaining} giây.</span>
          <Button size="sm" variant="ghost" icon={Copy} onClick={() => void copyCode()}>
            {copied ? "Đã copy mã" : "Copy mã"}
          </Button>
          {copyFailed && (
            <span className="vault-action__msg vault-action__msg--error" role="alert">
              Trình duyệt chặn clipboard; gõ mã ở trên.
            </span>
          )}
        </>
      ) : loading ? (
        <span className="muted small" role="status">
          Đang lấy mã…
        </span>
      ) : error ? null : (
        <span className="muted small">
          Mã đã hết hạn. <span className="sr-only">Nhấn “Lấy mã mới”.</span>
        </span>
      )}
      {!code && !loading && (
        <Button
          size="sm"
          variant="secondary"
          icon={RefreshCw}
          onClick={() => {
            setAutoLeft(TOTP_AUTO_REFRESHES);
            void load();
          }}
        >
          Lấy mã mới
        </Button>
      )}
      <Button size="sm" variant="ghost" icon={EyeOff} onClick={onClose}>
        Ẩn mã
      </Button>
      {error !== null && (
        <p className="vault-action__msg vault-action__msg--error totp__error" role="alert">
          {isApiError(error) ? error.message : "Không lấy được mã."}
        </p>
      )}
      <p className="totp__note small muted">Mỗi lần lấy mã được ghi nhật ký và tính vào giới hạn xem vault (30 lần/giờ).</p>
    </div>
  );
}

function TotpButton({ account, access }: { account: Account; access: Access }) {
  const [open, setOpen] = useState(false);
  if (!account.has_totp) return <DisabledAction label="Mã 2FA hiện tại" icon={Smartphone} reason="Tài khoản chưa lưu khóa 2FA" />;
  if (access.revealBlockedReason) return <DisabledAction label="Mã 2FA hiện tại" icon={Smartphone} reason={access.revealBlockedReason} />;
  return (
    <>
      {!open && (
        <Button size="sm" icon={Smartphone} onClick={() => setOpen(true)} aria-expanded={false}>
          Mã 2FA hiện tại
        </Button>
      )}
      {open && <TotpPanel account={account} onClose={() => setOpen(false)} />}
    </>
  );
}

// --- add / update dialogs -------------------------------------------------------------

type AddErrors = Partial<Record<"platform" | "handle" | "totp_seed", string>>;

const ADD_CODE_FIELD: Record<string, keyof AddErrors> = {
  bad_platform: "platform",
  platform_taken: "platform",
  account_rotation: "platform",
  bad_handle: "handle",
  account_in_use: "handle",
  bad_totp_seed: "totp_seed",
};

const PLATFORM_RE = /^[a-z0-9][a-z0-9_.-]{0,39}$/;

function SecretInput(props: {
  id: string;
  value: string;
  onChange: (v: string) => void;
  "aria-describedby"?: string;
  "aria-invalid"?: true;
  maxLength: number;
}) {
  const { onChange, ...rest } = props;
  return (
    <input
      {...rest}
      className="input"
      type="password"
      autoComplete="new-password"
      spellCheck={false}
      data-1p-ignore
      data-lpignore="true"
      onChange={(e) => onChange(e.target.value)}
    />
  );
}

function AddAccountDialog({ profile, open, onOpenChange }: { profile: ProfileDetail; open: boolean; onOpenChange: (o: boolean) => void }) {
  const add = useAddAccount(profile.id);
  const toast = useToast();
  const [platform, setPlatform] = useState("");
  const [handle, setHandle] = useState("");
  const [label, setLabel] = useState("");
  const [loginId, setLoginId] = useState("");
  const [password, setPassword] = useState("");
  const [seed, setSeed] = useState("");
  const [recovery, setRecovery] = useState("");
  const [errors, setErrors] = useState<AddErrors>({});
  const bodyRef = useRef<HTMLDivElement>(null);

  const clear = () => {
    setPlatform("");
    setHandle("");
    setLabel("");
    setLoginId("");
    setPassword("");
    setSeed("");
    setRecovery("");
    setErrors({});
    add.reset();
  };

  const change = (o: boolean) => {
    onOpenChange(o);
    if (!o) window.setTimeout(clear, 200);
  };

  const focusError = () => window.setTimeout(() => bodyRef.current?.querySelector<HTMLElement>("[aria-invalid=true]")?.focus(), 20);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (add.isPending) return;
    const p = platform.trim().toLowerCase();
    const errs: AddErrors = {};
    if (!PLATFORM_RE.test(p)) errs.platform = "Chữ thường, số, '-', '_' hoặc '.', ví dụ facebook.";
    if (!handle.trim()) errs.handle = "Nhập tên tài khoản (handle).";
    setErrors(errs);
    if (Object.keys(errs).length) return focusError();
    const body: AccountCreateRequest = { platform: p, handle: handle.trim() };
    if (label.trim()) body.display_label = label.trim();
    if (loginId.trim()) body.login_id = loginId.trim();
    if (password) body.password = password;
    if (seed.trim()) body.totp_seed = seed.trim();
    if (recovery) body.recovery = recovery;
    add.mutate(body, {
      onSuccess: (acc) => {
        toast.notify({ tone: "success", title: "Đã thêm tài khoản", description: `${platformLabel(acc.platform)} · ${acc.handle}` });
        change(false);
      },
      onError: (err) => {
        if (isApiError(err) && ADD_CODE_FIELD[err.code]) {
          setErrors({ [ADD_CODE_FIELD[err.code] as keyof AddErrors]: err.message });
          focusError();
        }
      },
    });
  };

  const fieldErr = isApiError(add.error) && ADD_CODE_FIELD[add.error.code];

  return (
    <Modal
      open={open}
      onOpenChange={change}
      title="Thêm tài khoản"
      description={`Gắn tài khoản nền tảng với profile ${profile.name}. Mỗi profile một tài khoản cho mỗi nền tảng.`}
      onSubmit={submit}
      modalLock
      footer={
        <>
          <Button variant="secondary" onClick={() => change(false)}>
            Hủy
          </Button>
          <Button type="submit" variant="primary" icon={Plus} loading={add.isPending}>
            Thêm tài khoản
          </Button>
        </>
      }
    >
      <div className="stack-4" ref={bodyRef}>
        <div className="grid-2">
          <Field label="Nền tảng" required error={errors.platform} hint="Viết thường, ví dụ facebook, tiktok.">
            {(f) => (
              <>
                <input
                  {...f}
                  className="input mono"
                  list="platform-suggestions"
                  value={platform}
                  maxLength={40}
                  onChange={(e) => {
                    setPlatform(e.target.value.toLowerCase());
                    if (errors.platform) setErrors((x) => ({ ...x, platform: undefined }));
                  }}
                  autoComplete="off"
                  spellCheck={false}
                />
                <datalist id="platform-suggestions">
                  {PLATFORM_SUGGESTIONS.map((p) => (
                    <option key={p} value={p} />
                  ))}
                </datalist>
              </>
            )}
          </Field>
          <Field label="Handle" required error={errors.handle} hint="Tên/ID công khai của tài khoản.">
            {(f) => (
              <input
                {...f}
                className="input"
                value={handle}
                maxLength={200}
                onChange={(e) => {
                  setHandle(e.target.value);
                  if (errors.handle) setErrors((x) => ({ ...x, handle: undefined }));
                }}
                autoComplete="off"
                spellCheck={false}
              />
            )}
          </Field>
        </div>
        <div className="grid-2">
          <Field label="Nhãn hiển thị" optional>
            {(f) => (
              <input {...f} className="input" value={label} maxLength={120} onChange={(e) => setLabel(e.target.value)} autoComplete="off" />
            )}
          </Field>
          <Field label="Login ID" optional hint="Email/số điện thoại dùng để đăng nhập.">
            {(f) => (
              <input
                {...f}
                className="input"
                value={loginId}
                maxLength={200}
                onChange={(e) => setLoginId(e.target.value)}
                autoComplete="off"
                spellCheck={false}
              />
            )}
          </Field>
        </div>
        <InlineAlert tone="info" live={false}>
          Ba trường dưới đây <strong>chỉ ghi</strong>: được mã hóa khi lưu và không hiện lại trong giao diện.
        </InlineAlert>
        <Field label="Mật khẩu" optional>
          {(f) => <SecretInput {...f} value={password} onChange={setPassword} maxLength={500} />}
        </Field>
        <Field label="Khóa 2FA (TOTP seed)" optional error={errors.totp_seed} hint="Chuỗi base32 từ trang bật 2FA của nền tảng.">
          {(f) => (
            <SecretInput
              {...f}
              value={seed}
              onChange={(v) => {
                setSeed(v);
                if (errors.totp_seed) setErrors((x) => ({ ...x, totp_seed: undefined }));
              }}
              maxLength={200}
            />
          )}
        </Field>
        <Field label="Mã khôi phục" optional hint="Các mã dự phòng, ngăn cách bằng dấu cách.">
          {(f) => <SecretInput {...f} value={recovery} onChange={setRecovery} maxLength={2000} />}
        </Field>
        {add.isError && !fieldErr && <ApiErrorAlert error={add.error} title="Chưa thêm được tài khoản" />}
      </div>
    </Modal>
  );
}

function SecretUpdate({
  label,
  clearLabel,
  has,
  value,
  onChange,
  clearing,
  onClearing,
  error,
  maxLength,
  hint,
}: {
  label: string;
  clearLabel: string;
  has: boolean;
  value: string;
  onChange: (v: string) => void;
  clearing: boolean;
  onClearing: (v: boolean) => void;
  error?: string;
  maxLength: number;
  hint?: string;
}) {
  return (
    <div className="secret-update">
      <Field
        label={`${label} mới`}
        optional
        error={error}
        hint={`${has ? "Đang có giá trị đã lưu (không hiển thị)." : "Chưa lưu."} Để trống = giữ nguyên.${hint ? ` ${hint}` : ""}`}
      >
        {(f) => (
          <input
            {...f}
            className="input"
            type="password"
            autoComplete="new-password"
            spellCheck={false}
            data-1p-ignore
            data-lpignore="true"
            maxLength={maxLength}
            value={value}
            disabled={clearing}
            onChange={(e) => onChange(e.target.value)}
          />
        )}
      </Field>
      {has && <Checkbox checked={clearing} onCheckedChange={onClearing} label={clearLabel} />}
    </div>
  );
}

function CredentialsDialog({ profileId, account, onClose }: { profileId: string; account: Account; onClose: () => void }) {
  const patch = usePatchAccount(profileId);
  const toast = useToast();
  const [open, setOpen] = useState(true);
  const [loginId, setLoginId] = useState(account.login_id);
  const [password, setPassword] = useState("");
  const [clearPassword, setClearPassword] = useState(false);
  const [seed, setSeed] = useState("");
  const [clearSeed, setClearSeed] = useState(false);
  const [recovery, setRecovery] = useState("");
  const [clearRecovery, setClearRecovery] = useState(false);
  const [seedError, setSeedError] = useState<string | undefined>(undefined);
  const [nothing, setNothing] = useState(false);

  const close = () => {
    setOpen(false);
    patch.reset();
    window.setTimeout(onClose, 200);
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (patch.isPending) return;
    const body: AccountPatchRequest = {};
    if (loginId.trim() !== account.login_id) body.login_id = loginId.trim();
    if (clearPassword) body.password = "";
    else if (password) body.password = password;
    if (clearSeed) body.totp_seed = "";
    else if (seed.trim()) body.totp_seed = seed.trim();
    if (clearRecovery) body.recovery = "";
    else if (recovery) body.recovery = recovery;
    if (Object.keys(body).length === 0) {
      setNothing(true);
      return;
    }
    setNothing(false);
    patch.mutate(
      { id: account.id, body },
      {
        onSuccess: () => {
          toast.notify({
            tone: "success",
            title: "Đã cập nhật thông tin đăng nhập",
            description: `${platformLabel(account.platform)} · ${account.handle}`,
          });
          close();
        },
        onError: (err) => {
          if (isApiError(err) && err.code === "bad_totp_seed") setSeedError(err.message);
        },
      },
    );
  };

  return (
    <Modal
      open={open}
      onOpenChange={(o) => {
        if (!o) close();
      }}
      title="Cập nhật thông tin đăng nhập"
      description={`${platformLabel(account.platform)} · ${account.handle}`}
      onSubmit={submit}
      modalLock
      footer={
        <>
          <Button variant="secondary" onClick={close}>
            Hủy
          </Button>
          <Button type="submit" variant="primary" loading={patch.isPending}>
            Lưu thay đổi
          </Button>
        </>
      }
    >
      <div className="stack-4">
        <Field label="Login ID" optional hint="Để trống rồi lưu sẽ xóa login ID.">
          {(f) => (
            <input
              {...f}
              className="input"
              value={loginId}
              maxLength={200}
              onChange={(e) => setLoginId(e.target.value)}
              autoComplete="off"
              spellCheck={false}
            />
          )}
        </Field>
        <SecretUpdate
          label="Mật khẩu"
          clearLabel="Xóa mật khẩu đã lưu"
          has={account.has_password}
          value={password}
          onChange={setPassword}
          clearing={clearPassword}
          onClearing={setClearPassword}
          maxLength={500}
        />
        <SecretUpdate
          label="Khóa 2FA"
          clearLabel="Xóa khóa 2FA đã lưu"
          has={account.has_totp}
          value={seed}
          onChange={(v) => {
            setSeed(v);
            setSeedError(undefined);
          }}
          clearing={clearSeed}
          onClearing={setClearSeed}
          error={seedError}
          maxLength={200}
          hint="Chuỗi base32."
        />
        <SecretUpdate
          label="Mã khôi phục"
          clearLabel="Xóa mã khôi phục đã lưu"
          has={account.has_recovery}
          value={recovery}
          onChange={setRecovery}
          clearing={clearRecovery}
          onClearing={setClearRecovery}
          maxLength={2000}
        />
        {nothing && (
          <InlineAlert tone="warning" title="Chưa có thay đổi">
            Nhập giá trị mới hoặc chọn xóa giá trị đã lưu.
          </InlineAlert>
        )}
        {patch.isError && !seedError && <ApiErrorAlert error={patch.error} title="Chưa cập nhật được" />}
      </div>
    </Modal>
  );
}

// --- account card -------------------------------------------------------------------

function StoredFlag({ on, icon, label }: { on: boolean; icon: typeof KeyRound; label: string }) {
  return (
    <Badge tone={on ? "neutral" : "neutral"} icon={icon} className={on ? "" : "badge--off"}>
      {label}: {on ? "đã lưu" : "chưa"}
    </Badge>
  );
}

function AccountCard({ profile, account, access }: { profile: ProfileDetail; account: Account; access: Access }) {
  const setStatus = useSetLoginStatus(profile.id);
  const unbind = useUnbindAccount(profile.id);
  const toast = useToast();
  const [editing, setEditing] = useState(false);
  const [confirmUnbind, setConfirmUnbind] = useState(false);

  return (
    <li className="account">
      <div className="account__head">
        <div className="account__title">
          <span className="account__platform">{platformLabel(account.platform)}</span>
          <span className="account__handle">{account.handle}</span>
          {account.display_label && <span className="muted small">{account.display_label}</span>}
        </div>
        <span className="account__actions-top">
          {access.canManage && (
            <Button size="sm" variant="ghost" icon={Pencil} onClick={() => setEditing(true)}>
              Cập nhật
            </Button>
          )}
          {access.isAdmin && (
            <Button size="sm" variant="danger-ghost" icon={Link2Off} onClick={() => setConfirmUnbind(true)}>
              Gỡ
            </Button>
          )}
        </span>
      </div>

      <dl className="dl dl--compact">
        <div className="dl__row">
          <dt>Login ID</dt>
          <dd>{account.login_id ? <span className="mono">{account.login_id}</span> : <span className="muted">Chưa lưu</span>}</dd>
        </div>
        <div className="dl__row">
          <dt>Đã lưu</dt>
          <dd className="flag-list">
            <StoredFlag on={account.has_password} icon={KeyRound} label="Mật khẩu" />
            <StoredFlag on={account.has_totp} icon={Smartphone} label="Khóa 2FA" />
            <StoredFlag on={account.has_recovery} icon={LifeBuoy} label="Mã khôi phục" />
          </dd>
        </div>
        <div className="dl__row">
          <dt>Cập nhật</dt>
          <dd>
            {account.credentials_updated_at ? (
              <span title={formatFull(account.credentials_updated_at)}>{formatDateTime(account.credentials_updated_at)}</span>
            ) : (
              <span className="muted">—</span>
            )}
          </dd>
        </div>
        <div className="dl__row">
          <dt>Đăng nhập</dt>
          <dd className="stack-2">
            <OperatorLabel status={account.login_status} />
            {access.canMark && (
              <Select<LoginState>
                size="sm"
                ariaLabel={`Đánh dấu trạng thái đăng nhập cho ${account.handle}`}
                value={account.login_status?.state}
                placeholder={setStatus.isPending ? "Đang lưu…" : "Đánh dấu trạng thái…"}
                disabled={setStatus.isPending}
                onValueChange={(state) =>
                  setStatus.mutate(
                    { id: account.id, state },
                    {
                      onSuccess: () =>
                        toast.notify({
                          tone: "success",
                          title: "Đã đánh dấu",
                          description: `${account.handle}: ${LOGIN_STATE_LABEL[state]}`,
                        }),
                      onError: (e) =>
                        toast.notify({ tone: "danger", title: "Không đánh dấu được", description: isApiError(e) ? e.message : undefined }),
                    },
                  )
                }
                options={LOGIN_STATES.map((s) => ({ value: s, label: LOGIN_STATE_LABEL[s] }))}
                className="select-trigger--inline"
              />
            )}
          </dd>
        </div>
      </dl>

      <div className="account__vault">
        <CopyPasswordButton account={account} access={access} />
        <TotpButton account={account} access={access} />
        <DisabledAction label="Dán vào remote" icon={ClipboardPaste} reason={INJECT_DISABLED_REASON} />
      </div>

      {editing && <CredentialsDialog profileId={profile.id} account={account} onClose={() => setEditing(false)} />}
      <ConfirmDialog
        open={confirmUnbind}
        onOpenChange={setConfirmUnbind}
        title={`Gỡ ${platformLabel(account.platform)} · ${account.handle}?`}
        confirmLabel="Gỡ tài khoản"
        onConfirm={async () => {
          await unbind.mutateAsync(account.id);
          toast.notify({ tone: "success", title: "Đã gỡ tài khoản", description: account.handle });
        }}
      >
        <p>Tài khoản rời khỏi profile này và thông tin đăng nhập đã lưu không dùng được nữa.</p>
        <p className="muted small">
          Theo quy tắc một thiết bị — một tài khoản, profile này sẽ không gắn được tài khoản {platformLabel(account.platform)} khác sau khi
          gỡ.
        </p>
      </ConfirmDialog>
    </li>
  );
}

// --- tab --------------------------------------------------------------------------------

export function AccountsTab({ profile }: { profile: ProfileDetail }) {
  const me = useCurrentUser();
  const isAdmin = me.operator.role === "admin" || Boolean(profile.self_owned);
  const accounts = useAccounts(profile.id);
  const [adding, setAdding] = useState(false);
  const perms = profile.permissions;

  const canReveal = perms.can_view_credentials;
  const mfaOk = me.mfa.enabled;
  const access: Access = {
    canManage: (isAdmin || (perms.can_edit_config && perms.can_view_credentials)) && !profile.deleted_at,
    canReveal,
    mfaOk,
    canMark: perms.can_run || perms.can_edit_config,
    isAdmin,
    revealBlockedReason: !canReveal
      ? "Bạn chưa có quyền xem thông tin đăng nhập của profile này"
      : !mfaOk
        ? "Cần bật xác thực hai lớp (Cài đặt) trước khi xem dữ liệu vault"
        : null,
  };

  return (
    <div className="stack-4">
      <div className="section__head">
        <div>
          <h3 className="section__title">Tài khoản gắn với profile</h3>
          <p className="section__desc">
            Mỗi nền tảng một tài khoản. Mật khẩu, khóa 2FA và mã khôi phục không bao giờ hiện trong danh sách.
          </p>
        </div>
        {access.canManage && (
          <Button size="sm" variant="primary" icon={Plus} onClick={() => setAdding(true)}>
            Thêm tài khoản
          </Button>
        )}
      </div>

      {!canReveal ? (
        <InlineAlert tone="info" live={false} title="Không xem được thông tin đăng nhập">
          Bạn chưa được cấp quyền “Xem thông tin đăng nhập” cho profile này nên không copy được mật khẩu hay xem mã 2FA. Liên hệ quản trị
          nếu cần.
        </InlineAlert>
      ) : !mfaOk ? (
        <InlineAlert tone="warning" live={false} title="Cần bật xác thực hai lớp">
          Copy mật khẩu và xem mã 2FA chỉ dùng được khi tài khoản của bạn đã bật xác thực hai lớp. Bật ở trang Cài đặt.
        </InlineAlert>
      ) : (
        <p className="muted small">
          Mỗi lần copy mật khẩu hoặc xem mã 2FA đều được ghi nhật ký. Mật khẩu đã copy nằm trong clipboard máy bạn; thu hồi quyền sau này
          không lấy lại được.
        </p>
      )}

      {accounts.isPending ? (
        <LoadingBlock lines={4} label="Đang tải tài khoản…" />
      ) : accounts.isError ? (
        <ErrorState error={accounts.error} onRetry={() => void accounts.refetch()} title="Không tải được tài khoản" compact />
      ) : accounts.data.length === 0 ? (
        <EmptyState
          icon={UsersRound}
          title="Chưa gắn tài khoản nào"
          compact
          action={
            access.canManage ? (
              <Button icon={Plus} onClick={() => setAdding(true)}>
                Thêm tài khoản
              </Button>
            ) : undefined
          }
        >
          {access.canManage
            ? "Gắn tài khoản nền tảng (Facebook, TikTok…) để nhân sự đăng nhập đúng tài khoản trên profile này."
            : "Quản trị viên chưa gắn tài khoản cho profile này."}
        </EmptyState>
      ) : (
        <ul className="account-list">
          {accounts.data.map((a) => (
            <AccountCard key={a.id} profile={profile} account={a} access={access} />
          ))}
        </ul>
      )}

      {access.canManage && <AddAccountDialog profile={profile} open={adding} onOpenChange={setAdding} />}
    </div>
  );
}
