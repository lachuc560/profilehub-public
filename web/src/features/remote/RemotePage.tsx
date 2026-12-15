import {
  ArrowLeft,
  ArrowRight,
  ClipboardPaste,
  KeyRound,
  Maximize2,
  MonitorPlay,
  Plus,
  RefreshCw,
  RotateCw,
  ServerOff,
  Square,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useAccounts, useInjectCredential, useMyRuntimes } from "../../api/hooks";
import { errorMessage } from "../../api/client";
import { Badge } from "../../components/Badge";
import { Button } from "../../components/Button";
import { useToast } from "../../components/Toast";
import { cx } from "../../lib/cx";
import { formatNumber } from "../../lib/format";
import { useCurrentUser } from "../auth/CurrentUser";
import { useRuntimeAvailability } from "../runtime/MyRuntimes";
import { useRuntime } from "../runtime/RuntimeProvider";
import { PageHeader } from "../shell/AppShell";

interface RemoteTab {
  index: number;
  url: string;
  title: string;
}

type ConnState = "idle" | "connecting" | "connected" | "error" | "closed";

function modMask(e: { altKey: boolean; ctrlKey: boolean; metaKey: boolean; shiftKey: boolean }): number {
  return (e.altKey ? 1 : 0) | (e.ctrlKey ? 2 : 0) | (e.metaKey ? 4 : 0) | (e.shiftKey ? 8 : 0);
}

function mouseButton(btn: number): string {
  if (btn === 1) return "middle";
  if (btn === 2) return "right";
  return "left";
}

