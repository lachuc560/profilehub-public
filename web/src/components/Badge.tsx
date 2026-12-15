import type { LucideIcon } from "lucide-react";
import type { ReactNode } from "react";
import type { AuditResult, LifecycleState, PendingOperation, Readiness } from "../api/types";
import { cx } from "../lib/cx";
import { readinessInfo, resultInfo, stateInfo, type Tone } from "../lib/labels";

export function Badge({
  tone = "neutral",
  icon: Icon,
  children,
  title,
  className,
  dot,
}: {
  tone?: Tone;
  icon?: LucideIcon;
  children: ReactNode;
  title?: string;
  className?: string;
  dot?: boolean;
}) {
  return (
    <span className={cx("badge", `badge--${tone}`, className)} title={title}>
      {dot && <span className="badge__dot" aria-hidden />}
      {Icon && <Icon className="badge__icon" aria-hidden />}
      <span className="badge__label">{children}</span>
    </span>
  );
}

/** Lifecycle status pill: icon + label + tone (never color alone). */
export function StateBadge({ state, pending, title }: { state: LifecycleState; pending: PendingOperation | null; title?: string }) {
  const info = stateInfo(state, pending);
  return (
    <Badge tone={info.tone} icon={info.icon} title={title ?? info.description} className="badge--pill">
      {info.label}
    </Badge>
  );
}

export function ReadinessBadge({ readiness }: { readiness: Readiness }) {
  const info = readinessInfo(readiness);
  return (
    <Badge tone={info.tone} icon={info.icon} title={info.description} className="badge--compact">
      {info.label}
    </Badge>
  );
}

export function ResultBadge({ result }: { result: AuditResult }) {
  const info = resultInfo(result);
  return (
    <Badge tone={info.tone} icon={info.icon} className="badge--compact">
      {info.label}
    </Badge>
  );
}

export const FIXTURE_TITLE = "Dữ liệu mẫu (fixture): trạng thái không đến từ runtime thật";

export function FixtureBadge() {
  return (
    <span className="badge badge--fixture" title={FIXTURE_TITLE}>
      <span className="badge__label">Mẫu</span>
      <span className="sr-only"> (dữ liệu mẫu, trạng thái không thật)</span>
    </span>
  );
}

export function Tag({ children, className }: { children: ReactNode; className?: string }) {
  return <span className={cx("tag", className)}>{children}</span>;
}
