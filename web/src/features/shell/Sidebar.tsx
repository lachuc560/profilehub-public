import {
  Activity,
  AlertTriangle,
  Bookmark,
  ChevronDown,
  CircleDashed,
  Folder,
  FolderOpen,
  FolderPlus,
  Gauge,
  KeyRound,
  Layers,
  MoreHorizontal,
  Network,
  PanelLeftClose,
  PanelLeftOpen,
  Pencil,
  PlayCircle,
  Settings,
  ShieldUser,
  Trash2,
  UserRound,
  UsersRound,
  X,
  type LucideIcon,
} from "lucide-react";
import { useDesktopClient } from "./useDesktopClient";
import { useState, type FormEvent, type ReactNode } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { errorMessage, isApiError } from "../../api/client";
import { useCreateGroup, useDeleteGroup, useMeta, useMyRuntimes, useProfilesOverview, useRenameGroup } from "../../api/hooks";
import type { OverviewGroup, ProfileView } from "../../api/types";
import { BrandMark } from "../../components/Brand";
import { Button, IconButton } from "../../components/Button";
import { ConfirmDialog, Modal } from "../../components/Dialog";
import { Field } from "../../components/Field";
import { DropdownMenu } from "../../components/Menu";
import { useToast } from "../../components/Toast";
import { Tip } from "../../components/Tooltip";
import { cx } from "../../lib/cx";
import { formatNumber } from "../../lib/format";
import { platformLabel, readinessInfo, VIEW_HINT, VIEW_LABEL } from "../../lib/labels";
import { isStringArray, readPref, writePref } from "../../lib/prefs";
import { useUi } from "../../lib/ui";
import { useCurrentUser } from "../auth/CurrentUser";
import { clearedFilters, isProfilesPath, parseFilters, serializeFilters, useProfileFilters, useSavedViews } from "../profiles/filters";
import { MyRuntimesRail, MyRuntimesSection, useRuntimeAvailability } from "../runtime/MyRuntimes";

interface NavItem {
  to: string;
  label: string;
  icon: LucideIcon;
  admin?: boolean;
}

const NAV: NavItem[] = [
  { to: "/profiles", label: "Profiles", icon: UsersRound },
  { to: "/proxies", label: "Proxy", icon: Network },
  { to: "/operators", label: "Nhân sự & quyền", icon: ShieldUser, admin: true },
  { to: "/monitor", label: "Hệ thống", icon: Gauge, admin: true },
  { to: "/activity", label: "Hoạt động", icon: Activity, admin: true },
  { to: "/settings", label: "Cài đặt", icon: Settings },
];

const VIEW_ICON: Partial<Record<ProfileView, LucideIcon>> = {
  all: Layers,
  mine: UserRound,
  running: PlayCircle,
  attention: AlertTriangle,
};

const SIDEBAR_VIEWS: ProfileView[] = ["all", "mine", "running", "attention"];

const SECTIONS_PREF = "sidebar.collapsedSections";

function useCollapsedSections() {
  const [closed, setClosed] = useState<string[]>(() => readPref<string[]>(SECTIONS_PREF, [], isStringArray));
  const toggle = (id: string) =>
    setClosed((prev) => {
      const next = prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id];
      writePref(SECTIONS_PREF, next);
      return next;
    });
  return { isOpen: (id: string) => !closed.includes(id), toggle };
}