export function RemotePage() {
  const { runtimeId: paramRuntimeId } = useParams<{ runtimeId?: string }>();
  const navigate = useNavigate();
  const toast = useToast();
  const me = useCurrentUser().operator;
  const rt = useRuntime();
  const avail = useRuntimeAvailability();
  const mine = useMyRuntimes();
  const items = mine.data?.items ?? [];

  const liveItems = useMemo(
    () => items.filter((i) => i.runtime_id && (i.lifecycle_state === "running" || i.lifecycle_state === "starting")),
    [items],
  );

  const activeItem = useMemo(() => {
    if (paramRuntimeId) {
      const found = liveItems.find((i) => i.runtime_id === paramRuntimeId);
      if (found) return found;
    }
    return liveItems[0] ?? null;
  }, [liveItems, paramRuntimeId]);

  const activeRuntimeId = activeItem?.runtime_id ?? paramRuntimeId ?? null;
  const activeProfileId = activeItem?.id;
  const accountsQ = useAccounts(activeProfileId ?? "", Boolean(activeProfileId));
  const accounts = accountsQ.data ?? [];
  const inject = useInjectCredential();

  const [connState, setConnState] = useState<ConnState>("idle");
  const [connError, setConnError] = useState<string | null>(null);
  const [tabs, setTabs] = useState<RemoteTab[]>([]);
  const [activeTab, setActiveTab] = useState(0);
  const [urlInput, setUrlInput] = useState("about:blank");
  const [pasteText, setPasteText] = useState("");
  const [frameSrc, setFrameSrc] = useState<string | null>(null);
  const [reconnectSeq, setReconnectSeq] = useState(0);

  const wsRef = useRef<WebSocket | null>(null);
  const imgRef = useRef<HTMLImageElement | null>(null);
  const stageRef = useRef<HTMLDivElement | null>(null);
  const frameUrlRef = useRef<string | null>(null);
  const composingRef = useRef(false);
  const lastMoveAtRef = useRef(0);
  const toastRef = useRef(toast);
  toastRef.current = toast;

  useEffect(() => {
    if (!paramRuntimeId && liveItems[0]?.runtime_id) {
      navigate(`/remote/${liveItems[0].runtime_id}`, { replace: true });
    }
  }, [paramRuntimeId, liveItems, navigate]);

  useEffect(() => {
    return () => {
      if (frameUrlRef.current) {
        URL.revokeObjectURL(frameUrlRef.current);
        frameUrlRef.current = null;
      }
    };
  }, []);

  const sendMsg = useCallback((payload: Record<string, unknown>) => {
    const ws = wsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify(payload));
    }
  }, []);

  useEffect(() => {
    if (!activeRuntimeId || (activeItem && activeItem.lifecycle_state !== "running")) {
      setConnState("idle");
      return;
    }
    setConnState("connecting");
    setConnError(null);
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${proto}//${window.location.host}/api/v1/runtimes/${activeRuntimeId}/remote`);
    ws.binaryType = "blob";
    wsRef.current = ws;

    ws.onopen = () => {
      if (wsRef.current !== ws) return;
      setConnState("connected");
      setConnError(null);
    };

    ws.onmessage = (ev) => {
      if (wsRef.current !== ws) return;
      if (ev.data instanceof Blob) {
        const nextUrl = URL.createObjectURL(ev.data);
        const prev = frameUrlRef.current;
        frameUrlRef.current = nextUrl;
        setFrameSrc(nextUrl);
        if (prev) URL.revokeObjectURL(prev);
        return;
      }
      if (typeof ev.data === "string") {
        try {
          const msg = JSON.parse(ev.data) as {
            type?: string;
            tabs?: RemoteTab[];
            activeIndex?: number;
            message?: string;
          };
          if (msg.type === "tabs" && Array.isArray(msg.tabs)) {
            setTabs(msg.tabs);
            const idx = typeof msg.activeIndex === "number" ? msg.activeIndex : 0;
            setActiveTab(idx);
            const cur = msg.tabs[idx];
            if (cur) setUrlInput(cur.url);
          } else if (msg.type === "error") {
            setConnError(msg.message || "Lỗi kết nối trình duyệt.");
            toastRef.current.notify({ tone: "danger", title: msg.message || "Lỗi kết nối trình duyệt." });
          }
        } catch {
          // ignore malformed control JSON
        }
      }
    };

    ws.onerror = () => {
      if (wsRef.current !== ws) return;
      setConnState("error");
      setConnError("Mất kết nối WebSocket tới trình duyệt.");
    };

    ws.onclose = (ev) => {
      if (wsRef.current !== ws) return;
      wsRef.current = null;
      setConnState((prev) => (prev === "error" ? "error" : "closed"));
      if (ev.reason && ev.code >= 4000) {
        setConnError(`Kết nối đóng (${ev.reason})`);
      }
    };

    return () => {
      if (wsRef.current === ws) wsRef.current = null;
      ws.close();
    };
  }, [activeRuntimeId, activeItem?.lifecycle_state, reconnectSeq]);

  const toRemoteCoords = (e: React.MouseEvent<HTMLDivElement>) => {
    const el = imgRef.current;
    if (!el) return null;
    const rect = el.getBoundingClientRect();
    if (!rect.width || !rect.height) return null;
    const nw = el.naturalWidth || rect.width;
    const nh = el.naturalHeight || rect.height;
    const x = Math.max(0, Math.min(nw, ((e.clientX - rect.left) * nw) / rect.width));
    const y = Math.max(0, Math.min(nh, ((e.clientY - rect.top) * nh) / rect.height));
    return { x: Math.round(x), y: Math.round(y) };
  };

  const handleMouse = (event: "move" | "down" | "up", e: React.MouseEvent<HTMLDivElement>) => {
    if (event === "move") {
      const now = performance.now();
      if (now - lastMoveAtRef.current < 28) return;
      lastMoveAtRef.current = now;
    }
    const pt = toRemoteCoords(e);
    if (!pt) return;
    if (event === "down") stageRef.current?.focus();
    sendMsg({
      type: "mouse",
      event,
      x: pt.x,
      y: pt.y,
      button: mouseButton(e.button),
      buttons: e.buttons,
      clickCount: e.detail || 1,
      modifiers: modMask(e),
    });
  };

  const handleWheel = (e: React.WheelEvent<HTMLDivElement>) => {
    const pt = toRemoteCoords(e);
    if (!pt) return;
    sendMsg({
      type: "mouse",
      event: "wheel",
      x: pt.x,
      y: pt.y,
      deltaX: e.deltaX,
      deltaY: e.deltaY,
      modifiers: modMask(e),
    });
  };

  const handleKey = (event: "down" | "up", e: React.KeyboardEvent<HTMLDivElement>) => {
    if (composingRef.current || e.key === "Process") return;
    if (event === "down" && (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "v") {
      e.preventDefault();
      void navigator.clipboard
        ?.readText()
        .then((txt) => {
          if (txt) sendMsg({ type: "text", text: txt });
        })
        .catch(() => {});
      return;
    }
    if (["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Space", " ", "Tab", "Backspace"].includes(e.key)) {
      e.preventDefault();
    }
    if (event === "down" && e.key.length === 1 && e.key.charCodeAt(0) > 127 && !e.ctrlKey && !e.metaKey) {
      sendMsg({ type: "text", text: e.key });
      return;
    }
    sendMsg({
      type: "key",
      event,
      key: e.key,
      code: e.code,
      windowsVirtualKeyCode: e.keyCode || e.which || 0,
      modifiers: modMask(e),
    });
  };

  const handlePasteAction = () => {
    if (!pasteText) return;
    sendMsg({ type: "text", text: pasteText });
    setPasteText("");
    stageRef.current?.focus();
  };

  const handleInject = async (accountId: string, field: "login_id" | "password" | "totp") => {
    if (!activeRuntimeId) return;
    try {
      await inject.mutateAsync({ runtimeId: activeRuntimeId, accountId, field });
      toast.notify({ tone: "success", title: "Đã dán vào ô đang focus trên trình duyệt." });
      stageRef.current?.focus();
    } catch (err) {
      toast.notify({ tone: "danger", title: errorMessage(err) });
    }
  };

  if (liveItems.length === 0) {
    return (
      <>
        <PageHeader title="Điều khiển từ xa" />
        <div className="page page--narrow">
          <section className="placeholder" aria-labelledby="remote-empty-title">
            <div className="placeholder__art" aria-hidden>
              <span className="placeholder__screen">
                <ServerOff />
              </span>
            </div>
            <h2 className="placeholder__title" id="remote-empty-title">
              Chưa có trình duyệt nào đang mở
            </h2>
            <p className="placeholder__text">
              Mở một profile Chromium ở trang Profiles rồi bấm <strong>Xem trên web</strong> để điều khiển trực tiếp tại đây mà không cần
              mở cửa sổ riêng.
            </p>
            <div className="placeholder__status">
              <Badge tone={avail.online ? "success" : "warning"} dot>
                Máy chạy:{" "}
                {!avail.known
                  ? "…"
                  : avail.online
                    ? `${avail.workers !== null ? `${formatNumber(avail.workers)} trực tuyến` : "trực tuyến"} · ${avail.freeSlots === null ? "—" : formatNumber(avail.freeSlots)} slot trống`
                    : "chưa có máy nào trực tuyến"}
              </Badge>
              <Link to="/profiles" className="btn btn--primary btn--md">
                Về danh sách Profiles
              </Link>
            </div>
          </section>
        </div>
      </>
    );
  }

  return (
    <>
      <PageHeader title="Điều khiển từ xa" />

      <div className="remote-shell">
        <div className="remote-sessions" role="tablist" aria-label="Phiên đang chạy">
          <div className="inline-gap">
            {liveItems.map((it) => (
              <button
                key={it.id}
                type="button"
                role="tab"
                aria-selected={it.runtime_id === activeRuntimeId}
                className={cx("remote-session-pill", it.runtime_id === activeRuntimeId && "is-active")}
                onClick={() => navigate(`/remote/${it.runtime_id}`)}
              >
                <MonitorPlay className="inline-icon" aria-hidden />
                <span>{it.name}</span>
              </button>
            ))}
          </div>
          <div className="inline-gap">
            <Badge
              tone={connState === "connected" ? "success" : connState === "error" ? "danger" : "info"}
              dot
            >
              {connState === "connected"
                ? "Đang phát trực tiếp"
                : connState === "connecting"
                  ? "Đang kết nối…"
                  : connState === "error"
                    ? "Lỗi kết nối"
                    : activeItem?.lifecycle_state === "starting"
                      ? "Đang khởi động trình duyệt…"
                      : "Đã ngắt"}
            </Badge>
            <Button size="sm" variant="secondary" icon={RefreshCw} onClick={() => setReconnectSeq((n) => n + 1)}>
              Kết nối lại
            </Button>
            <Button
              size="sm"
              variant="secondary"
              icon={Maximize2}
              onClick={() => void stageRef.current?.requestFullscreen?.()}
            >
              Toàn màn hình
            </Button>
            {activeItem && (
              <Button
                size="sm"
                variant="danger"
                icon={Square}
                loading={rt.busy.has(activeItem.id)}
                onClick={() => {
                  rt.close({
                    id: activeItem.id,
                    name: activeItem.name,
                    holder: { id: me.id, name: me.name },
                    queued: false,
                  });
                  navigate("/profiles");
                }}
              >
                Đóng & lưu
              </Button>
            )}
          </div>
        </div>

        <div className="remote-chrome">
          <div className="remote-tabs">
            {tabs.map((t) => (
              <div key={t.index} className={cx("remote-tab", t.index === activeTab && "is-active")}>
                <button
                  type="button"
                  className="remote-tab__btn"
                  title={t.url}
                  onClick={() => sendMsg({ type: "tab_action", action: "switch", index: t.index })}
                >
                  {t.title || "New Tab"}
                </button>
                <button
                  type="button"
                  className="remote-tab__close"
                  aria-label={`Đóng tab ${t.title}`}
                  onClick={() => sendMsg({ type: "tab_action", action: "close", index: t.index })}
                >
                  <X />
                </button>
              </div>
            ))}
            <button
              type="button"
              className="remote-tab__new"
              aria-label="Mở tab mới"
              onClick={() => sendMsg({ type: "tab_action", action: "new" })}
            >
              <Plus />
            </button>
          </div>

          <div className="remote-bar">
            <div className="inline-gap">
              <Button size="sm" variant="ghost" icon={ArrowLeft} aria-label="Quay lại" onClick={() => sendMsg({ type: "nav_action", action: "back" })} />
              <Button size="sm" variant="ghost" icon={ArrowRight} aria-label="Tiến tới" onClick={() => sendMsg({ type: "nav_action", action: "forward" })} />
              <Button size="sm" variant="ghost" icon={RotateCw} aria-label="Tải lại" onClick={() => sendMsg({ type: "nav_action", action: "reload" })} />
            </div>
            <form
              className="remote-url-form"
              onSubmit={(e) => {
                e.preventDefault();
                sendMsg({ type: "navigate", url: urlInput });
                stageRef.current?.focus();
              }}
            >
              <input
                type="text"
                className="input remote-url-input"
                aria-label="Địa chỉ web"
                value={urlInput}
                onChange={(e) => setUrlInput(e.target.value)}
                placeholder="https://facebook.com"
              />
              <Button size="sm" variant="secondary" type="submit">
                Đi tới
              </Button>
            </form>
            <div className="remote-tools">
              <input
                type="text"
                className="input remote-paste-input"
                aria-label="Dán văn bản vào trình duyệt"
                value={pasteText}
                onChange={(e) => setPasteText(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    handlePasteAction();
                  }
                }}
                placeholder="Gõ / dán chữ vào ô đang focus…"
              />
              <Button size="sm" variant="secondary" icon={ClipboardPaste} onClick={handlePasteAction}>
                Dán
              </Button>
              {accounts.map((acc) => (
                <span key={acc.id} className="inline-gap">
                  <KeyRound className="inline-icon muted" aria-hidden />
                  <span className="small muted">{acc.platform}:</span>
                  {acc.login_id && (
                    <Button size="sm" variant="ghost" disabled={inject.isPending} onClick={() => void handleInject(acc.id, "login_id")}>
                      ID
                    </Button>
                  )}
                  {acc.has_password && (
                    <Button size="sm" variant="ghost" disabled={inject.isPending} onClick={() => void handleInject(acc.id, "password")}>
                      Pass
                    </Button>
                  )}
                  {acc.has_totp && (
                    <Button size="sm" variant="ghost" disabled={inject.isPending} onClick={() => void handleInject(acc.id, "totp")}>
                      2FA
                    </Button>
                  )}
                </span>
              ))}
            </div>
          </div>
        </div>

        {connError && <div className="remote-alert">{connError}</div>}

        <div
          ref={stageRef}
          tabIndex={0}
          className="remote-stage"
          aria-label="Màn hình trình duyệt từ xa"
          onMouseMove={(e) => handleMouse("move", e)}
          onMouseDown={(e) => handleMouse("down", e)}
          onMouseUp={(e) => handleMouse("up", e)}
          onWheel={handleWheel}
          onContextMenu={(e) => e.preventDefault()}
          onKeyDown={(e) => handleKey("down", e)}
          onKeyUp={(e) => handleKey("up", e)}
          onCompositionStart={() => {
            composingRef.current = true;
          }}
          onCompositionEnd={(e) => {
            composingRef.current = false;
            if (e.data) sendMsg({ type: "text", text: e.data });
          }}
        >
          {frameSrc ? (
            <img ref={imgRef} src={frameSrc} alt="Màn hình trình duyệt" className="remote-frame" draggable={false} />
          ) : (
            <div className="remote-waiting muted">
              {activeItem?.lifecycle_state === "starting"
                ? "Đang khởi động trình duyệt & kiểm tra proxy…"
                : "Đang chờ khung hình đầu tiên từ trình duyệt…"}
            </div>
          )}
        </div>
      </div>
    </>
  );
}
