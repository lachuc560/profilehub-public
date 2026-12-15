import * as RContext from "@radix-ui/react-context-menu";
import { ArrowDown, ArrowUp, ArrowUpDown, LifeBuoy, MoreHorizontal } from "lucide-react";
import { memo, useCallback, useEffect, useRef, useState, type KeyboardEvent, type MouseEvent, type ReactNode } from "react";
import type { ProfileSort, ProfileSummary } from "../../api/types";
import { Button } from "../../components/Button";
import { Checkbox, type CheckState } from "../../components/Checkbox";
import { ContextEntries, DropdownMenu, type MenuEntry } from "../../components/Menu";
import { Skeleton } from "../../components/States";
import { cx } from "../../lib/cx";
import type { TimeMode } from "../../lib/ui";
import { useIsAdmin } from "../auth/CurrentUser";
import { RunControl } from "../runtime/RunControl";
import { runNote, useRunState } from "../runtime/runState";
import { AccountsCell, AssigneeCell, EngineCell, ProfileCell, ProxyCell, StatusCell, TimeText } from "./cells";
import { InlineAssigneeCell, InlineFolderChip, InlineNoteButton, InlineProxyCell } from "./InlineRowEditors";

export type ColumnId = "accounts" | "proxy" | "engine" | "assignee" | "last_commit" | "updated" | "created";

export const OPTIONAL_COLUMNS: { id: ColumnId; label: string; defaultVisible: boolean }[] = [
  { id: "accounts", label: "Tài khoản", defaultVisible: true },
  { id: "proxy", label: "Proxy", defaultVisible: true },
  { id: "engine", label: "Engine · OS", defaultVisible: true },
  { id: "assignee", label: "Phụ trách", defaultVisible: true },
  { id: "last_commit", label: "Lưu gần nhất", defaultVisible: false },
  { id: "updated", label: "Cập nhật", defaultVisible: false },
  { id: "created", label: "Tạo lúc", defaultVisible: false },
];

type SortKey = "name" | "engine" | "state" | "last_commit" | "updated" | "created";

const SORT_CYCLE: Record<SortKey, { first: ProfileSort; second?: ProfileSort }> = {
  name: { first: "name", second: "-name" },
  engine: { first: "engine" },
  state: { first: "state" },
  last_commit: { first: "-last_commit", second: "last_commit" },
  updated: { first: "-updated", second: "updated" },
  created: { first: "-created", second: "created" },
};

function sortDir(sort: ProfileSort, key: SortKey): "ascending" | "descending" | "none" {
  if (sort === key) return "ascending";
  if (sort === `-${key}`) return "descending";
  return "none";
}

function SortHeader({ label, k, sort, onSort, className }: { label: string; k: SortKey; sort: ProfileSort; onSort: (s: ProfileSort) => void; className?: string }) {
  const dir = sortDir(sort, k);
  const Icon = dir === "ascending" ? ArrowUp : dir === "descending" ? ArrowDown : ArrowUpDown;
  const c = SORT_CYCLE[k];
  return (
    <th scope="col" aria-sort={dir} className={className}>
      <button
        type="button"
        className={cx("th-sort", dir !== "none" && "is-sorted")}
        onClick={() => onSort(sort === c.first && c.second ? c.second : c.first)}
        title={c.second ? `Sắp xếp theo ${label.toLowerCase()} (bấm lần nữa để đảo chiều)` : `Sắp xếp theo ${label.toLowerCase()}`}
      >
        {label}
        <Icon className="th-sort__icon" aria-hidden />
      </button>
    </th>
  );
}

interface RowProps {
  p: ProfileSummary;
  index: number;
  selected: boolean;
  active: boolean;
  open: boolean;
  inTrash: boolean;
  isAdmin: boolean;
  show: Record<ColumnId, boolean>;
  timeMode: TimeMode;
  menu: MenuEntry[];
  onToggle: (index: number, shift: boolean) => void;
  onOpen: (id: string, index: number) => void;
  onFocusRow: (index: number) => void;
  registerOpener: (id: string, open: (() => void) | null) => void;
}

/** Clicks on these do not open the quick panel. */
function isInteractive(t: EventTarget | null): boolean {
  return t instanceof Element && t.closest("button, a, input, label, [role=checkbox], [data-no-row-click]") !== null;
}