function SideItem({
  icon: Icon,
  label,
  count,
  active,
  onClick,
  tone,
  hint,
  extra,
  disabledReason,
}: {
  icon?: LucideIcon;
  label: ReactNode;
  count?: number | null;
  active?: boolean;
  onClick?: () => void;
  tone?: "danger";
  hint?: string;
  extra?: ReactNode;
  disabledReason?: string;
}) {
  const btn = (
    <button
      type="button"
      className={cx("side-item", active && "is-active", disabledReason && "is-disabled")}
      aria-current={active ? "true" : undefined}
      aria-disabled={disabledReason ? true : undefined}
      onClick={disabledReason ? undefined : onClick}
      title={disabledReason ? undefined : hint}
    >
      {Icon && <Icon className="side-item__icon" aria-hidden />}
      <span className="side-item__label">{label}</span>
      {count !== undefined && count !== null && (
        <span className={cx("side-item__count", tone === "danger" && count > 0 && "side-item__count--danger")}>{formatNumber(count)}</span>
      )}
    </button>
  );
  return (
    <li className="side-item-wrap">
      {disabledReason ? <Tip content={disabledReason}>{btn}</Tip> : btn}
      {extra}
    </li>
  );
}

function Section({
  id,
  title,
  children,
  open,
  onToggle,
  action,
}: {
  id: string;
  title: string;
  children: ReactNode;
  open: boolean;
  onToggle: (id: string) => void;
  action?: ReactNode;
}) {
  const listId = `side-sec-${id}`;
  return (
    <section className="side-section">
      <div className="side-section__head">
        <button type="button" className="side-section__toggle" aria-expanded={open} aria-controls={listId} onClick={() => onToggle(id)}>
          <ChevronDown className={cx("side-section__chev", !open && "is-closed")} aria-hidden />
          {title}
        </button>
        {action}
      </div>
      {open && (
        <ul className="side-list" id={listId}>
          {children}
        </ul>
      )}
    </section>
  );
}

function NewFolder() {
  const create = useCreateGroup();
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const navigate = useNavigate();

  if (!adding) {
    return (
      <li>
        <button type="button" className="side-item side-item--add" onClick={() => setAdding(true)}>
          <FolderPlus className="side-item__icon" aria-hidden />
          <span className="side-item__label">Thư mục mới</span>
        </button>
      </li>
    );
  }
  const submit = () => {
    const n = name.trim();
    if (!n || n.length > 80) {
      setError("Tên thư mục cần 1–80 ký tự.");
      return;
    }
    create.mutate(n, {
      onSuccess: (g) => {
        setAdding(false);
        setName("");
        setError(null);
        navigate({ pathname: "/profiles", search: `?group_id=${g.id}` });
      },
      onError: (e) => setError(isApiError(e) ? e.message : "Không tạo được thư mục."),
    });
  };
  return (
    <li className="side-new">
      <input
        className="input input--sm"
        autoFocus
        value={name}
        maxLength={80}
        placeholder="Tên thư mục, Enter để tạo"
        aria-label="Tên thư mục mới"
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? "side-new-err" : undefined}
        disabled={create.isPending}
        onChange={(e) => {
          setName(e.target.value);
          setError(null);
        }}
        onKeyDown={(e) => {
          if (e.key === "Enter") {
            e.preventDefault();
            submit();
          } else if (e.key === "Escape") {
            e.preventDefault();
            e.stopPropagation();
            setAdding(false);
            setError(null);
          }
        }}
        onBlur={() => {
          if (!name.trim()) setAdding(false);
        }}
      />
      {error && (
        <p className="side-new__error" id="side-new-err" role="alert">
          {error}
        </p>
      )}
    </li>
  );
}

