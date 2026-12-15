import { CircleAlert, CircleCheck, Info, RefreshCw, TriangleAlert, type LucideIcon } from "lucide-react";
import { useState, type ReactNode } from "react";
import { actionHint, isApiError } from "../api/client";
import { cx } from "../lib/cx";
import { useSlowFlag } from "../lib/hooks";
import { Button } from "./Button";

export function Skeleton({ width, height = 12, className }: { width?: number | string; height?: number; className?: string }) {
  return <span className={cx("skeleton", className)} style={{ width, height }} aria-hidden />;
}

/** Loading region: announced politely; after 15 s says it is slow. */
export function LoadingNote({ label = "Đang tải…", active = true }: { label?: string; active?: boolean }) {
  const slow = useSlowFlag(active);
  return (
    <p className="loading-note" role="status">
      <span className={slow ? "" : "sr-only"}>{slow ? "Đang tải lâu hơn bình thường. Máy chủ vẫn đang xử lý…" : label}</span>
    </p>
  );
}

export function LoadingBlock({ lines = 4, label }: { lines?: number; label?: string }) {
  return (
    <div className="loading-block" aria-busy="true">
      {Array.from({ length: lines }, (_, i) => (
        <Skeleton key={i} width={`${90 - ((i * 17) % 40)}%`} height={14} />
      ))}
      <LoadingNote label={label} />
    </div>
  );
}

export function EmptyState({
  icon: Icon,
  title,
  children,
  action,
  compact,
}: {
  icon: LucideIcon;
  title: ReactNode;
  children?: ReactNode;
  action?: ReactNode;
  compact?: boolean;
}) {
  return (
    <div className={cx("empty", compact && "empty--compact")}>
      <span className="empty__icon" aria-hidden>
        <Icon />
      </span>
      <h3 className="empty__title">{title}</h3>
      {children && <div className="empty__text">{children}</div>}
      {action && <div className="empty__action">{action}</div>}
    </div>
  );
}

/**
 * Section-level error: what happened (API message), what to do (action
 * hint), and a retry. After 3 failed retries it points to an admin with the
 * error code to quote.
 */
export function ErrorState({
  error,
  onRetry,
  title = "Không tải được dữ liệu",
  compact,
}: {
  error: unknown;
  onRetry?: () => void;
  title?: ReactNode;
  compact?: boolean;
}) {
  const [tries, setTries] = useState(0);
  const message = isApiError(error) ? error.message : "Đã xảy ra lỗi không xác định.";
  const hint = isApiError(error) ? actionHint(error.action) : null;
  const code = isApiError(error) ? error.code : "unknown";
  return (
    <div className={cx("error-state", compact && "error-state--compact")} role="alert">
      <span className="error-state__icon" aria-hidden>
        <CircleAlert />
      </span>
      <div className="error-state__body">
        <h3 className="error-state__title">{title}</h3>
        <p className="error-state__msg">{message}</p>
        {hint && <p className="error-state__hint">Gợi ý: {hint}.</p>}
        {tries >= 3 && (
          <p className="error-state__hint">
            Đã thử lại {tries} lần. Liên hệ quản trị và gửi mã lỗi <code className="mono">{code}</code>.
          </p>
        )}
        {onRetry && (
          <div className="error-state__actions">
            <Button
              size="sm"
              icon={RefreshCw}
              onClick={() => {
                setTries((t) => t + 1);
                onRetry();
              }}
            >
              Thử lại
            </Button>
          </div>
        )}
      </div>
    </div>
  );
}

const ALERT_ICON: Record<"info" | "warning" | "danger" | "success", LucideIcon> = {
  info: Info,
  warning: TriangleAlert,
  danger: CircleAlert,
  success: CircleCheck,
};

export function InlineAlert({
  tone = "info",
  title,
  children,
  className,
  live = true,
}: {
  tone?: "info" | "warning" | "danger" | "success";
  title?: ReactNode;
  children?: ReactNode;
  className?: string;
  live?: boolean;
}) {
  const Icon = ALERT_ICON[tone];
  const role = live ? (tone === "danger" ? "alert" : "status") : undefined;
  return (
    <div className={cx("alert", `alert--${tone}`, className)} role={role}>
      <Icon className="alert__icon" aria-hidden />
      <div className="alert__body">
        {title && <p className="alert__title">{title}</p>}
        {children && <div className="alert__text">{children}</div>}
      </div>
    </div>
  );
}

/** Form-level API error with the action hint. */
export function ApiErrorAlert({ error, title = "Không lưu được" }: { error: unknown; title?: string }) {
  if (!error) return null;
  const message = isApiError(error) ? error.message : "Đã xảy ra lỗi không xác định.";
  const hint = isApiError(error) ? actionHint(error.action) : null;
  return (
    <InlineAlert tone="danger" title={title}>
      {message}
      {hint && <span className="alert__hint"> Gợi ý: {hint}.</span>}
    </InlineAlert>
  );
}