function RowMenu({ p, menu, registerOpener }: { p: ProfileSummary; menu: MenuEntry[]; registerOpener: RowProps["registerOpener"] }) {
  const btn = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    // Shift+F10 / Menu key on the row opens this menu (keyboard "right click").
    registerOpener(p.id, () => {
      btn.current?.focus();
      btn.current?.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    });
    return () => registerOpener(p.id, null);
  }, [p.id, registerOpener]);
  return (
    <DropdownMenu
      label={`Thao tác cho ${p.name}`}
      entries={menu}
      trigger={
        <button ref={btn} type="button" className="btn btn--ghost btn--sm btn--icon row-kebab" aria-label={`Thao tác khác cho ${p.name}`}>
          <MoreHorizontal className="btn__icon" aria-hidden />
        </button>
      }
    />
  );
}

const Row = memo(function Row({ p, index, selected, active, open, inTrash, isAdmin, show, timeMode, menu, onToggle, onOpen, onFocusRow, registerOpener }: RowProps) {
  const openers = useRef<(() => void) | null>(null);
  const run = useRunState(p);
  const isLive = p.state === "starting" || p.state === "running" || p.state === "closing";
  const canEdit = isAdmin || p.permissions?.can_edit_config !== false;
  const reg = useCallback(
    (id: string, fn: (() => void) | null) => {
      openers.current = fn;
      registerOpener(id, fn);
    },
    [registerOpener],
  );
  const onKeyDown = (e: KeyboardEvent<HTMLTableRowElement>) => {
    if (e.target !== e.currentTarget) return;
    if (e.key === "Enter") {
      e.preventDefault();
      onOpen(p.id, index);
    } else if (e.key === " ") {
      e.preventDefault();
      onToggle(index, e.shiftKey);
    } else if ((e.key === "F10" && e.shiftKey) || e.key === "ContextMenu") {
      e.preventDefault();
      openers.current?.();
    }
  };
  const onClick = (e: MouseEvent<HTMLTableRowElement>) => {
    if (isInteractive(e.target)) return;
    if (window.getSelection()?.toString()) return;
    onOpen(p.id, index);
  };
  return (
    <tr
      data-id={p.id}
      data-index={index}
      className={cx("prow", selected && "is-selected", open && "is-open")}
      aria-selected={selected}
      tabIndex={active ? 0 : -1}
      onKeyDown={onKeyDown}
      onClick={onClick}
      onFocus={(e) => {
        if (e.target === e.currentTarget) onFocusRow(index);
      }}
    >
      <td className="col-check">
        <Checkbox
          checked={selected}
          onCheckedChange={() => undefined}
          ariaLabel={`Chọn ${p.name}`}
          onClick={(e) => {
            e.preventDefault();
            onToggle(index, e.shiftKey);
          }}
        />
      </td>
      <td className="col-profile">
        <ProfileCell
          p={p}
          inlineFolder={inTrash ? undefined : <InlineFolderChip p={p} canChange={isAdmin} />}
          inlineNote={<InlineNoteButton p={p} disabled={inTrash || !canEdit} />}
        />
      </td>
      <td className="col-state">
        <StatusCell p={p} mode={timeMode} note={runNote(run)} />
      </td>
      {show.accounts && (
        <td className="col-accounts">
          <AccountsCell accounts={p.accounts} />
        </td>
      )}
      {show.proxy && (
        <td className="col-proxy">
          {inTrash ? (
            <ProxyCell proxy={p.proxy} allowDirect={p.allow_direct_egress} />
          ) : (
            <InlineProxyCell p={p} canChange={canEdit} isLive={isLive} />
          )}
        </td>
      )}
      {show.engine && (
        <td className="col-engine">
          <EngineCell p={p} />
        </td>
      )}
      {show.assignee && (
        <td className="col-assignee">
          {inTrash ? <AssigneeCell assignee={p.assignee} /> : <InlineAssigneeCell p={p} canChange={isAdmin} />}
        </td>
      )}
      {show.last_commit && (
        <td className="col-time">{p.last_commit_at ? <TimeText at={p.last_commit_at} mode={timeMode} /> : <span className="cell-empty">—</span>}</td>
      )}
      {show.updated && (
        <td className="col-time">
          <TimeText at={p.updated_at} mode={timeMode} />
        </td>
      )}
      {show.created && (
        <td className="col-time">
          <TimeText at={p.created_at} mode={timeMode} />
        </td>
      )}
      <td className="col-actions" data-no-row-click>
        <span className="row-actions">
          {p.state === "recovery_required" ? (
            <Button size="sm" variant="danger-ghost" icon={LifeBuoy} onClick={() => onOpen(p.id, index)}>
              Khôi phục
            </Button>
          ) : (
            <RunControl p={p} run={run} />
          )}
          <RowMenu p={p} menu={menu} registerOpener={reg} />
        </span>
      </td>
    </tr>
  );
});