function ProfilesSections() {
  const overview = useProfilesOverview();
  const { filters, update, replace } = useProfileFilters();
  const navigate = useNavigate();
  const saved = useSavedViews();
  const { isOpen, toggle } = useCollapsedSections();
  const location = useLocation();
  const toast = useToast();
  const renameGroup = useRenameGroup();
  const deleteGroup = useDeleteGroup();
  const [renaming, setRenaming] = useState<OverviewGroup | null>(null);
  const [renameValue, setRenameValue] = useState("");
  const [renameErr, setRenameErr] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<OverviewGroup | null>(null);
  const o = overview.data;
  const count = (n: number | undefined) => (o ? (n ?? 0) : null);
  const inTrash = filters.trash;

  const setView = (v: ProfileView) => {
    if (v === "all") replace(clearedFilters(filters, false));
    else update({ view: v, trash: false });
  };

  const submitRename = (e: FormEvent) => {
    e.preventDefault();
    if (!renaming || renameGroup.isPending) return;
    const next = renameValue.trim();
    if (!next || next.length > 80) {
      setRenameErr("Tên thư mục cần 1–80 ký tự.");
      return;
    }
    renameGroup.mutate(
      { id: renaming.id, name: next },
      {
        onSuccess: () => {
          toast.notify({ tone: "success", title: `Đã đổi tên thành “${next}”` });
          setRenaming(null);
        },
        onError: (err) => setRenameErr(isApiError(err) ? err.message : "Không đổi được tên thư mục."),
      },
    );
  };

  return (
    <div className="sidebar__scroll">
      <Section id="views" title="Chế độ xem" open={isOpen("views")} onToggle={toggle}>
        {SIDEBAR_VIEWS.map((v) => (
          <SideItem
            key={v}
            icon={VIEW_ICON[v]}
            label={VIEW_LABEL[v]}
            hint={VIEW_HINT[v]}
            count={count(o?.views[v])}
            tone={v === "attention" ? "danger" : undefined}
            active={!inTrash && filters.view === v && (v !== "all" || (!filters.group_id && !filters.ungrouped && !filters.platform && !filters.engine))}
            onClick={() => setView(v)}
          />
        ))}
      </Section>

      {saved.views.length > 0 && (
        <Section id="saved" title="Chế độ xem của tôi" open={isOpen("saved")} onToggle={toggle}>
          {saved.views.map((sv) => {
            const active =
              isProfilesPath(location.pathname) &&
              serializeFilters(parseFilters(new URLSearchParams(location.search)), { withPage: false }).toString() === sv.query;
            return (
              <SideItem
                key={sv.id}
                icon={Bookmark}
                label={sv.name}
                active={active}
                hint="Chế độ xem đã lưu trên trình duyệt này"
                onClick={() => replace(parseFilters(new URLSearchParams(sv.query)))}
                extra={
                  <button
                    type="button"
                    className="side-item__remove"
                    aria-label={`Xóa chế độ xem ${sv.name}`}
                    onClick={() => saved.remove(sv.id)}
                  >
                    <X aria-hidden />
                  </button>
                }
              />
            );
          })}
        </Section>
      )}

      <Section id="folders" title="Thư mục" open={isOpen("folders")} onToggle={toggle}>
        {(o?.groups ?? []).map((g) => (
          <SideItem
            key={g.id}
            icon={filters.group_id === g.id ? FolderOpen : Folder}
            label={g.name}
            count={g.count}
            active={!inTrash && filters.group_id === g.id}
            onClick={() => update({ group_id: filters.group_id === g.id ? undefined : g.id, ungrouped: false, trash: false })}
            extra={
              <DropdownMenu
                label={`Tùy chọn thư mục ${g.name}`}
                entries={[
                  {
                    id: "rename",
                    label: "Đổi tên",
                    icon: Pencil,
                    onSelect: () => {
                      setRenaming(g);
                      setRenameValue(g.name);
                      setRenameErr(null);
                    },
                  },
                  {
                    id: "delete",
                    label: "Xóa thư mục",
                    icon: Trash2,
                    danger: true,
                    onSelect: () => setDeleting(g),
                  },
                ]}
                trigger={
                  <button type="button" className="side-item__remove" aria-label={`Tùy chọn thư mục ${g.name}`}>
                    <MoreHorizontal aria-hidden />
                  </button>
                }
              />
            }
          />
        ))}
        <SideItem
          icon={CircleDashed}
          label="Chưa xếp thư mục"
          count={count(o?.ungrouped)}
          active={!inTrash && filters.ungrouped}
          onClick={() => update({ ungrouped: !filters.ungrouped, group_id: undefined, trash: false })}
        />
        <NewFolder />
      </Section>

      <Modal
        open={renaming !== null}
        onOpenChange={(open) => {
          if (!open) setRenaming(null);
        }}
        title="Đổi tên thư mục"
        size="sm"
        onSubmit={submitRename}
        footer={
          <>
            <Button variant="secondary" onClick={() => setRenaming(null)}>
              Hủy
            </Button>
            <Button type="submit" variant="primary" loading={renameGroup.isPending}>
              Lưu
            </Button>
          </>
        }
      >
        <Field label="Tên thư mục" required error={renameErr ?? undefined}>
          {(f) => (
            <input
              {...f}
              className="input"
              value={renameValue}
              maxLength={80}
              autoFocus
              onChange={(e) => {
                setRenameValue(e.target.value);
                if (renameErr) setRenameErr(null);
              }}
            />
          )}
        </Field>
      </Modal>

      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(open) => {
          if (!open) setDeleting(null);
        }}
        title={`Xóa thư mục “${deleting?.name ?? ""}”?`}
        confirmLabel="Xóa thư mục"
        danger
        onConfirm={async () => {
          if (!deleting) return;
          try {
            const res = await deleteGroup.mutateAsync(deleting.id);
            if (filters.group_id === deleting.id) update({ group_id: undefined });
            toast.notify({
              tone: "success",
              title: `Đã xóa thư mục “${deleting.name}”`,
              description: res.moved_profiles > 0 ? `${formatNumber(res.moved_profiles)} profile được chuyển sang “Chưa xếp thư mục”.` : undefined,
            });
          } catch (e) {
            toast.notify({ tone: "danger", title: "Không xóa được thư mục", description: errorMessage(e) });
            throw e;
          }
        }}
      >
        <p>
          Các profile trong thư mục này <strong>không bị xóa</strong>, chỉ chuyển sang trạng thái “Chưa xếp thư mục”. Quyền gán theo thư mục này sẽ
          được gỡ.
        </p>
      </ConfirmDialog>

      {o && o.platforms.length > 0 && (
        <Section id="platforms" title="Nền tảng" open={isOpen("platforms")} onToggle={toggle}>
          {o.platforms.map((p) => (
            <SideItem
              key={p.platform}
              icon={KeyRound}
              label={platformLabel(p.platform)}
              count={p.count}
              active={!inTrash && filters.platform === p.platform}
              onClick={() => update({ platform: filters.platform === p.platform ? undefined : p.platform, trash: false })}
            />
          ))}
        </Section>
      )}

      <ul className="side-list side-list--trash">
        <SideItem
          icon={Trash2}
          label="Thùng rác"
          count={o?.trash ?? null}
          active={inTrash}
          onClick={() => (inTrash ? replace(clearedFilters(filters, false)) : navigate({ pathname: "/profiles", search: "?trash=1" }))}
        />
      </ul>
    </div>
  );
}

