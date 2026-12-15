import { AlertTriangle, FilterX, Hourglass, Inbox, LogIn, PlayCircle, Plus, SearchX, Trash2, UserRound, WifiOff, type LucideIcon } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useLocation, useMatch, useNavigate } from "react-router-dom";
import { useEmptyTrash, useProfiles } from "../../api/hooks";
import type { ProfileSummary, ProfileView } from "../../api/types";
import { Button } from "../../components/Button";
import { ConfirmDialog } from "../../components/Dialog";
import { Pagination } from "../../components/Pagination";
import { EmptyState, ErrorState, InlineAlert, LoadingNote } from "../../components/States";
import { useToast } from "../../components/Toast";
import { cx } from "../../lib/cx";
import { formatNumber } from "../../lib/format";
import { useHotkeys } from "../../lib/hotkeys";
import { VIEW_LABEL } from "../../lib/labels";
import { readPref, writePref } from "../../lib/prefs";
import { useUi } from "../../lib/ui";
import { useIsAdmin } from "../auth/CurrentUser";
import { PageHeader } from "../shell/AppShell";
import { ProfileActionsProvider, useProfileMenu, type BulkOutcome } from "./actions";
import { BulkBar } from "./BulkBar";
import { toApiParams, useProfileFilters } from "./filters";
import { ProfileTable, OPTIONAL_COLUMNS, type ColumnId } from "./ProfileTable";
import { ProfileToolbar } from "./ProfileToolbar";
import { QuickPanel } from "./QuickPanel";
import { StatStrip } from "./StatStrip";

const COLUMN_PREF = "profiles.v2.hiddenColumns";
const COLUMN_IDS = OPTIONAL_COLUMNS.map((c) => c.id);

function isColumnList(v: unknown): v is ColumnId[] {
  return Array.isArray(v) && v.every((x) => typeof x === "string" && (COLUMN_IDS as string[]).includes(x));
}

const VIEW_EMPTY: Partial<Record<ProfileView, { icon: LucideIcon; title: string; text: string }>> = {
  mine: { icon: UserRound, title: "Chưa có profile nào giao cho bạn", text: "Quản trị viên giao profile ở cột Phụ trách hoặc bằng thao tác hàng loạt “Giao cho…”." },
  running: { icon: PlayCircle, title: "Không có profile nào đang chạy", text: "Profile đang mở hoặc đang lưu sẽ hiện ở đây." },
  attention: { icon: AlertTriangle, title: "Không có profile nào cần xử lý", text: "Không có lỗi phiên, xung đột hay tài khoản cần đăng nhập lại." },
  needs_login: { icon: LogIn, title: "Mọi tài khoản đã được đánh dấu đăng nhập", text: "Không có tài khoản nào chưa đăng nhập hoặc cần đăng nhập lại." },
  initializing: { icon: Hourglass, title: "Không có profile đang khởi tạo", text: "Profile mới tạo sẽ ở đây cho tới khi có bản lưu đầu tiên." },
  no_proxy: { icon: WifiOff, title: "Mọi profile đều đã có proxy", text: "Tốt: profile nào cũng đủ cấu hình proxy." },
};