export function ProfileTable({
  items,
  loading,
  fetching,
  rowsWhileLoading,
  hidden,
  sort,
  onSort,
  selected,
  onToggle,
  onTogglePage,
  activeIndex,
  onActiveChange,
  openId,
  onOpen,
  menuFor,
  timeMode,
  emptySlot,
  inTrash,
}: {
  items: ProfileSummary[];
  loading: boolean;
  fetching: boolean;
  rowsWhileLoading: number;
  hidden: Set<ColumnId>;
  sort: ProfileSort;
  onSort: (s: ProfileSort) => void;
  selected: ReadonlyMap<string, ProfileSummary>;
  onToggle: (index: number, shift: boolean) => void;
  onTogglePage: (select: boolean) => void;
  activeIndex: number;
  onActiveChange: (i: number) => void;
  openId: string | undefined;
  onOpen: (id: string, index: number) => void;
  menuFor: (p: ProfileSummary, inTrash: boolean) => MenuEntry[];
  timeMode: TimeMode;
  emptySlot: ReactNode;
  inTrash: boolean;
}) {
  const show: Record<ColumnId, boolean> = {
    accounts: !hidden.has("accounts"),
    proxy: !hidden.has("proxy"),
    engine: !hidden.has("engine"),
    assignee: !hidden.has("assignee"),
    last_commit: !hidden.has("last_commit"),
    updated: !hidden.has("updated"),
    created: !hidden.has("created"),
  };
  const isAdmin = useIsAdmin();
  // Stable object for memoized rows.
  const stableShow = useMemoShow(JSON.stringify(show), show);
  const pageSelected = items.filter((p) => selected.has(p.id)).length;
  const headerState: CheckState = items.length > 0 && pageSelected === items.length ? true : pageSelected > 0 ? "indeterminate" : false;
  const colCount = 4 + Object.values(show).filter(Boolean).length;
  const openers = useRef(new Map<string, () => void>());
  const registerOpener = useCallback((id: string, fn: (() => void) | null) => {
    if (fn) openers.current.set(id, fn);
    else openers.current.delete(id);
  }, []);
  const [ctxRow, setCtxRow] = useState<ProfileSummary | null>(null);

  // Menus are rebuilt only when the row data changes (memoized rows).
  const menus = useMenus(items, menuFor, inTrash);

  return (
    <div className={cx("ptable-wrap", fetching && !loading && "is-refreshing")}>
      <div className="table-progress" aria-hidden={!fetching} />
      <table className="ptable" aria-busy={loading || fetching} aria-label="Danh sách profile">
        <thead>
          <tr>
            <th scope="col" className="col-check">
              <Checkbox
                checked={headerState}
                onCheckedChange={(v) => onTogglePage(v)}
                ariaLabel={headerState === true ? "Bỏ chọn mọi profile trên trang" : "Chọn mọi profile trên trang"}
                disabled={loading || items.length === 0}
              />
            </th>
            <SortHeader label="Profile" k="name" sort={sort} onSort={onSort} className="col-profile" />
            <SortHeader label="Trạng thái" k="state" sort={sort} onSort={onSort} className="col-state" />
            {show.accounts && (
              <th scope="col" className="col-accounts">
                Tài khoản
              </th>
            )}
            {show.proxy && (
              <th scope="col" className="col-proxy">
                Proxy
              </th>
            )}
            {show.engine && <SortHeader label="Engine · OS" k="engine" sort={sort} onSort={onSort} className="col-engine" />}
            {show.assignee && (
              <th scope="col" className="col-assignee">
                Phụ trách
              </th>
            )}
            {show.last_commit && <SortHeader label="Lưu gần nhất" k="last_commit" sort={sort} onSort={onSort} className="col-time" />}
            {show.updated && <SortHeader label="Cập nhật" k="updated" sort={sort} onSort={onSort} className="col-time" />}
            {show.created && <SortHeader label="Tạo lúc" k="created" sort={sort} onSort={onSort} className="col-time" />}
            <th scope="col" className="col-actions">
              <span className="sr-only">Thao tác</span>
            </th>
          </tr>
        </thead>
        {loading ? (
          <tbody>
            {Array.from({ length: rowsWhileLoading }, (_, i) => (
              <tr key={`sk${i}`} className="prow prow--skeleton" aria-hidden>
                <td className="col-check">
                  <Skeleton width={16} height={16} />
                </td>
                <td className="col-profile">
                  <span className="pcell">
                    <Skeleton width={32} height={32} className="skeleton--avatar" />
                    <span className="stack-1" style={{ flex: 1 }}>
                      <Skeleton width={`${50 + ((i * 13) % 30)}%`} />
                      <Skeleton width={`${30 + ((i * 7) % 20)}%`} height={10} />
                    </span>
                  </span>
                </td>
                {Array.from({ length: colCount - 2 }, (_, j) => (
                  <td key={j}>
                    <Skeleton width={`${45 + (((i + j) * 11) % 40)}%`} />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        ) : items.length === 0 ? (
          <tbody>
            <tr className="prow--empty">
              <td colSpan={colCount}>{emptySlot}</td>
            </tr>
          </tbody>
        ) : (
          <RContext.Root
            modal={false}
            onOpenChange={(o) => {
              if (!o) setCtxRow(null);
            }}
          >
            <RContext.Trigger asChild>
              <tbody
                onContextMenu={(e) => {
                  const tr = (e.target as Element).closest<HTMLTableRowElement>("tr[data-id]");
                  const idx = tr ? Number(tr.dataset.index) : -1;
                  setCtxRow(items[idx] ?? null);
                  if (idx >= 0) onActiveChange(idx);
                }}
              >
                {items.map((p, i) => (
                  <Row
                    key={p.id}
                    p={p}
                    index={i}
                    selected={selected.has(p.id)}
                    active={i === activeIndex}
                    open={openId === p.id}
                    inTrash={inTrash}
                    isAdmin={isAdmin}
                    show={stableShow}
                    timeMode={timeMode}
                    menu={menus.get(p.id) ?? []}
                    onToggle={onToggle}
                    onOpen={onOpen}
                    onFocusRow={onActiveChange}
                    registerOpener={registerOpener}
                  />
                ))}
              </tbody>
            </RContext.Trigger>
            <RContext.Portal>
              <RContext.Content className="menu" collisionPadding={8} aria-label={ctxRow ? `Thao tác cho ${ctxRow.name}` : "Thao tác"}>
                {ctxRow && (
                  <>
                    <RContext.Label className="menu__group-label menu__group-label--name">{ctxRow.name}</RContext.Label>
                    <ContextEntries entries={menus.get(ctxRow.id) ?? []} />
                  </>
                )}
              </RContext.Content>
            </RContext.Portal>
          </RContext.Root>
        )}
      </table>
    </div>
  );
}

function useMemoShow(key: string, show: Record<ColumnId, boolean>): Record<ColumnId, boolean> {
  const ref = useRef<{ key: string; value: Record<ColumnId, boolean> } | null>(null);
  if (!ref.current || ref.current.key !== key) ref.current = { key, value: show };
  return ref.current.value;
}

function useMenus(items: ProfileSummary[], menuFor: (p: ProfileSummary, inTrash: boolean) => MenuEntry[], inTrash: boolean) {
  const cache = useRef<{ fn: unknown; trash: boolean; map: Map<ProfileSummary, MenuEntry[]> }>({ fn: null, trash: false, map: new Map() });
  if (cache.current.fn !== menuFor || cache.current.trash !== inTrash) cache.current = { fn: menuFor, trash: inTrash, map: new Map() };
  const out = new Map<string, MenuEntry[]>();
  const nextMap = new Map<ProfileSummary, MenuEntry[]>();
  for (const p of items) {
    const m = cache.current.map.get(p) ?? menuFor(p, inTrash);
    nextMap.set(p, m);
    out.set(p.id, m);
  }
  cache.current.map = nextMap;
  return out;
}