/** My open profiles on top, plus one clean host/connection status row. */
function SystemCard({ collapsed }: { collapsed: boolean }) {
  const meta = useMeta();
  const m = meta.data;
  const avail = useRuntimeAvailability();
  const desktop = useDesktopClient();
  const quota = useMyRuntimes((d) => d.quota).data;
  const workerText = !avail.known
    ? "…"
    : avail.online
      ? avail.workers !== null
        ? `${formatNumber(avail.workers)} trực tuyến`
        : "trực tuyến"
      : "chưa có máy nào";
  const workerTone = !avail.known ? "neutral" : avail.online ? "success" : "warning";
  if (collapsed) {
    return (
      <div className="system-rail">
        <MyRuntimesRail />
        <Tip content={`Máy chạy: ${workerText} · Slot trống: ${avail.freeSlots ?? "—"}`} side="right">
          <span className="system-rail__dot" tabIndex={0} aria-label={`Máy chạy: ${workerText}`}>
            <span className={cx("dot", `dot--${workerTone}`)} />
          </span>
        </Tip>
      </div>
    );
  }
  const desktopTone =
    desktop.state === "running"
      ? "success"
      : desktop.state === "error"
        ? "danger"
        : "warning";
  const desktopVal =
    desktop.state === "running"
      ? `Sẵn sàng${quota ? ` · ${formatNumber(quota.used)}/${formatNumber(quota.limit)}` : ""}`
      : desktop.state === "provisioning"
        ? (desktop.progress_label ?? (desktop.progress_pct != null ? `Tải nhân ${desktop.progress_pct}%` : "Đang tải nhân…"))
        : desktop.state === "pairing"
          ? "Đang kết nối…"
          : desktop.state === "error"
            ? "Lỗi kết nối"
            : "Đang chờ";
  const engineHint =
    m && m.engines.length > 0
      ? m.engines.map((e) => `${e.label} (${e.browser_version}) — ${readinessInfo(e.readiness).label}`).join("\n")
      : "";
  const statusTooltip = [
    desktop.error ?? desktop.progress_label ?? (desktop.worker_id ? `Máy: ${desktop.worker_id}` : null),
    `Máy chạy: ${workerText} · Slot trống: ${avail.freeSlots ?? "—"}`,
    engineHint,
  ]
    .filter(Boolean)
    .join("\n");
  return (
    <section className="system-card" aria-label="Profile đang mở và trạng thái hệ thống">
      <MyRuntimesSection />
      <div className="system-card__sep" aria-hidden />
      <div className="system-card__row" title={statusTooltip}>
        <span className={cx("dot", `dot--${desktop.is_desktop_client ? desktopTone : workerTone}`)} aria-hidden />
        <span className="system-card__key">Máy này</span>
        <span className="system-card__val">
          {desktop.is_desktop_client
            ? desktopVal
            : avail.online
              ? `Trực tuyến · ${formatNumber(avail.freeSlots ?? 0)} slot`
              : "Mở bằng App"}
        </span>
      </div>
    </section>
  );
}

