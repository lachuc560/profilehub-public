/*
 * Profile quick panel: a non-modal right sheet (URL /profiles/:id) so the
 * list stays usable behind it; clicking another row switches the panel.
 * Tổng quan has click-to-edit fields (Save/Cancel per field) that follow the
 * profile's permissions; Tài khoản keeps the vault logic unchanged.
 * The header carries Mở / Đóng / Hủy chờ from the polled runtime status;
 * admins get the recovery actions for "cần khôi phục".
 */
import * as RTabs from "@radix-ui/react-tabs";
import {
  Check,
  Copy,
  Fingerprint,
  Gauge,
  Info,
  Lock,
  MapPin,
  MoreHorizontal,
  Pencil,
  Radar,
  ScrollText,
  ShieldAlert,
  X,
} from "lucide-react";
import { useEffect, useId, useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { errorMessage, isApiError } from "../../api/client";
import {
  useAlignProfileGeo,
  useCheckProxy,
  useDeviceCatalog,
  useOperators,
  usePatchProfile,
  useProfile,
  useProfileAudit,
  useProfileRuntime,
  useProfileSnapshots,
  useProfilesOverview,
  useProxies,
  useSetProfileProxy,
  useUpdateProfileLocation,
} from "../../api/hooks";
import { isAdminOperator, type ProfileDetail, type ProfilePatchRequest, type RuntimeStatus } from "../../api/types";
import { Avatar } from "../../components/Avatar";
import { Badge, FixtureBadge, ResultBadge, StateBadge, Tag } from "../../components/Badge";
import { Button, IconButton } from "../../components/Button";
import { Flag } from "../../components/Flag";
import { DropdownMenu, type MenuEntry } from "../../components/Menu";
import { Select } from "../../components/Select";
import { Sheet, SheetClose, SheetTitle } from "../../components/Sheet";
import { EmptyState, ErrorState, InlineAlert, LoadingBlock } from "../../components/States";
import { TokenInput } from "../../components/TokenInput";
import { useToast } from "../../components/Toast";
import { Tip } from "../../components/Tooltip";
import { cx } from "../../lib/cx";
import { formatDateTime, formatFull, formatRelative } from "../../lib/format";
import { countryGeo, countryName } from "../../lib/geo";
import { ENGINE_SHORT, EXIT_POLICY_LABEL, LEASE_LABEL, SNAPSHOT_KIND_LABEL, TARGET_OS_LABEL, auditActionLabel, pendingLabel, reasonLabel, stateInfo } from "../../lib/labels";
import { PROTOCOL_LABEL } from "../../lib/proxyText";
import { splitUrls, summarizeDetails } from "../../lib/text";
import { LOCALE_PATTERN, LOCALE_SUGGESTIONS, utcOffset } from "../../lib/timezones";
import { useCurrentUser } from "../auth/CurrentUser";
import { TimezonePicker } from "./CreateProfileSheet";
import { CookiesSection, ExportBundleSection } from "./DesktopActions";
import { RecoveryBlock } from "../runtime/RecoveryBlock";
import { RunControl, RunNoteText } from "../runtime/RunControl";
import { runNote, useRunState } from "../runtime/runState";
import { AccountsTab } from "./AccountsTab";
import { deviceSummary } from "./DevicePanel";
import { ENGINE_CAPABILITY } from "./engineNotes";

const None = ({ children = "—" }: { children?: ReactNode }) => <span className="muted">{children}</span>;

function Row({ label, children }: { label: ReactNode; children: ReactNode }) {
  return (
    <div className="dl__row">
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

// --- inline editing ----------------------------------------------------------------

function EditRow<T>({
  p,
  label,
  view,
  initial,
  canEdit,
  lockReason,
  autoEdit,
  toPatch,
  validate,
  editor,
  multiline,
}: {
  p: ProfileDetail;
  label: string;
  view: ReactNode;
  initial: T;
  canEdit: boolean;
  lockReason?: string;
  autoEdit?: boolean;
  toPatch: (v: T) => ProfilePatchRequest;
  validate?: (v: T) => string | null;
  editor: (props: { value: T; setValue: (v: T) => void; id: string; invalid: boolean; onKeyDown: (e: KeyboardEvent) => void }) => ReactNode;
  multiline?: boolean;
}) {
  const patch = usePatchProfile(p.id);
  const toast = useToast();
  const [editing, setEditing] = useState(Boolean(autoEdit && canEdit));
  const [value, setValue] = useState<T>(initial);
  const [error, setError] = useState<string | null>(null);
  const editBtn = useRef<HTMLButtonElement>(null);
  const wrap = useRef<HTMLDivElement>(null);
  const id = `qp-edit-${useId()}`;

  useLayoutEffect(() => {
    if (!editing) return;
    const el = wrap.current?.querySelector<HTMLElement>("input, textarea, button.select-trigger");
    el?.focus();
    if (el instanceof HTMLInputElement) el.select();
  }, [editing]);

  const begin = () => {
    setValue(initial);
    setError(null);
    patch.reset();
    setEditing(true);
  };
  const cancel = () => {
    setEditing(false);
    setError(null);
    window.setTimeout(() => editBtn.current?.focus(), 20);
  };
  const save = () => {
    if (patch.isPending) return;
    const msg = validate?.(value) ?? null;
    if (msg) {
      setError(msg);
      return;
    }
    patch.mutate(toPatch(value), {
      onSuccess: () => {
        toast.notify({ tone: "success", title: `Đã lưu ${label.toLowerCase()}`, description: p.name });
        setEditing(false);
        window.setTimeout(() => editBtn.current?.focus(), 20);
      },
      onError: (e) => setError(isApiError(e) ? e.message : "Không lưu được."),
    });
  };
  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      cancel();
    } else if (e.key === "Enter" && (!multiline || e.metaKey || e.ctrlKey)) {
      e.preventDefault();
      save();
    }
  };

  return (
    <div className={cx("edit-row", editing && "is-editing")} ref={wrap} data-editing={editing || undefined}>
      <div className="edit-row__label" id={`${id}-label`}>
        {label}
      </div>
      {editing ? (
        <div className="edit-row__editor">
          {editor({ value, setValue, id, invalid: Boolean(error), onKeyDown })}
          {error && (
            <p className="field__error" role="alert">
              {error}
            </p>
          )}
          <div className="edit-row__actions">
            <Button size="sm" variant="ghost" onClick={cancel}>
              Hủy
            </Button>
            <Button size="sm" variant="primary" icon={Check} loading={patch.isPending} onClick={save}>
              Lưu
            </Button>
            {multiline && <span className="muted small">Ctrl/⌘ + Enter để lưu</span>}
          </div>
        </div>
      ) : (
        <div className="edit-row__view">
          <div className="edit-row__value">{view}</div>
          {canEdit ? (
            <button ref={editBtn} type="button" className="edit-row__btn" aria-label={`Sửa ${label.toLowerCase()}`} onClick={begin}>
              <Pencil aria-hidden />
            </button>
          ) : (
            lockReason && (
              <Tip content={lockReason}>
                <span className="edit-row__lock" tabIndex={0} aria-label={lockReason}>
                  <Lock aria-hidden />
                </span>
              </Tip>
            )
          )}
        </div>
      )}
    </div>
  );
}

const NONE = "__none";

function OverviewTab({ p, autoEditName }: { p: ProfileDetail; autoEditName: boolean }) {
  const me = useCurrentUser();
  const isAdmin = me.operator.role === "admin";
  const overview = useProfilesOverview();
  const operators = useOperators(isAdmin);
  const toast = useToast();
  const canEdit = p.permissions.can_edit_config && !p.deleted_at;
  const lock = p.deleted_at
    ? "Profile đang ở thùng rác"
    : !p.permissions.can_edit_config
      ? "Bạn không có quyền sửa profile này"
      : undefined;
  const canMoveFolder = isAdmin || Boolean(p.self_owned);
  const folderLock = !canMoveFolder ? "Chỉ quản trị viên hoặc chủ profile đổi thư mục" : lock;
  const groups = overview.data?.groups ?? [];
  const ops = (operators.data ?? []).filter((o) => !(isAdminOperator(o) && o.disabled));
  const id = p.identity;
  const catalog = useDeviceCatalog(Boolean(p.identity_request.device));

  return (
    <div className="stack-5">
      {p.fixture && (
        <InlineAlert tone="warning" live={false} title="Profile mẫu (fixture)">
          Trạng thái và bản lưu do script DEV sinh ra, không đến từ runtime thật.
        </InlineAlert>
      )}
      {p.deleted_at && (
        <InlineAlert tone="warning" live={false} title="Profile đang ở thùng rác">
          Đã xóa lúc {formatDateTime(p.deleted_at)}. Khôi phục để dùng lại (menu ⋯).
        </InlineAlert>
      )}
      <section className="qp-section">
        <h3 className="qp-section__title">Thông tin</h3>
        <div className="edit-list">
          <EditRow<string>
            key={`name-${p.id}`}
            p={p}
            label="Tên"
            view={<span className="strong">{p.name}</span>}
            initial={p.name}
            canEdit={canEdit}
            lockReason={lock}
            autoEdit={autoEditName}
            validate={(v) => (!v.trim() || v.trim().length > 120 ? "Tên profile cần 1–120 ký tự." : null)}
            toPatch={(v) => ({ name: v.trim() })}
            editor={({ value, setValue, id: fid, invalid, onKeyDown }) => (
              <input
                id={fid}
                className="input input--sm"
                value={value}
                maxLength={120}
                aria-labelledby={`${fid}-label`}
                aria-invalid={invalid || undefined}
                onChange={(e) => setValue(e.target.value)}
                onKeyDown={onKeyDown}
              />
            )}
          />
          <EditRow<string>
            key={`group-${p.id}`}
            p={p}
            label="Thư mục"
            view={p.group ? p.group.name : <None>Chưa xếp thư mục</None>}
            initial={p.group?.id ?? NONE}
            canEdit={canEdit && canMoveFolder}
            lockReason={folderLock}
            toPatch={(v) => ({ group_id: v === NONE ? null : v })}
            editor={({ value, setValue, id: fid }) => (
              <Select
                id={fid}
                size="sm"
                ariaLabel="Thư mục"
                value={value}
                onValueChange={setValue}
                options={[{ value: NONE, label: "Không thư mục" }, ...groups.map((g) => ({ value: g.id, label: g.name, hint: String(g.count) }))]}
              />
            )}
          />
          <EditRow<string[]>
            key={`tags-${p.id}`}
            p={p}
            label="Tags"
            view={
              p.tags.length ? (
                <span className="tag-list">
                  {p.tags.map((t) => (
                    <Tag key={t}>{t}</Tag>
                  ))}
                </span>
              ) : (
                <None>Không có</None>
              )
            }
            initial={p.tags}
            canEdit={canEdit}
            lockReason={lock}
            toPatch={(v) => ({ tags: v })}
            editor={({ value, setValue, id: fid }) => (
              <TokenInput
                id={fid}
                value={value}
                onChange={setValue}
                ariaLabel="Tags"
                suggestions={(overview.data?.tags ?? []).map((t) => ({ value: t.tag, count: t.count }))}
              />
            )}
          />
          <EditRow<string>
            key={`assignee-${p.id}`}
            p={p}
            label="Phụ trách"
            view={
              p.assignee ? (
                <span className="person">
                  <Avatar name={p.assignee.name} size="xs" />
                  {p.assignee.name}
                </span>
              ) : (
                <None>Chưa giao</None>
              )
            }
            initial={p.assignee?.id ?? NONE}
            canEdit={canEdit && isAdmin}
            lockReason={!isAdmin ? "Chỉ quản trị viên đổi người phụ trách" : lock}
            toPatch={(v) => ({ assignee_id: v === NONE ? null : v })}
            editor={({ value, setValue, id: fid }) => (
              <Select
                id={fid}
                size="sm"
                ariaLabel="Người phụ trách"
                value={value}
                onValueChange={setValue}
                options={[{ value: NONE, label: "Chưa giao" }, ...ops.map((o) => ({ value: o.id, label: o.name }))]}
              />
            )}
          />
          <EditRow<string>
            key={`start-${p.id}`}
            p={p}
            label="Trang mở sẵn"
            multiline
            view={
              p.start_urls.length ? (
                <span className="stack-0">
                  {p.start_urls.map((u) => (
                    <span key={u} className="mono small break">
                      {u}
                    </span>
                  ))}
                </span>
              ) : (
                <None>Không có</None>
              )
            }
            initial={p.start_urls.join("\n")}
            canEdit={canEdit}
            lockReason={lock}
            toPatch={(v) => ({ start_urls: splitUrls(v) })}
            validate={(v) => (splitUrls(v).length > 10 ? "Tối đa 10 trang." : null)}
            editor={({ value, setValue, id: fid, onKeyDown }) => (
              <textarea
                id={fid}
                className="textarea mono"
                rows={3}
                value={value}
                aria-labelledby={`${fid}-label`}
                placeholder={"facebook.com\nbusiness.facebook.com"}
                onChange={(e) => setValue(e.target.value)}
                onKeyDown={onKeyDown}
              />
            )}
          />
          <EditRow<string>
            key={`note-${p.id}`}
            p={p}
            label="Ghi chú"
            multiline
            view={p.note ? <span className="prewrap">{p.note}</span> : <None>Không có</None>}
            initial={p.note}
            canEdit={canEdit}
            lockReason={lock}
            toPatch={(v) => ({ note: v })}
            editor={({ value, setValue, id: fid, onKeyDown }) => (
              <textarea
                id={fid}
                className="textarea"
                rows={4}
                maxLength={4000}
                value={value}
                aria-labelledby={`${fid}-label`}
                placeholder="Không ghi mật khẩu, cookie hay mã 2FA vào đây."
                onChange={(e) => setValue(e.target.value)}
                onKeyDown={onKeyDown}
              />
            )}
          />
        </div>
        {!p.permissions.can_edit_config && <p className="muted small">Bạn chỉ có quyền xem profile này. Liên hệ quản trị nếu cần sửa.</p>}
      </section>

      <section className="qp-section">
        <h3 className="qp-section__title">
          <Fingerprint className="qp-section__icon" aria-hidden />
          Engine &amp; fingerprint
        </h3>
        <dl className="dl dl--compact">
          <Row label="Engine">
            <span className="inline-gap">{p.engine_label}</span>
            <span className="mono small muted block">{p.engine_build_id}</span>
          </Row>
          <Row label="Chế độ chạy">
            Trực tiếp trên máy mở profile
            <span className="muted small block">Mỗi profile chỉ mở trên một máy tại một thời điểm; cookie và dữ liệu tự đồng bộ lên đám mây mỗi lần đóng.</span>
          </Row>
          <Row label="Hệ điều hành giả lập">{TARGET_OS_LABEL[p.target_os]}</Row>
          <Row label="Thiết bị">
            {p.identity_request.device ? deviceSummary(catalog.data, p.target_os, p.identity_request.device, p.runtime_mode === "desktop") : <None>Tạo trước khi có mẫu cấu hình máy</None>}
          </Row>
          {p.engine === "fingerprint_chromium" && <Row label="Brand">{p.identity_request.brand ?? <None>Mặc định</None>}</Row>}
          {id ? (
            <>
              <Row label="Identity">
                v{id.version} · <span title={formatFull(id.created_at)}>{formatDateTime(id.created_at)}</span>
              </Row>
              <Row label="User agent">{id.headline.user_agent ? <span className="mono small break">{id.headline.user_agent}</span> : <None />}</Row>
              <Row label="Platform · màn hình">
                {id.headline.platform ?? "—"} · {p.runtime_mode === "desktop" ? (id.headline.screen ? `${id.headline.screen} (theo máy)` : "màn hình theo máy") : (id.headline.screen ?? "—")} ·{" "}
                {id.headline.cores ?? "—"} nhân
              </Row>
              {id.headline.webgl !== undefined && <Row label="WebGL">{id.headline.webgl ?? <None />}</Row>}
            </>
          ) : (
            <Row label="Identity">
              <None>Chưa sinh — hệ thống sinh khi khởi tạo và ghim lại, không đổi</None>
            </Row>
          )}
        </dl>
        <p className="muted small">
          {p.runtime_mode === "desktop"
            ? "Chạy trên máy thật: màn hình, font và giọng đọc là của máy; canvas, WebGL, âm thanh, CPU, RAM và UA riêng từng profile, giữ nguyên mỗi lần mở."
            : ENGINE_CAPABILITY[p.engine].fonts}
        </p>
      </section>

      <section className="qp-section">
        <h3 className="qp-section__title">Hệ thống</h3>
        <dl className="dl dl--compact">
          <Row label="Tạo lúc">
            <span title={formatFull(p.created_at)}>{formatDateTime(p.created_at)}</span>
          </Row>
          <Row label="Cập nhật">
            <span title={formatFull(p.updated_at)}>
              {formatDateTime(p.updated_at)} <span className="muted">({formatRelative(p.updated_at)})</span>
            </span>
          </Row>
          <Row label="ID">
            <span className="inline-gap">
              <span className="mono small">{p.id}</span>
              <IconButton
                size="sm"
                label="Copy ID"
                icon={Copy}
                onClick={() =>
                  navigator.clipboard
                    ?.writeText(p.id)
                    .then(() => toast.notify({ tone: "success", title: "Đã copy ID" }))
                    .catch(() => toast.notify({ tone: "danger", title: "Trình duyệt chặn clipboard" }))
                }
              />
            </span>
          </Row>
        </dl>
      </section>
    </div>
  );
}

function CheckProxyButton({ proxyId }: { proxyId: string }) {
  const check = useCheckProxy();
  const toast = useToast();
  return (
    <Button
      size="sm"
      variant="ghost"
      icon={Radar}
      loading={check.isPending}
      onClick={() =>
        check
          .mutateAsync(proxyId)
          .then((r) => toast.notify({ tone: r.check.ok ? "success" : "danger", title: r.check.ok ? "Proxy sống" : "Proxy lỗi", description: r.message }))
          .catch((err) => toast.notify({ tone: "danger", title: "Không kiểm được proxy", description: errorMessage(err) }))
      }
    >
      Kiểm tra proxy
    </Button>
  );
}

/** Gán proxy cho một profile (admin hoặc người tự tạo). */
function AssignProxy({ p }: { p: ProfileDetail }) {
  const me = useCurrentUser();
  const isAdmin = me.operator.role === "admin";
  const canManage = isAdmin || Boolean(p.self_owned);
  const list = useProxies({ assigned: false, page_size: 100 }, canManage);
  const setProxy = useSetProfileProxy();
  const patch = usePatchProfile(p.id);
  const toast = useToast();
  const free = list.data?.items ?? [];
  const options = free.map((x) => ({ value: x.id, label: `${x.label} · ${x.display}` }));
  const [chosen, setChosen] = useState<string | undefined>(undefined);
  const disabled = p.state === "starting" || p.state === "running" || p.state === "closing";

  if (!canManage) return null;

  const assign = () => {
    if (!chosen) return;
    setProxy
      .mutateAsync({ profileId: p.id, proxyId: chosen })
      .then((updated) => {
        setChosen(undefined);
        const locChanged =
          updated.identity_request.timezone !== p.identity_request.timezone ||
          updated.identity_request.locale !== p.identity_request.locale;
        toast.notify({
          tone: "success",
          title: locChanged ? "Đã gán proxy & tự khớp múi giờ" : "Đã gán proxy",
          description: locChanged
            ? `Đã đổi sang ${updated.identity_request.timezone} (${updated.identity_request.locale}).`
            : "Mở profile để kiểm IP ra thật.",
        });
      })
      .catch((err) => toast.notify({ tone: "danger", title: "Không gán được proxy", description: errorMessage(err) }));
  };

  return (
    <section className="qp-section">
      <h3 className="qp-section__title">
        <Radar className="qp-section__icon" aria-hidden />
        Gán proxy
      </h3>
      {free.length === 0 ? (
        <EmptyState icon={Radar} title="Không còn proxy trống" compact>
          Mọi proxy đã gắn với profile khác, hoặc bạn chưa thêm proxy nào. Mỗi proxy chỉ phục vụ một profile.
        </EmptyState>
      ) : (
        <div className="row">
          <Select
            value={chosen}
            onValueChange={setChosen}
            options={options}
            placeholder="Chọn proxy trống…"
            ariaLabel="Chọn proxy để gán cho profile"
            disabled={disabled}
          />
          <Button size="sm" loading={setProxy.isPending} disabled={!chosen || disabled} onClick={assign}>
            Gán
          </Button>
        </div>
      )}
      {p.proxy && (
        <Button
          size="sm"
          variant="ghost"
          icon={X}
          loading={patch.isPending}
          disabled={disabled}
          onClick={() =>
            patch
              .mutateAsync({ proxy_id: null } as ProfilePatchRequest)
              .then(() => toast.notify({ tone: "success", title: "Đã bỏ proxy" }))
              .catch((err) => toast.notify({ tone: "danger", title: "Không bỏ được proxy", description: errorMessage(err) }))
          }
        >
          Bỏ proxy hiện tại
        </Button>
      )}
    </section>
  );
}

/** Cờ tuỳ chọn chạy; `allow_host_drift` chỉ admin đổi được. */
function LaunchFlags({ p }: { p: ProfileDetail }) {
  const me = useCurrentUser();
  const isAdmin = me.operator.role === "admin";
  const canManage = isAdmin || Boolean(p.self_owned);
  const patch = usePatchProfile(p.id);
  const toast = useToast();
  if (!canManage) return null;
  const allFlags: { key: "allow_direct_egress" | "allow_host_drift"; label: string; hint: string; adminOnly?: boolean }[] = [
    { key: "allow_direct_egress", label: "Cho ra mạng trực tiếp", hint: "Không proxy: IP ra được đo và ghi vào audit (ADR-007)." },
    { key: "allow_host_drift", label: "Cho phép lệch hệ điều hành", hint: "Mở persona Windows trên máy macOS — đổi bản engine, chỉ dùng khi bất khả kháng.", adminOnly: true },
  ];
  const flags = isAdmin ? allFlags : allFlags.filter((f) => !f.adminOnly);
  const set = (key: string, value: boolean) =>
    patch
      .mutateAsync({ [key]: value } as ProfilePatchRequest)
      .then(() => toast.notify({ tone: "success", title: "Đã lưu tuỳ chọn chạy" }))
      .catch((err) => toast.notify({ tone: "danger", title: "Không lưu được", description: errorMessage(err) }));
  return (
    <section className="qp-section">
      <h3 className="qp-section__title">
        <ShieldAlert className="qp-section__icon" aria-hidden />
        {isAdmin ? "Tuỳ chọn chạy · admin" : "Tuỳ chọn chạy"}
      </h3>
      <div className="stack-2">
        {flags.map((f) => {
          const on = Boolean((p as unknown as Record<string, unknown>)[f.key]);
          return (
            <label key={f.key} className="check-row">
              <input
                type="checkbox"
                checked={on}
                disabled={patch.isPending}
                onChange={(e) => void set(f.key, e.target.checked)}
              />
              <span className="stack-0">
                <span>{f.label}</span>
                <span className="muted small">{f.hint}</span>
              </span>
            </label>
          );
        })}
      </div>
    </section>
  );
}

function ProxyTab({ p }: { p: ProfileDetail }) {
  const me = useCurrentUser();
  const isAdmin = me.operator.role === "admin";
  const canManage = isAdmin || Boolean(p.self_owned);
  const req = p.identity_request;
  const x = p.proxy;
  const align = useAlignProfileGeo();
  const updateLoc = useUpdateProfileLocation();
  const toast = useToast();
  const geo = countryGeo(x?.country ?? null);
  const tzMismatch = geo && req.timezone !== geo.timezone;
  const canEditLocation = canManage && (p.state === "ready" || p.state === "maintenance" || p.state === "binding_conflict");
  const [tz, setTz] = useState(req.timezone);
  const [loc, setLoc] = useState(req.locale);
  const [locError, setLocError] = useState<string | null>(null);
  const locListId = useId();
  useEffect(() => {
    setTz(req.timezone);
    setLoc(req.locale);
    setLocError(null);
  }, [p.id, req.timezone, req.locale]);

  const saveLocation = (nextTz: string, nextLoc: string) => {
    const trimmedLoc = nextLoc.trim();
    if (!LOCALE_PATTERN.test(trimmedLoc)) {
      setLocError("Ngôn ngữ phải có dạng vi-VN hoặc en-US.");
      return;
    }
    setLocError(null);
    updateLoc
      .mutateAsync({ profileId: p.id, timezone: nextTz, locale: trimmedLoc })
      .then(() =>
        toast.notify({
          tone: "success",
          title: "Đã cập nhật múi giờ & ngôn ngữ",
          description: `${trimmedLoc} · ${nextTz} (giữ nguyên cookie & phiên đã lưu).`,
        }),
      )
      .catch((err) => toast.notify({ tone: "danger", title: "Không đổi được vị trí", description: errorMessage(err) }));
  };
  return (
    <div className="stack-5">
      <section className="qp-section">
        <h3 className="qp-section__title">Proxy</h3>
        {x ? (
          <div className="proxy-card">
            <div className="proxy-card__head">
              <Flag code={x.country} className="flag--lg" />
              <span className="stack-0">
                <span className="proxy-card__label">{x.label}</span>
                <span className="mono small muted">{x.display}</span>
              </span>
              {x.protocol && <span className="proto-tag">{PROTOCOL_LABEL[x.protocol]}</span>}
            </div>
            <dl className="dl dl--compact">
              <Row label="Quốc gia mong đợi">{x.country ? `${countryName(x.country)} (${x.country})` : <None>Chưa đặt</None>}</Row>
              <Row label="Chính sách IP">{x.exit_policy ? EXIT_POLICY_LABEL[x.exit_policy] : <None />}</Row>
              <Row label="Kiểm tra gần nhất">
                {x.last_check ? (
                  <span className={x.last_check.ok ? "text-success" : "text-danger"}>
                    {x.last_check.ok ? "OK" : "Lỗi"} · {formatRelative(x.last_check.at)}
                    {x.last_check.country ? ` · ${x.last_check.country}` : ""}
                  </span>
                ) : (
                  <None>Chưa kiểm</None>
                )}
              </Row>
            </dl>
            {canManage && (
              <div className="row">
                <CheckProxyButton proxyId={x.id} />
                <Button
                  size="sm"
                  variant="ghost"
                  icon={MapPin}
                  loading={align.isPending}
                  disabled={!canEditLocation}
                  onClick={() => {
                    align
                      .mutateAsync(p.id)
                      .then(() =>
                        toast.notify({
                          tone: "success",
                          title: "Đã khớp GEO theo proxy",
                          description: "Múi giờ + ngôn ngữ đã cập nhật theo lần kiểm proxy gần nhất (giữ nguyên cookie & phiên).",
                        }),
                      )
                      .catch((err) => toast.notify({ tone: "danger", title: "Không khớp được GEO", description: errorMessage(err) }));
                  }}
                >
                  Khớp GEO theo proxy
                </Button>
              </div>
            )}
          </div>
        ) : p.allow_direct_egress ? (
          <InlineAlert tone="info" live={false} title="Đang bật ra mạng trực tiếp">
            Profile này chạy không cần proxy; IP ra thật của máy sẽ được đo và ghi vào nhật ký hoạt động (ADR-007).
          </InlineAlert>
        ) : (
          <InlineAlert tone="warning" live={false} title="Chưa có proxy">
            Chưa đủ cấu hình để mở: mỗi profile cần một proxy riêng, hoặc bật “Cho ra mạng trực tiếp”.
          </InlineAlert>
        )}
      </section>

      <AssignProxy p={p} />
      <LaunchFlags p={p} />

      <section className="qp-section">
        <h3 className="qp-section__title">
          <MapPin className="qp-section__icon" aria-hidden />
          Vị trí &amp; ngôn ngữ · cấu hình đã lưu
        </h3>
        <dl className="dl dl--compact">
          <Row label="Ngôn ngữ (locale)">
            <span className="mono">{req.locale}</span>
          </Row>
          <Row label="Múi giờ">
            <span className="mono">{req.timezone}</span> <span className="muted small">UTC{utcOffset(req.timezone)}</span>
          </Row>
          <Row label="Vị trí (geolocation)">
            {req.geolocation ? (
              <span className="mono">
                {req.geolocation.latitude}, {req.geolocation.longitude} ± {req.geolocation.accuracy} m
              </span>
            ) : (
              <None>Không đặt</None>
            )}
          </Row>
        </dl>
        {tzMismatch && (
          <InlineAlert tone="info" live={false}>
            Múi giờ khác gợi ý theo quốc gia của proxy ({geo.code}: <span className="mono">{geo.timezone}</span>). Kiểm tra lại nếu proxy
            thật sự ở {geo.name}.
          </InlineAlert>
        )}
        {canManage && (
          <div className="stack-3">
            <TimezonePicker value={tz} onChange={setTz} />
            <div className="field">
              <label className="field__label" htmlFor={`${locListId}-input`}>
                Ngôn ngữ (locale)
              </label>
              <input
                id={`${locListId}-input`}
                className="input mono"
                list={locListId}
                value={loc}
                disabled={!canEditLocation}
                onChange={(e) => {
                  setLoc(e.target.value);
                  if (locError) setLocError(null);
                }}
                placeholder="vi-VN, en-US, ko-KR..."
              />
              <datalist id={locListId}>
                {LOCALE_SUGGESTIONS.map((item) => (
                  <option key={item.value} value={item.value}>
                    {item.label}
                  </option>
                ))}
              </datalist>
              {locError && <p className="field__error">{locError}</p>}
            </div>
            <div className="row">
              <Button
                size="sm"
                loading={updateLoc.isPending}
                disabled={!canEditLocation || (tz === req.timezone && loc.trim() === req.locale)}
                onClick={() => saveLocation(tz, loc)}
              >
                Lưu múi giờ &amp; ngôn ngữ
              </Button>
              {tzMismatch && geo && (
                <Button
                  size="sm"
                  variant="ghost"
                  loading={updateLoc.isPending}
                  disabled={!canEditLocation}
                  onClick={() => {
                    setTz(geo.timezone);
                    setLoc(geo.locale);
                    saveLocation(geo.timezone, geo.locale);
                  }}
                >
                  Đặt theo gợi ý ({geo.timezone})
                </Button>
              )}
            </div>
            {!canEditLocation && (
              <p className="muted small">Đóng profile trước khi đổi múi giờ hoặc ngôn ngữ.</p>
            )}
          </div>
        )}
      </section>

      <section className="qp-section">
        <h3 className="qp-section__title">
          <Gauge className="qp-section__icon" aria-hidden />
          Số đo kiểm tra gần nhất
        </h3>
        <EmptyState icon={Gauge} title="Chưa có số đo" compact>
          Số đo thật (IP ra, timezone, locale, WebGL, font…) chỉ có khi trình duyệt đang chạy. Cấu hình đã lưu ở trên không phải là kết
          quả kiểm tra.
        </EmptyState>
      </section>
    </div>
  );
}

function formatBytes(size: number | null): string {
  if (size === null || size < 0) return "—";
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / (1024 * 1024)).toFixed(1)} MB`;
}

function SessionTab({ p, status }: { p: ProfileDetail; status: RuntimeStatus | undefined }) {
  const me = useCurrentUser();
  const snapshots = useProfileSnapshots(p.id, true);
  const info = stateInfo(p.state, p.pending_operation);
  const rt = status?.runtime ?? null;
  const holder = p.holder ?? rt?.holder ?? null;
  return (
    <div className="stack-5">
      <section className="qp-section">
        <h3 className="qp-section__title">Phiên đã lưu</h3>
        <dl className="dl dl--compact">
          <Row label="Bản lưu hiện tại">{p.head_rev !== null ? <span className="mono">r{p.head_rev}</span> : <None>Chưa có (chưa có r0)</None>}</Row>
          <Row label="Đồng bộ gần nhất">
            {p.last_commit_at ? (
              <span title={formatFull(p.last_commit_at)}>
                {formatDateTime(p.last_commit_at)} <span className="muted">({formatRelative(p.last_commit_at)})</span>
              </span>
            ) : (
              <None>Chưa có bản lưu</None>
            )}
          </Row>
          <Row label="Trạng thái">
            <span className="stack-1">
              <StateBadge state={p.state} pending={p.pending_operation} />
              <span className="muted small">{info.description}</span>
            </span>
          </Row>
          <Row label="Người đang dùng">
            {holder ? (
              <span className="person">
                <Avatar name={holder.name} size="xs" />
                {holder.name}
                {holder.id === me.operator.id && <span className="muted"> (bạn)</span>}
              </span>
            ) : (
              <None>{rt ? "Không rõ" : "Không ai (không có phiên đang chạy)"}</None>
            )}
          </Row>
          {rt && (
            <Row label="Phiên đang chạy">
              <span className="stack-1">
                <span>
                  {rt.lease ? LEASE_LABEL[rt.lease] : "Chưa có lease"}
                  {rt.closing_requested && <span className="muted"> · đã yêu cầu đóng</span>}
                </span>
                <span className="muted small">
                  Worker <span className="mono">{rt.worker_id}</span>
                  {rt.started_at && (
                    <>
                      {" "}
                      · từ <span title={formatFull(rt.started_at)}>{formatRelative(rt.started_at)}</span>
                    </>
                  )}
                </span>
              </span>
            </Row>
          )}
          {status?.queued && (
            <Row label="Hàng chờ mở">
              Vị trí <span className="num">{status.queued.position}</span> ·{" "}
              {status.queued.operator_id === me.operator.id ? "yêu cầu của bạn" : "yêu cầu của người khác"} · từ{" "}
              <span title={formatFull(status.queued.since)}>{formatRelative(status.queued.since)}</span>
            </Row>
          )}
          <Row label="Lý do">{reasonLabel(p.state_reason) ?? <None>Không có</None>}</Row>
          <Row label="Thao tác đang chờ">{pendingLabel(p.pending_operation)}</Row>
        </dl>
      </section>
      <ExportBundleSection p={p} />
      <CookiesSection p={p} />
      <section className="qp-section">
        <h3 className="qp-section__title">Lịch sử bản lưu (Snapshots)</h3>
        {snapshots.isPending ? (
          <LoadingBlock lines={3} label="Đang tải lịch sử bản lưu…" />
        ) : snapshots.isError ? (
          <ErrorState error={snapshots.error} onRetry={() => void snapshots.refetch()} compact />
        ) : snapshots.data.length === 0 ? (
          <EmptyState icon={Info} title="Chưa có bản lưu nào" compact>
            Sau khi máy chạy hoàn tất r0 hoặc đóng sạch profile, các bản lưu sẽ hiện ở đây.
          </EmptyState>
        ) : (
          <ol className="timeline">
            {snapshots.data.map((s) => (
              <li key={s.snapshot_id} className="timeline__item">
                <span className="timeline__dot" aria-hidden />
                <div className="timeline__body">
                  <div className="timeline__head">
                    <span className="timeline__action">
                      <span className="mono">r{s.rev}</span> · {SNAPSHOT_KIND_LABEL[s.kind] ?? s.kind}
                    </span>
                    {s.is_head && <Badge tone="success">Hiện tại</Badge>}
                  </div>
                  <p className="timeline__meta">
                    <span>{formatBytes(s.size)}</span>
                    {s.identity_version !== null && (
                      <>
                        <span aria-hidden>·</span>
                        <span className="mono">id v{s.identity_version}</span>
                      </>
                    )}
                    <span aria-hidden>·</span>
                    <time dateTime={s.committed_at} title={formatFull(s.committed_at)}>
                      {formatRelative(s.committed_at)}
                    </time>
                  </p>
                </div>
              </li>
            ))}
          </ol>
        )}
      </section>
      <section className="qp-section">
        <h3 className="qp-section__title">
          <Info className="qp-section__icon" aria-hidden />
          Phiên và bản lưu hoạt động thế nào
        </h3>
        <ul className="bullets">
          <li>
            <strong>r0</strong> là bản lưu đầu tiên, tạo ngay sau khi sinh identity; trước đó profile “Đang khởi tạo” và chưa mở được.
          </li>
          <li>Mỗi lần đóng sạch, phiên (cookie, storage…) được lưu thành bản mới r1, r2…; lúc đang dùng có thể có thêm checkpoint. Lần mở sau bắt đầu từ bản mới nhất.</li>
          <li>Trình duyệt dừng bất thường thì profile ở “Đã dừng, cần khôi phục” cho tới khi khôi phục hoặc quản trị chấp nhận bản lưu gần nhất; không tự về Sẵn sàng.</li>
        </ul>
      </section>
    </div>
  );
}

function AuditTab({ id }: { id: string }) {
  const audit = useProfileAudit(id, true);
  if (audit.isPending) return <LoadingBlock lines={5} label="Đang tải nhật ký…" />;
  if (audit.isError) return <ErrorState error={audit.error} onRetry={() => void audit.refetch()} title="Không tải được nhật ký" compact />;
  if (audit.data.length === 0)
    return (
      <EmptyState icon={ScrollText} title="Chưa có hoạt động" compact>
        Mọi thao tác trên profile (tạo, sửa, xóa, xem vault…) được ghi ở đây.
      </EmptyState>
    );
  return (
    <ol className="timeline">
      {audit.data.map((e) => {
        const summary = summarizeDetails(e.details);
        const actor = e.actor_name ?? (e.actor_kind === "cli" ? "CLI" : e.actor_kind === "operator" ? "Không rõ" : "Hệ thống");
        return (
          <li key={e.id} className={cx("timeline__item", e.result !== "ok" && "is-failed")}>
            <span className="timeline__dot" aria-hidden />
            <div className="timeline__body">
              <div className="timeline__head">
                <span className="timeline__action">{auditActionLabel(e.action)}</span>
                {e.result !== "ok" && <ResultBadge result={e.result} />}
              </div>
              <p className="timeline__meta">
                <Avatar name={actor} size="xs" />
                <span>{actor}</span>
                <span aria-hidden>·</span>
                <time dateTime={e.at} title={formatFull(e.at)}>
                  {formatRelative(e.at)}
                </time>
              </p>
              {summary && <p className="timeline__details mono">{summary}</p>}
            </div>
          </li>
        );
      })}
    </ol>
  );
}

/** Mở / Đóng / Hủy chờ for the panel header. */
function PanelRun({ p, status }: { p: ProfileDetail; status: RuntimeStatus | undefined }) {
  const run = useRunState(p, status);
  return <RunControl p={p} run={run} size="md" />;
}

/** "Đang chờ slot · vị trí 2", "Đang mở bởi …", "Đang lưu và đóng…" under the title. */
function PanelRunNote({ p, status }: { p: ProfileDetail; status: RuntimeStatus | undefined }) {
  const run = useRunState(p, status);
  const note = runNote(run);
  if (!note) return null;
  const since = run.kind === "queued" ? run.since : run.kind === "live" ? run.startedAt : null;
  return (
    <p className="qp__run">
      <RunNoteText note={note} />
      {since && (
        <span className="muted small" title={formatFull(since)}>
          · từ {formatRelative(since)}
        </span>
      )}
    </p>
  );
}

export type PanelTab = "overview" | "accounts" | "proxy" | "session" | "audit";

export function QuickPanel({
  id,
  onClose,
  autoEditName,
  menuFor,
  inTrash,
  onCloseFocus,
}: {
  id: string;
  onClose: () => void;
  autoEditName: boolean;
  menuFor: (p: ProfileDetail, inTrash: boolean, opts: { inPanel: boolean }) => MenuEntry[];
  inTrash: boolean;
  onCloseFocus: () => void;
}) {
  const q = useProfile(id);
  const runtime = useProfileRuntime(id, { poll: true });
  const status = runtime.data;
  const me = useCurrentUser();
  const isAdmin = me.operator.role === "admin";
  const [tab, setTab] = useState<PanelTab>("overview");
  const p = q.data;

  useEffect(() => {
    if (autoEditName) setTab("overview");
  }, [autoEditName, id]);

  const header = (
    <div className="qp__header">
      {p ? <Avatar name={p.name} engine={p.engine} size="lg" /> : <span className="avatar avatar--lg skeleton" aria-hidden />}
      <div className="qp__titles">
        <SheetTitle className="qp__name">
          {p ? p.name : q.isError ? "Không mở được profile" : "Đang tải…"}
          {p?.fixture && <FixtureBadge />}
        </SheetTitle>
        {p && (
          <div className="qp__meta">
            <StateBadge state={p.state} pending={p.pending_operation} />
            <span className="qp__meta-text">
              {ENGINE_SHORT[p.engine]} · {TARGET_OS_LABEL[p.target_os]}
            </span>
          </div>
        )}
        {p && <PanelRunNote p={p} status={status} />}
      </div>
      <div className="qp__actions">
        {p && <PanelRun p={p} status={status} />}
        {p && (
          <DropdownMenu
            label={`Thao tác cho ${p.name}`}
            entries={menuFor(p, inTrash || Boolean(p.deleted_at), { inPanel: true })}
            trigger={
              <button type="button" className="btn btn--ghost btn--md btn--icon" aria-label="Thao tác khác">
                <MoreHorizontal className="btn__icon" aria-hidden />
              </button>
            }
          />
        )}
        <SheetClose asChild>
          <IconButton label="Đóng (Esc)" icon={X} />
        </SheetClose>
      </div>
    </div>
  );

  return (
    <Sheet
      open
      modal={false}
      onOpenChange={(o) => {
        if (!o) onClose();
      }}
      header={header}
      className="qp"
      bodyClassName="qp__body"
      ariaLabel={p ? `Profile ${p.name}` : "Profile"}
      onInteractOutside={(e) => {
        const t = e.target as Element | null;
        // Rows, the bulk bar, toasts and "Profile tôi đang mở" stay usable while the panel is open.
        if (t?.closest?.(".ptable, .bulkbar, .toast-region, .menu, .myrt, [data-radix-popper-content-wrapper]")) e.preventDefault();
      }}
      onEscapeKeyDown={(e) => {
        const el = document.activeElement;
        if (el instanceof Element && el.closest("[data-editing]")) e.preventDefault();
      }}
      onOpenAutoFocus={(e) => {
        // Focus the panel itself (not the first button, which would pop a tooltip).
        e.preventDefault();
        (e.currentTarget as HTMLElement | null)?.focus();
      }}
      onCloseAutoFocus={(e) => {
        e.preventDefault();
        onCloseFocus();
      }}
    >
      {q.isPending && <LoadingBlock lines={8} label="Đang tải chi tiết profile…" />}
      {q.isError && <ErrorState error={q.error} onRetry={() => void q.refetch()} title="Không tải được profile" />}
      {p && (isAdmin || p.self_owned) && p.state === "recovery_required" && !p.deleted_at && <RecoveryBlock p={p} status={status} />}
      {p && (
        <RTabs.Root value={tab} onValueChange={(v) => setTab(v as PanelTab)} className="tabs qp__tabs">
          <RTabs.List className="tabs__list" aria-label="Chi tiết profile">
            <RTabs.Trigger value="overview" className="tabs__trigger">
              Tổng quan
            </RTabs.Trigger>
            <RTabs.Trigger value="accounts" className="tabs__trigger">
              Tài khoản{p.accounts && p.accounts.length > 0 ? <span className="tabs__count">{p.accounts.length}</span> : null}
            </RTabs.Trigger>
            <RTabs.Trigger value="proxy" className="tabs__trigger">
              Proxy &amp; vị trí
            </RTabs.Trigger>
            <RTabs.Trigger value="session" className="tabs__trigger">
              Phiên &amp; đồng bộ
            </RTabs.Trigger>
            <RTabs.Trigger value="audit" className="tabs__trigger">
              Nhật ký
            </RTabs.Trigger>
          </RTabs.List>
          <RTabs.Content value="overview" className="tabs__panel">
            <OverviewTab p={p} autoEditName={autoEditName} />
          </RTabs.Content>
          <RTabs.Content value="accounts" className="tabs__panel">
            <AccountsTab profile={p} />
          </RTabs.Content>
          <RTabs.Content value="proxy" className="tabs__panel">
            <ProxyTab p={p} />
          </RTabs.Content>
          <RTabs.Content value="session" className="tabs__panel">
            <SessionTab p={p} status={status} />
          </RTabs.Content>
          <RTabs.Content value="audit" className="tabs__panel">
            <AuditTab id={p.id} />
          </RTabs.Content>
        </RTabs.Root>
      )}
      {p && !p.permissions.can_run && !isAdmin && (
        <p className="qp__foot muted small">
          <Badge tone="neutral" icon={ShieldAlert}>
            Không có quyền mở
          </Badge>{" "}
          Bạn chưa được cấp quyền mở profile này.
        </p>
      )}
    </Sheet>
  );
}
