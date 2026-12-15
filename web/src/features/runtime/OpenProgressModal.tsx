/* BitBrowser-style live browser launch progress dialog shown while opening a profile. */
import { Check, Minus, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import type { Uuid } from "../../api/types";
import { Button } from "../../components/Button";
import { cx } from "../../lib/cx";

export interface OpenModalTarget {
  id: Uuid;
  name: string;
  kind: "open" | "init_and_open";
  startedAt: number;
  runtimeState: string | null;
  queuedPosition: number | null;
  done: boolean;
  error: string | null;
}

interface DesktopOpenProgress {
  active?: boolean;
  pct?: number;
  step?: string;
  state?: "opening" | "ready" | "error";
  error?: string | null;
  logs?: string[];
  updated_at?: number;
}

export function OpenProgressModal({
  target,
  isDesktopClient,
  onMinimize,
  onDismiss,
}: {
  target: OpenModalTarget | null;
  isDesktopClient: boolean;
  onMinimize: () => void;
  onDismiss: () => void;
}) {
  const [desktopProg, setDesktopProg] = useState<DesktopOpenProgress | null>(null);
  const [creepPct, setCreepPct] = useState(0);
  const targetId = target?.id ?? null;
  const startedAt = target?.startedAt ?? 0;
  const done = target?.done ?? false;
  const error = target?.error ?? null;
  const dismissRef = useRef(onDismiss);
  dismissRef.current = onDismiss;

  // Reset local state whenever a new open attempt starts.
  useEffect(() => {
    setDesktopProg(null);
    setCreepPct(0);
  }, [targetId, startedAt]);

  // Poll desktop worker real launch stages every 350ms.
  useEffect(() => {
    if (!targetId || !isDesktopClient || done || error) return;
    let cancelled = false;
    const poll = async () => {
      try {
        const res = await fetch(`/__desktop/open-progress?profile_id=${encodeURIComponent(targetId)}`, {
          cache: "no-store",
        });
        if (!res.ok || cancelled) return;
        const data = (await res.json()) as DesktopOpenProgress;
        if (cancelled) return;
        if (data.active && typeof data.updated_at === "number" && data.updated_at * 1000 >= startedAt - 2000) {
          setDesktopProg(data);
        }
      } catch {
        // Ignore transient local polling errors.
      }
    };
    void poll();
    const timer = window.setInterval(() => void poll(), 350);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [targetId, startedAt, isDesktopClient, done, error]);

  // Gentle visual creep between milestones so the bar stays smooth, capped at 94% until ready.
  useEffect(() => {
    if (!targetId || done || error) return;
    const timer = window.setInterval(() => {
      setCreepPct((p) => (p >= 94 ? 94 : p + 1));
    }, 450);
    return () => window.clearInterval(timer);
  }, [targetId, startedAt, done, error]);

  const effectiveError = error ?? (desktopProg?.state === "error" ? desktopProg.error || "Không mở được trình duyệt." : null);
  const isDone = !effectiveError && (done || desktopProg?.state === "ready");

  // Auto-close smoothly once 100% is reached.
  useEffect(() => {
    if (!targetId || !isDone) return;
    const timer = window.setTimeout(() => dismissRef.current(), 500);
    return () => window.clearTimeout(timer);
  }, [targetId, isDone]);

  const displayPct = useMemo(() => {
    if (!target) return 0;
    if (isDone) return 100;
    let base = target.kind === "init_and_open" ? 12 : 10;
    if (target.queuedPosition !== null) base = Math.max(base, 22);
    if (target.runtimeState === "starting") base = Math.max(base, 45);
    if (typeof desktopProg?.pct === "number") base = Math.max(base, desktopProg.pct);
    return Math.min(94, Math.max(base, creepPct));
  }, [target, isDone, desktopProg?.pct, creepPct]);

  const logs = useMemo(() => {
    if (!target) return [] as string[];
    const list: string[] = [];
    const push = (line: string) => {
      if (line && list[list.length - 1] !== line) list.push(line);
    };
    if (target.kind === "init_and_open") {
      push("Đang khởi tạo fingerprint cho profile mới...");
    } else {
      push("Đang gửi yêu cầu mở trình duyệt...");
    }
    if (target.queuedPosition !== null) {
      push(`Đang chờ slot trống (vị trí ${target.queuedPosition})...`);
    }
    for (const line of desktopProg?.logs ?? []) {
      push(line);
    }
    if (desktopProg?.logs == null || desktopProg.logs.length === 0) {
      if (target.runtimeState === "starting") {
        push("Đang nạp dữ liệu phiên & khởi động trình duyệt...");
      }
    }
    if (isDone) {
      push("Trình duyệt đã mở sẵn sàng!");
    } else if (effectiveError) {
      push(effectiveError);
    }
    return list;
  }, [target, desktopProg?.logs, isDone, effectiveError]);

  if (!target) return null;

  const title = effectiveError ? "Không mở được trình duyệt" : isDone ? "Đã mở trình duyệt" : "Đang mở trình duyệt…";

  return (
    <div className="open-progress-backdrop" role="dialog" aria-modal="true" aria-label={title}>
      <div className="open-progress-card">
        <div className="open-progress-head">
          <div className="open-progress-title-wrap">
            <h3 className="open-progress-title">{title}</h3>
            <span className="open-progress-profile">{target.name}</span>
          </div>
          <div className="open-progress-ctrls">
            {!effectiveError && !isDone && (
              <button
                type="button"
                className="open-progress-ctrl"
                aria-label="Thu gọn tiến trình"
                title="Thu gọn"
                onClick={onMinimize}
              >
                <Minus size={15} aria-hidden />
              </button>
            )}
            <button
              type="button"
              className="open-progress-ctrl"
              aria-label="Đóng hộp thoại"
              title="Đóng"
              onClick={onDismiss}
            >
              <X size={15} aria-hidden />
            </button>
          </div>
        </div>

        <div className="open-progress-track" aria-valuenow={displayPct} aria-valuemin={0} aria-valuemax={100} role="progressbar">
          <div
            className={cx("open-progress-fill", isDone && "is-done", Boolean(effectiveError) && "is-error")}
            style={{ width: `${displayPct}%` }}
          />
          <span className="open-progress-pct">{displayPct}%</span>
        </div>

        <ul className="open-progress-logs">
          {logs.map((line, idx) => {
            const isLast = idx === logs.length - 1;
            const completed = isDone || !isLast;
            return (
              <li
                key={`${idx}-${line}`}
                className={cx(
                  "open-progress-log",
                  isLast && !isDone && !effectiveError && "is-active",
                  isLast && Boolean(effectiveError) && "is-error",
                )}
              >
                <span className="open-progress-log__dot" aria-hidden>
                  {completed ? <Check size={12} /> : <span className="dot dot--info dot--pulse" />}
                </span>
                <span>{line}</span>
              </li>
            );
          })}
        </ul>

        {effectiveError && (
          <div className="open-progress-foot">
            <Button size="sm" variant="secondary" onClick={onDismiss}>
              Đóng
            </Button>
          </div>
        )}
      </div>
    </div>
  );
}
