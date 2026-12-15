/*
 * "Profile tôi đang mở" (top of the sidebar system card, whose next row is
 * the system's free slots): my live and queued profiles from
 * GET /runtimes/mine (polled every 5 s) and my quota (used/limit). A name
 * opens the quick panel; the icon button closes or cancels the wait. All
 * numbers come from the API.
 */
import { PlayCircle, Square, X } from "lucide-react";
import { useState } from "react";
import { useLocation, useMatch, useNavigate } from "react-router-dom";
import { useMeta, useMyRuntimes, useProfileRuntime } from "../../api/hooks";
import type { MyRuntimeItem } from "../../api/types";
import { IconButton } from "../../components/Button";
import { Tip } from "../../components/Tooltip";
import { cx } from "../../lib/cx";
import { formatNumber } from "../../lib/format";
import { AUTO_CLOSE_DETAIL, AUTO_CLOSE_HINT, RUN_CLOSING, stateInfo, type Tone } from "../../lib/labels";
import { useUi } from "../../lib/ui";
import { useCurrentUser } from "../auth/CurrentUser";
import { isProfilesPath } from "../profiles/filters";
import { useRuntime } from "./RuntimeProvider";

const MAX_SHOWN = 5;

/** Workers online and free slots: /runtimes/mine when loaded (fresh), else /meta. */
export function useRuntimeAvailability(): { known: boolean; online: boolean; workers: number | null; freeSlots: number | null } {
  const meta = useMeta();
  const mine = useMyRuntimes((d) => ({ workers: d.workers_online, free: d.free_slots }));
  if (mine.data) return { known: true, online: mine.data.workers > 0, workers: mine.data.workers, freeSlots: mine.data.free };
  if (meta.data) return { known: true, online: meta.data.runtime_available, workers: null, freeSlots: meta.data.free_slots };
  return { known: false, online: false, workers: null, freeSlots: null };
}

/** Open a profile's quick panel from anywhere (same route the list uses). */
export function useSelectProfile() {
  const navigate = useNavigate();
  const location = useLocation();
  return (id: string) => {
    const onProfiles = isProfilesPath(location.pathname);
    navigate(
      { pathname: `/profiles/${id}`, search: onProfiles ? location.search : "" },
      { state: { fromList: onProfiles }, replace: location.pathname.startsWith("/profiles/") },
    );
  };
}

function itemStatus(
  item: MyRuntimeItem,
  closing: boolean,
  position: number | null,
  workersOnline: number | null,
): { text: string; tone: Tone; busy?: boolean } {
  if (item.runtime_id === null) {
    if (workersOnline === 0) return { text: "Chờ App Desktop", tone: "warning" };
    return { text: position ? `Chờ slot · vị trí ${position}` : "Chờ slot", tone: "neutral" };
  }
  if (closing || item.lifecycle_state === "closing") return { text: RUN_CLOSING, tone: "info", busy: true };
  if (item.lifecycle_state === "starting") return { text: "Đang mở…", tone: "info", busy: true };
  if (item.lifecycle_state === "running") return { text: "Đang dùng", tone: "success" };
  const info = stateInfo(item.lifecycle_state, null);
  return { text: info.label, tone: info.tone };
}

function Item({
  item,
  active,
  workersOnline,
  onSelect,
}: {
  item: MyRuntimeItem;
  active: boolean;
  workersOnline: number | null;
  onSelect: (id: string) => void;
}) {
  const rt = useRuntime();
  const me = useCurrentUser().operator;
  const queued = item.runtime_id === null;
  const position = useProfileRuntime(item.id, { poll: true, enabled: queued }).data?.queued?.position ?? null;
  const closing = rt.closing.has(item.id);
  const st = itemStatus(item, closing, queued ? position : null, workersOnline);
  const busy = rt.busy.has(item.id);
  const canClose = !queued && !closing && (item.lifecycle_state === "starting" || item.lifecycle_state === "running");
  return (
    <li className={cx("myrt__item", active && "is-active")}>
      <button type="button" className="myrt__main" onClick={() => onSelect(item.id)} title={`${item.name} — ${st.text}`}>
        <span className={cx("dot", `dot--${st.tone}`, st.busy && "dot--pulse")} aria-hidden />
        <span className="myrt__name">{item.name}</span>
        <span className={cx("myrt__state", `myrt__state--${st.tone}`)}>{st.text}</span>
      </button>
      {queued ? (
        <IconButton
          size="sm"
          className="myrt__act"
          label={`Hủy chờ ${item.name}`}
          icon={X}
          disabled={busy}
          onClick={() => rt.close({ id: item.id, name: item.name, holder: null, queued: true })}
        />
      ) : canClose ? (
        <span className="inline-gap">
          <IconButton
            size="sm"
            className="myrt__act"
            label={`Đóng ${item.name}`}
            icon={Square}
            disabled={busy}
            // Mine by definition (GET /runtimes/mine): I am the holder, so no confirm step.
            onClick={() => rt.close({ id: item.id, name: item.name, holder: { id: me.id, name: me.name }, queued: false })}
          />
        </span>
      ) : (
        <span className="myrt__act-spacer" aria-hidden />
      )}
    </li>
  );
}

