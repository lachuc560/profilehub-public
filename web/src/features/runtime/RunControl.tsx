/* The open/close button for one profile (row: sm, quick panel: md) and its one-line note. */
import { LoaderCircle, Play, Square, X } from "lucide-react";
import { Avatar } from "../../components/Avatar";
import { Button, DisabledAction, type ButtonSize } from "../../components/Button";
import { LazyTip, Tip } from "../../components/Tooltip";
import { cx } from "../../lib/cx";
import { RUN_CLOSING, RUN_QUEUED_BY_OTHER } from "../../lib/labels";
import { useRuntime } from "./RuntimeProvider";
import type { RunNote, RunState } from "./runState";

export function RunControl({ p, run, size = "sm" }: { p: { id: string; name: string }; run: RunState; size?: ButtonSize }) {
  const rt = useRuntime();
  const busy = rt.busy.has(p.id);
  const panel = size === "md";

  switch (run.kind) {
    case "none":
      return null;
    case "open": {
      const btn = (
        <Button
          size={size}
          variant={panel ? "primary" : "secondary"}
          icon={Play}
          loading={busy}
          aria-label={`Mở ${p.name}`}
          onClick={() => void rt.open({ id: p.id, name: p.name })}
        >
          Mở
        </Button>
      );
      return run.hint ? <Tip content={run.hint}>{btn}</Tip> : btn;
    }
    case "blocked":
      return <DisabledAction label="Mở" icon={Play} reason={run.reason} size={size} />;
    case "queued_other":
      return <DisabledAction label="Mở" icon={Play} reason={RUN_QUEUED_BY_OTHER} size={size} />;
    case "queued":
      return (
        <Button
          size={size}
          variant="secondary"
          icon={X}
          loading={busy}
          aria-label={`Hủy chờ mở ${p.name}`}
          onClick={() => rt.close({ id: p.id, name: p.name, holder: null, queued: true })}
        >
          Hủy chờ
        </Button>
      );
    case "live":
      if (run.closing) {
        // Rows: the busy "Đóng" (the status cell says "Đang lưu và đóng…"); the panel has room for the words.
        if (!panel) {
          return (
            <Button size="sm" variant="secondary" icon={Square} loading title={RUN_CLOSING} aria-label={`${RUN_CLOSING} ${p.name}`}>
              Đóng
            </Button>
          );
        }
        return (
          <span className="run-pending" role="status">
            <LoaderCircle className="run-pending__icon spin" aria-hidden />
            {RUN_CLOSING}
          </span>
        );
      }
      if (run.canClose) {
        return (
          <span className={panel ? "inline-gap" : "row-run-actions"}>
            <span className="run-live-pill" role="status">
              <span className="dot dot--success dot--pulse" aria-hidden />
              {run.phase === "starting" ? "Đang mở…" : "Đang mở"}
            </span>
            <Button
              size={size}
              variant="secondary"
              icon={Square}
              loading={busy}
              aria-label={run.mine ? `Đóng ${p.name}` : `Đóng phiên của ${run.holder?.name ?? "người khác"} trên ${p.name}`}
              onClick={() => rt.close({ id: p.id, name: p.name, holder: run.holder, queued: false })}
            >
              {run.mine ? "Đóng" : "Đóng…"}
            </Button>
          </span>
        );
      }
      if (!run.holder) return null;
      if (panel) {
        return (
          <span className="run-holder run-holder--md">
            <Avatar name={run.holder.name} size="xs" />
            Đang mở bởi {run.holder.name}
          </span>
        );
      }
      return (
        <LazyTip content={`Đang mở bởi ${run.holder.name}`}>
          <span className="run-holder" tabIndex={0} role="img" aria-label={`Đang mở bởi ${run.holder.name}`}>
            <Avatar name={run.holder.name} size="xs" />
          </span>
        </LazyTip>
      );
  }
}

export function RunNoteText({ note, className }: { note: RunNote; className?: string }) {
  return (
    <span className={cx("run-note", `run-note--${note.tone}`, className)} title={note.text}>
      {note.busy && <LoaderCircle className="run-note__icon spin" aria-hidden />}
      {note.text}
    </span>
  );
}
