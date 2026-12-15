import { CircleAlert, CircleCheck, Info, TriangleAlert, X } from "lucide-react";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { cx } from "../lib/cx";

type ToastTone = "success" | "info" | "warning" | "danger";

interface ToastAction {
  label: string;
  onClick: () => void;
}

interface ToastItem {
  id: number;
  tone: ToastTone;
  title: string;
  description?: string;
  action?: ToastAction;
  /** A later toast with the same key replaces this one (progress → outcome). */
  key?: string;
}

interface ToastApi {
  notify: (t: Omit<ToastItem, "id">) => void;
}

const ToastContext = createContext<ToastApi | null>(null);

export function useToast(): ToastApi {
  const ctx = useContext(ToastContext);
  if (!ctx) throw new Error("useToast outside ToastProvider");
  return ctx;
}

const ICONS = { success: CircleCheck, info: Info, warning: TriangleAlert, danger: CircleAlert } as const;

function ToastView({ item, onClose }: { item: ToastItem; onClose: () => void }) {
  const [paused, setPaused] = useState(false);
  const remaining = useRef(item.action ? 12_000 : 6000);
  const started = useRef(Date.now());
  useEffect(() => {
    if (paused) return;
    started.current = Date.now();
    const t = window.setTimeout(onClose, remaining.current);
    return () => {
      window.clearTimeout(t);
      remaining.current -= Date.now() - started.current;
    };
  }, [paused, onClose]);
  const Icon = ICONS[item.tone];
  return (
    <div
      className={cx("toast", `toast--${item.tone}`)}
      onMouseEnter={() => setPaused(true)}
      onMouseLeave={() => setPaused(false)}
      onFocus={() => setPaused(true)}
      onBlur={() => setPaused(false)}
    >
      <Icon className="toast__icon" aria-hidden />
      <div className="toast__body">
        <p className="toast__title">{item.title}</p>
        {item.description && <p className="toast__desc">{item.description}</p>}
      </div>
      {item.action && (
        <button
          type="button"
          className="toast__action"
          onClick={() => {
            item.action?.onClick();
            onClose();
          }}
        >
          {item.action.label}
        </button>
      )}
      <button type="button" className="toast__close" aria-label="Đóng thông báo" onClick={onClose}>
        <X aria-hidden />
      </button>
    </div>
  );
}

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const seq = useRef(0);
  const notify = useCallback((t: Omit<ToastItem, "id">) => {
    seq.current += 1;
    const id = seq.current;
    setItems((prev) => {
      const rest = t.key ? prev.filter((x) => x.key !== t.key) : prev;
      return [...rest.slice(-3), { ...t, id }];
    });
  }, []);
  const close = useCallback((id: number) => setItems((prev) => prev.filter((x) => x.id !== id)), []);
  const api = useMemo(() => ({ notify }), [notify]);
  return (
    <ToastContext.Provider value={api}>
      {children}
      <div className="toast-region" role="status" aria-live="polite" aria-relevant="additions">
        {items.map((item) => (
          <ToastView key={item.id} item={item} onClose={() => close(item.id)} />
        ))}
      </div>
    </ToastContext.Provider>
  );
}