function ProfilesInner({ outcome }: { outcome: BulkOutcome | null }) {
  const routeId = useMatch("/profiles/:id")?.params.id;
  const navigate = useNavigate();
  const location = useLocation();
  const isAdmin = useIsAdmin();
  const ui = useUi();
  const toast = useToast();
  const emptyTrash = useEmptyTrash();
  const [emptyTrashOpen, setEmptyTrashOpen] = useState(false);
  const { filters, update, clear, hasFilters, search } = useProfileFilters();
  const params = useMemo(() => toApiParams(filters), [filters]);
  const list = useProfiles(params);
  const items = useMemo(() => list.data?.items ?? [], [list.data]);
  const inTrash = filters.trash;
  const navState = location.state as { fromList?: boolean; edit?: boolean } | null;

  // --- columns ----------------------------------------------------------------------
  const [hidden, setHidden] = useState<Set<ColumnId>>(
    () => new Set(readPref<ColumnId[]>(COLUMN_PREF, OPTIONAL_COLUMNS.filter((c) => !c.defaultVisible).map((c) => c.id), isColumnList)),
  );
  const toggleColumn = useCallback((c: ColumnId) => {
    setHidden((prev) => {
      const next = new Set(prev);
      if (next.has(c)) next.delete(c);
      else next.add(c);
      writePref(COLUMN_PREF, Array.from(next));
      return next;
    });
  }, []);

  // --- selection (kept across pages, reset when the filter set changes) ---------------
  const [selected, setSelected] = useState<Map<string, ProfileSummary>>(new Map());
  const lastToggled = useRef<number | null>(null);
  const filterKey = JSON.stringify({ ...params, page: undefined, page_size: undefined, sort: undefined });
  useEffect(() => {
    setSelected(new Map());
    lastToggled.current = null;
  }, [filterKey]);

  const toggleRow = useCallback(
    (index: number, shift: boolean) => {
      setSelected((prev) => {
        const next = new Map(prev);
        const p = items[index];
        if (!p) return prev;
        if (shift && lastToggled.current !== null && lastToggled.current !== index) {
          const [a, b] = [Math.min(lastToggled.current, index), Math.max(lastToggled.current, index)];
          const select = !prev.has(p.id);
          for (let i = a; i <= b; i++) {
            const q = items[i];
            if (!q) continue;
            if (select) next.set(q.id, q);
            else next.delete(q.id);
          }
        } else if (next.has(p.id)) next.delete(p.id);
        else next.set(p.id, p);
        return next;
      });
      lastToggled.current = index;
    },
    [items],
  );

  const togglePage = useCallback(
    (sel: boolean) =>
      setSelected((prev) => {
        const next = new Map(prev);
        for (const p of items) {
          if (sel) next.set(p.id, p);
          else next.delete(p.id);
        }
        return next;
      }),
    [items],
  );

  const clearSelection = useCallback(() => setSelected(new Map()), []);

  // --- paging guard -----------------------------------------------------------------------
  const total = list.data?.total;
  useEffect(() => {
    if (total === undefined) return;
    const pages = Math.max(1, Math.ceil(total / filters.page_size));
    if (filters.page > pages) update({ page: pages });
  }, [total, filters.page, filters.page_size, update]);

  // --- row focus (j/k) and the quick panel ------------------------------------------------
  const [activeIndex, setActiveIndex] = useState(0);
  useEffect(() => setActiveIndex(0), [filterKey, filters.page]);
  const focusRow = useCallback((i: number) => {
    const row = document.querySelector<HTMLElement>(`.ptable tr[data-index="${i}"]`);
    row?.focus();
    row?.scrollIntoView({ block: "nearest" });
  }, []);

  const qs = search ? `?${search}` : "";
  const openPanel = useCallback(
    (pid: string, edit = false) => {
      const already = Boolean(routeId);
      navigate({ pathname: `/profiles/${pid}`, search: qs }, { state: { fromList: true, edit }, replace: already });
    },
    [navigate, qs, routeId],
  );
  const onOpenRow = useCallback(
    (pid: string, index: number) => {
      setActiveIndex(index);
      openPanel(pid);
    },
    [openPanel],
  );

  const closePanel = useCallback(() => {
    if (navState?.fromList && window.history.length > 1) navigate(-1);
    else navigate({ pathname: "/profiles", search: qs }, { replace: true });
  }, [navState?.fromList, navigate, qs]);

  const lastOpened = useRef<string | undefined>(undefined);
  useEffect(() => {
    if (routeId) lastOpened.current = routeId;
  }, [routeId]);
  const returnFocus = useCallback(() => {
    const prev = lastOpened.current;
    window.setTimeout(() => {
      // Do not steal focus from whatever the user opened meanwhile (palette, a dialog, a field).
      const active = document.activeElement;
      if (active && active !== document.body && !active.closest(".qp")) return;
      const row = prev ? document.querySelector<HTMLElement>(`.ptable tr[data-id="${prev}"]`) : null;
      if (row) row.focus();
      else document.getElementById("page-title")?.focus();
    }, 30);
  }, []);

  useHotkeys({
    j: () => {
      if (!items.length) return;
      const i = Math.min(items.length - 1, activeIndex + 1);
      setActiveIndex(i);
      focusRow(i);
    },
    k: () => {
      if (!items.length) return;
      const i = Math.max(0, activeIndex - 1);
      setActiveIndex(i);
      focusRow(i);
    },
    x: () => {
      if (!items[activeIndex]) return;
      toggleRow(activeIndex, false);
      focusRow(activeIndex);
    },
    Enter: (e) => {
      // Rows handle Enter themselves; this covers focus on the page body.
      if (e.target instanceof HTMLElement && e.target.closest("button, a, [role=tab], tr")) return;
      const p = items[activeIndex];
      if (p) onOpenRow(p.id, activeIndex);
    },
    Escape: () => {
      if (routeId) return; // the panel closes itself
      if (selected.size) clearSelection();
    },
  });

  const menuFor = useProfileMenu(openPanel);

  // After a bulk action: keep only the failed rows selected; close the panel
  // when its profile went to (or came back from) the trash.
  useEffect(() => {
    if (!outcome) return;
    if (outcome.okIds.length) {
      setSelected((prev) => {
        const next = new Map(prev);
        for (const okId of outcome.okIds) next.delete(okId);
        return next;
      });
    }
    if ((outcome.kind === "trash" || outcome.kind === "restore" || outcome.kind === "purge") && routeId && outcome.okIds.includes(routeId)) closePanel();
    // Only when a new outcome arrives.
  }, [outcome]);

  const counts = list.data?.state_counts;

  // --- empty states ---------------------------------------------------------------------
  const viewEmpty = filters.view !== "all" ? VIEW_EMPTY[filters.view] : undefined;
  const onlyView = viewEmpty && !filters.q && !filters.state && !filters.engine && !filters.group_id && !filters.ungrouped && !filters.platform && !filters.tag && !filters.assignee_id && !filters.target_os;
  const emptySlot = inTrash ? (
    <EmptyState icon={Trash2} title="Thùng rác trống" compact>
      Profile đưa vào thùng rác sẽ nằm ở đây cho tới khi được khôi phục.
    </EmptyState>
  ) : onlyView && viewEmpty ? (
    <EmptyState icon={viewEmpty.icon} title={viewEmpty.title} compact action={<Button onClick={clear}>Xem tất cả profile</Button>}>
      {viewEmpty.text}
    </EmptyState>
  ) : hasFilters ? (
    <EmptyState
      icon={SearchX}
      title="Không có profile khớp bộ lọc"
      action={
        <Button icon={FilterX} onClick={clear}>
          Xóa bộ lọc
        </Button>
      }
      compact
    >
      {filters.q ? (
        <>
          Không tìm thấy “<strong>{filters.q}</strong>”. Thử tên ngắn hơn, một tag, hoặc bỏ bớt bộ lọc.
        </>
      ) : (
        "Thử bỏ bớt bộ lọc để xem thêm profile."
      )}
    </EmptyState>
  ) : (
    <EmptyState
      icon={Inbox}
      title={isAdmin ? "Chưa có profile" : "Chưa có profile nào"}
      action={
        <Button variant="primary" icon={Plus} onClick={() => ui.setCreateOpen(true)}>
          Tạo profile đầu tiên
        </Button>
      }
      compact
    >
      {isAdmin
        ? "Chọn engine, gán proxy và người phụ trách. Mất khoảng một phút."
        : "Tạo profile riêng để sử dụng, hoặc chờ quản trị viên giao profile cho bạn."}
    </EmptyState>
  );

  const title = inTrash ? "Thùng rác" : filters.view !== "all" ? VIEW_LABEL[filters.view] : "Profiles";

  return (
    <>
      <PageHeader
        title={title}
        count={list.data?.total ?? null}
        countLabel="profile"
        actions={
          inTrash && (list.data?.total ?? 0) > 0 ? (
            <Button size="sm" variant="danger-ghost" icon={Trash2} onClick={() => setEmptyTrashOpen(true)}>
              Dọn thùng rác
            </Button>
          ) : undefined
        }
      />
      <div className={cx("page page--profiles", routeId && "has-panel", selected.size > 0 && "has-selection")}>
        {!inTrash && <StatStrip view={filters.view} onView={(v) => update({ view: v })} />}
        {inTrash && (
          <InlineAlert tone="info" live={false}>
            Profile trong thùng rác không hiện ở danh sách chính. Chọn rồi bấm <strong>Khôi phục</strong> để đưa lại.
          </InlineAlert>
        )}
        <section className="table-card" aria-label="Danh sách profile">
          <ProfileToolbar
            filters={filters}
            update={update}
            clear={clear}
            counts={counts}
            hidden={hidden}
            onToggleColumn={toggleColumn}
          />
          {list.isError && !list.data ? (
            <ErrorState error={list.error} onRetry={() => void list.refetch()} title="Không tải được danh sách profile" />
          ) : (
            <>
              {list.isError && list.data && (
                <ErrorState compact error={list.error} onRetry={() => void list.refetch()} title="Không làm mới được danh sách (đang hiện dữ liệu cũ)" />
              )}
              <ProfileTable
                items={items}
                loading={list.isPending}
                fetching={list.isFetching || list.isPlaceholderData}
                rowsWhileLoading={Math.min(filters.page_size, 14)}
                hidden={hidden}
                sort={filters.sort}
                onSort={(sort) => update({ sort })}
                selected={selected}
                onToggle={toggleRow}
                onTogglePage={togglePage}
                activeIndex={activeIndex}
                onActiveChange={setActiveIndex}
                openId={routeId}
                onOpen={onOpenRow}
                menuFor={menuFor}
                timeMode={ui.timeMode}
                emptySlot={emptySlot}
                inTrash={inTrash}
              />
              {list.isPending && <LoadingNote label="Đang tải danh sách profile…" />}
              <div className="table-card__footer">
                {selected.size > 0 && (
                  <span className="table-card__selected" aria-live="polite">
                    Đã chọn <strong className="num">{selected.size}</strong>
                  </span>
                )}
                <Pagination
                  page={filters.page}
                  pageSize={filters.page_size}
                  total={list.data?.total ?? 0}
                  onPage={(page) => update({ page })}
                  onPageSize={(page_size) => update({ page_size })}
                  label="profile"
                />
              </div>
            </>
          )}
        </section>
        <BulkBar selected={selected} isAdmin={isAdmin} inTrash={inTrash} onClear={clearSelection} />
        {routeId && (
          <QuickPanel
            key={routeId}
            id={routeId}
            onClose={closePanel}
            autoEditName={Boolean(navState?.edit)}
            menuFor={menuFor}
            inTrash={inTrash}
            onCloseFocus={returnFocus}
          />
        )}
      </div>
      <ConfirmDialog
        open={emptyTrashOpen}
        onOpenChange={setEmptyTrashOpen}
        title="Dọn sạch thùng rác?"
        confirmLabel="Xóa vĩnh viễn"
        danger
        onConfirm={async () => {
          const res = await emptyTrash.mutateAsync();
          if (res.skipped === 0) {
            toast.notify({ tone: "success", title: `Đã xóa vĩnh viễn ${formatNumber(res.purged)} profile` });
          } else {
            toast.notify({
              tone: res.purged > 0 ? "warning" : "danger",
              title: `Đã xóa ${formatNumber(res.purged)} profile, giữ lại ${formatNumber(res.skipped)} profile`,
              description: "Các profile giữ lại do đã có snapshot artifact bất biến hoặc đang có phiên chưa dừng.",
            });
          }
        }}
      >
        <p>
          Mọi profile đủ điều kiện trong thùng rác sẽ bị <strong>xóa vĩnh viễn</strong> khỏi cơ sở dữ liệu. Profile đã có dữ liệu phiên bất biến
          (snapshot artifact) sẽ tự động được bỏ qua.
        </p>
      </ConfirmDialog>
    </>
  );
}

/** Actions provider wraps the page so bulk results can update the selection. */
export function ProfilesPage() {
  const [outcome, setOutcome] = useState<BulkOutcome | null>(null);
  return (
    <ProfileActionsProvider onSettled={setOutcome}>
      <ProfilesInner outcome={outcome} />
    </ProfileActionsProvider>
  );
}
