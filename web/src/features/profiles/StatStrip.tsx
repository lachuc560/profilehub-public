import { AlertTriangle, Layers, PlayCircle, WifiOff, type LucideIcon } from "lucide-react";
import { useProfilesOverview } from "../../api/hooks";
import type { ProfileView } from "../../api/types";
import { cx } from "../../lib/cx";
import { formatNumber } from "../../lib/format";
import { VIEW_HINT } from "../../lib/labels";

const TILES: { view: ProfileView; label: string; icon: LucideIcon; tone: "neutral" | "info" | "danger" | "warning" }[] = [
  { view: "all", label: "Tổng", icon: Layers, tone: "neutral" },
  { view: "running", label: "Đang chạy", icon: PlayCircle, tone: "info" },
  { view: "attention", label: "Cần xử lý", icon: AlertTriangle, tone: "danger" },
  { view: "no_proxy", label: "Chưa có proxy", icon: WifiOff, tone: "warning" },
];

/** Compact, clickable totals (same numbers as the sidebar). Clicking sets the view. */
export function StatStrip({ view, onView }: { view: ProfileView; onView: (v: ProfileView) => void }) {
  const overview = useProfilesOverview();
  const v = overview.data?.views;
  return (
    <div className="stat-strip stat-strip--compact" role="group" aria-label="Tổng quan profile">
      {TILES.map((t) => {
        const active = view === t.view;
        const n = v?.[t.view];
        return (
          <button
            key={t.view}
            type="button"
            className={cx("stat-tile", `stat-tile--${t.tone}`, active && "is-active")}
            aria-pressed={active}
            title={VIEW_HINT[t.view]}
            onClick={() => onView(active && t.view !== "all" ? "all" : t.view)}
          >
            <span className="stat-tile__icon" aria-hidden>
              <t.icon />
            </span>
            <span className="stat-tile__text">
              <span className="stat-tile__value num">{n === undefined ? "—" : formatNumber(n)}</span>
              <span className="stat-tile__label">{t.label}</span>
            </span>
          </button>
        );
      })}
    </div>
  );
}