export function MyRuntimesSection() {
  const mine = useMyRuntimes();
  const rt = useRuntime();
  const select = useSelectProfile();
  const openId = useMatch("/profiles/:id")?.params.id;
  const d = mine.data;
  const [expanded, setExpanded] = useState(false);
  const items = d?.items ?? [];
  const q = d?.quota;
  const full = q ? q.used >= q.limit : false;
  const visibleItems = expanded ? items : items.slice(0, MAX_SHOWN);

  return (
    <section className="myrt" aria-labelledby="myrt-title">
      <div className="myrt__head">
        <h2 className="myrt__title" id="myrt-title">
          Profile tôi đang mở
        </h2>
        {q && (
          <Tip
            content={`Đang dùng ${formatNumber(q.used)}/${formatNumber(q.limit)} lượt mở cùng lúc: ${formatNumber(q.live)} đang mở, ${formatNumber(q.queued)} đang chờ slot`}
          >
            <span className={cx("myrt__quota num", full && "is-full")} tabIndex={0}>
              {formatNumber(q.used)}/{formatNumber(q.limit)}
            </span>
          </Tip>
        )}
      </div>
      {mine.isError && !d ? (
        <p className="myrt__empty text-danger">Không tải được danh sách. Đang thử lại…</p>
      ) : !d ? (
        <p className="myrt__empty">Đang tải…</p>
      ) : items.length === 0 ? (
        <p className="myrt__empty">Chưa mở profile nào.</p>
      ) : (
        <ul className="myrt__list" style={expanded ? { maxHeight: "260px", overflowY: "auto" } : undefined}>
          {visibleItems.map((i) => (
            <Item key={i.id} item={i} active={openId === i.id} workersOnline={d?.workers_online ?? null} onSelect={select} />
          ))}
          {items.length > MAX_SHOWN && (
            <li className="myrt__more">
              <button
                type="button"
                onClick={() => setExpanded((v) => !v)}
                style={{
                  background: "none",
                  border: 0,
                  padding: 0,
                  color: "inherit",
                  font: "inherit",
                  cursor: "pointer",
                  textDecoration: "underline",
                }}
              >
                {expanded ? "Thu gọn" : `+${formatNumber(items.length - MAX_SHOWN)} profile khác · Xem tất cả`}
              </button>
            </li>
          )}
        </ul>
      )}
      {q && q.live > 0 && (
        <Tip content={rt.heartbeatFailed ? "Không gửi được tín hiệu hoạt động tới máy chủ. Kiểm tra kết nối." : AUTO_CLOSE_DETAIL}>
          <p className={cx("myrt__hint", rt.heartbeatFailed && "is-warning")} tabIndex={0}>
            {rt.heartbeatFailed ? "Chưa gửi được tín hiệu hoạt động: có thể tự đóng sau 30 phút" : AUTO_CLOSE_HINT}
          </p>
        </Tip>
      )}
    </section>
  );
}

/** Collapsed sidebar: count of my live + queued profiles; click expands the sidebar. */
export function MyRuntimesRail() {
  const mine = useMyRuntimes();
  const avail = useRuntimeAvailability();
  const { setSidebarCollapsed } = useUi();
  const d = mine.data;
  const n = d?.items.length ?? 0;
  const label = d
    ? `Profile tôi đang mở: ${formatNumber(n)} (${formatNumber(d.quota.used)}/${formatNumber(d.quota.limit)}) · Slot trống: ${avail.freeSlots === null ? "—" : formatNumber(avail.freeSlots)}`
    : "Profile tôi đang mở";
  return (
    <Tip content={label} side="right">
      <button type="button" className="myrt-rail" aria-label={`${label}. Mở rộng thanh bên`} onClick={() => setSidebarCollapsed(false)}>
        <PlayCircle aria-hidden />
        {n > 0 && <span className="myrt-rail__count num">{formatNumber(n)}</span>}
      </button>
    </Tip>
  );
}