export function Sidebar() {
  const me = useCurrentUser();
  const isAdmin = me.operator.role === "admin";
  const { sidebarCollapsed: collapsed, setSidebarCollapsed } = useUi();
  const location = useLocation();
  const onProfiles = isProfilesPath(location.pathname);

  return (
    <aside className={cx("sidebar", collapsed && "is-collapsed")} aria-label="Thanh bên">
      <div className="sidebar__workspace">
        <BrandMark size={28} />
        {!collapsed && (
          <span className="sidebar__brand">
            <span className="sidebar__brand-name">ProfileHub</span>
          </span>
        )}
        <IconButton
          className="sidebar__collapse"
          size="sm"
          label={collapsed ? "Mở rộng thanh bên" : "Thu gọn thanh bên"}
          icon={collapsed ? PanelLeftOpen : PanelLeftClose}
          onClick={() => setSidebarCollapsed(!collapsed)}
        />
      </div>
      <nav className="side-nav" aria-label="Điều hướng chính">
        <ul>
          {NAV.filter((n) => !n.admin || isAdmin).map((n) => {
            // Plain string className: Radix Slot (tooltip trigger) cannot merge NavLink's function form.
            const active =
              location.pathname === n.to ||
              location.pathname.startsWith(`${n.to}/`) ||
              (n.to === "/monitor" && (location.pathname === "/machines" || location.pathname.startsWith("/machines/")));
            const link = (
              <Link to={n.to} className={cx("side-nav__link", active && "is-active")} aria-current={active ? "page" : undefined}>
                <n.icon className="side-nav__icon" aria-hidden />
                <span className={collapsed ? "sr-only" : "side-nav__label"}>{n.label}</span>
              </Link>
            );
            return (
              <li key={n.to}>
                {collapsed ? (
                  <Tip content={n.label} side="right">
                    {link}
                  </Tip>
                ) : (
                  link
                )}
              </li>
            );
          })}
        </ul>
      </nav>
      {onProfiles && !collapsed ? <ProfilesSections /> : <div className="sidebar__spacer" />}
      <SystemCard collapsed={collapsed} />
    </aside>
  );
}
