/*
 * Open / close for the whole app (M2). One place calls the API, shows the
 * progress toast, then follows GET /profiles/{id}/runtime every 2 s until the
 * outcome is known ("Đã mở", "Đang chờ slot", "Đã lưu và đóng", "cần khôi
 * phục"). Nothing is shown as done before the API says so.
 *
 * Also sends the holder heartbeat (POST /runtimes/heartbeat) every 60 s while
 * this tab is visible and I have a live runtime, and once when the tab comes
 * back: the backend closes a live runtime after 30 min without one.
 */
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { errorMessage, isApiError, isAuthLoss } from "../../api/client";
import { runtimeApi, useCloseProfile, useMyRuntimes, useOpenProfile, useProfileRuntime } from "../../api/hooks";
import type { NamedRef, RuntimeStatus, Uuid } from "../../api/types";
import { ConfirmDialog } from "../../components/Dialog";
import { useToast } from "../../components/Toast";
import { stateInfo } from "../../lib/labels";
import { useCurrentUser } from "../auth/CurrentUser";
import { useDesktopClient } from "../shell/useDesktopClient";
import { OpenProgressModal, type OpenModalTarget } from "./OpenProgressModal";

const HEARTBEAT_MS = 60_000;

export interface RunTarget {
  id: Uuid;
  name: string;
}

export interface CloseTarget extends RunTarget {
  /** Live runtime holder (null: unknown). Ignored for a queued open. */
  holder: NamedRef | null;
  /** True when this cancels my waiting open instead of closing a runtime. */
  queued: boolean;
}

export type OpenOutcome =
  | { kind: "placed" }
  | { kind: "queued"; position: number }
  | { kind: "not_placed" }
  | { kind: "refused"; code: string; message: string; authLoss: boolean };

interface Watch {
  /** Unique per watch: React key, and only this watch's exit removes it. */
  seq: number;
  kind: "open" | "close" | "init_and_open";
  /** init_and_open: when the watch began (ms). */
  startedAt?: number;
  name: string;
  /** Bulk opens: only problems get a toast. */
  quiet: boolean;
  /** "Đang chờ slot" was already said for this open. */
  queuedSaid: boolean;
}

interface RuntimeContextValue {
  open: (t: RunTarget, opts?: { quiet?: boolean }) => Promise<OpenOutcome>;
  close: (t: CloseTarget) => void;
  closeQuiet: (t: CloseTarget) => Promise<{ ok: boolean; code?: string; message?: string; authLoss?: boolean }>;
  /** A profile just created: wait for "Sẵn sàng", then open it by itself. */
  openWhenReady: (t: RunTarget) => void;
  /** Open/close requests in flight. */
  busy: ReadonlySet<Uuid>;
  /** Closes I sent whose save is not confirmed yet. */
  closing: ReadonlySet<Uuid>;
  /** Profiles whose status this tab follows. */
  watching: ReadonlySet<Uuid>;
  /** The last heartbeat failed: the 30-minute idle close may hit my profiles. */
  heartbeatFailed: boolean;
}

const RuntimeContext = createContext<RuntimeContextValue | null>(null);

export function useRuntime(): RuntimeContextValue {
  const v = useContext(RuntimeContext);
  if (!v) throw new Error("useRuntime outside RuntimeProvider");
  return v;
}

const toastKey = (id: Uuid) => `runtime-${id}`;

function workerNote(st: RuntimeStatus): string | undefined {
  // A desktop profile's window opens on that machine itself (ADR-006).
  return st.runtime ? `Trình duyệt chạy trên máy ${st.runtime.worker_id}.` : undefined;
}

/** Follows one profile until its open/close has an outcome, then reports it. */
function Watcher({
  id,
  w,
  pollMs,
  onDone,
  onQueued,
  onReadyOpen,
  onProgress,
}: {
  id: Uuid;
  w: Watch;
  pollMs: number;
  onDone: (id: Uuid, w: Watch) => void;
  onQueued: (id: Uuid) => void;
  onReadyOpen: (t: RunTarget) => void;
  onProgress: (id: Uuid, patch: Partial<OpenModalTarget>) => void;
}) {
  const q = useProfileRuntime(id, { poll: true, always: true, pollMs });
  const toast = useToast();
  const done = useRef(false);
  const syncToastSent = useRef(false);
  const st = q.data;

  useEffect(() => {
    if (done.current) return;
    const finish = (t?: Parameters<typeof toast.notify>[0]) => {
      done.current = true;
      if (t) toast.notify({ key: toastKey(id), ...t });
      onDone(id, w);
    };
    if (q.isError) {
      finish({ tone: "danger", title: `Không theo dõi được ${w.name}`, description: errorMessage(q.error) });
      return;
    }
    if (!st) return;
    const info = stateInfo(st.state, null);

    if (w.kind === "init_and_open") {
      if (st.state === "ready" && !st.runtime) {
        done.current = true;
        onDone(id, w);
        onReadyOpen({ id, name: w.name });
        return;
      }
      if (st.runtime) {
        if (st.state === "running") {
          onProgress(id, { runtimeState: st.state, queuedPosition: null, done: true });
          finish({ tone: "success", title: `Đã mở ${w.name}`, description: workerNote(st) });
        } else {
          finish();
        }
        return;
      }
      if (st.state === "maintenance") {
        onProgress(id, { runtimeState: st.state, queuedPosition: null });
        if (w.startedAt && Date.now() - w.startedAt > 45_000) {
          onProgress(id, { error: "Profile vẫn đang khởi tạo; khi chuyển sang Sẵn sàng bạn bấm Mở trên danh sách." });
          finish({ tone: "info", title: `Đã tạo ${w.name}`, description: "Profile vẫn đang khởi tạo; khi chuyển sang Sẵn sàng bạn bấm Mở trên danh sách." });
        }
        return;
      }
      onProgress(id, { error: `${info.label}: ${info.description}` });
      finish({ tone: "warning", title: `Đã tạo ${w.name}`, description: `${info.label}: ${info.description}` });
      return;
    }

    if (w.kind === "open") {
      if (st.runtime) {
        if (st.state === "running") {
          onProgress(id, { runtimeState: st.state, queuedPosition: null, done: true });
          finish(w.quiet ? undefined : { tone: "success", title: `Đã mở ${w.name}`, description: workerNote(st) });
        } else if (st.state === "recovery_required") {
          onProgress(id, { error: info.description });
          finish({ tone: "danger", title: `Không mở được ${w.name}: cần khôi phục`, description: info.description });
        } else if (st.state === "closing" || st.runtime.closing_requested) {
          finish();
        } else {
          onProgress(id, { runtimeState: st.state, queuedPosition: null });
        }
        return; // starting
      }
      if (st.queued) {
        onProgress(id, { runtimeState: st.state, queuedPosition: st.queued.position });
        if (!w.queuedSaid && !w.quiet) {
          onQueued(id);
        }
        return;
      }
      if (st.state === "recovery_required") {
        onProgress(id, { error: info.description });
        finish({ tone: "danger", title: `Không mở được ${w.name}: cần khôi phục`, description: info.description });
        return;
      }
      const errText =
        st.state === "ready" ? "Yêu cầu mở không còn trong hàng chờ và chưa có máy chạy nào nhận." : `${info.label}: ${info.description}`;
      onProgress(id, { error: errText });
      finish({
        tone: "warning",
        title: `Chưa mở được ${w.name}`,
        description: errText,
      });
      return;
    }

    // close
    if (st.state === "recovery_required") {
      finish({ tone: "danger", title: "Phiên chưa lưu được, cần khôi phục", description: `${w.name}: ${info.description}` });
      return;
    }
    if (st.runtime) {
      if (st.state === "closing" && !syncToastSent.current) {
        syncToastSent.current = true;
        if (!w.quiet) {
          toast.notify({
            key: toastKey(id),
            tone: "info",
            title: `Đang lưu cookie lên Telegram (${w.name})…`,
            description: "Vui lòng giữ app mở và không tắt máy cho tới khi báo đã lưu xong.",
          });
        }
      }
      return; // still closing / saving
    }
    if (st.state === "ready") {
      finish(
        w.quiet
          ? undefined
          : {
              tone: "success",
              title: `Đã lưu xong lên Telegram (${w.name})`,
              description: "Cookie và phiên đăng nhập đã đồng bộ an toàn — có thể tắt máy hoặc mở trên máy khác.",
            },
      );
    } else finish(w.quiet ? undefined : { tone: "warning", title: `${w.name}: ${info.label}`, description: info.description });
  }, [st, q.dataUpdatedAt, q.isError, q.error, id, w, onDone, onQueued, onReadyOpen, onProgress, toast]);

  return null;
}

export function RuntimeProvider({ children }: { children: ReactNode }) {
  const me = useCurrentUser();
  const desktop = useDesktopClient();
  const preferredWorkerId = desktop.is_desktop_client && desktop.worker_id ? desktop.worker_id : null;
  const workersOnline = useMyRuntimes((d) => d.workers_online).data ?? null;
  const toast = useToast();
  const openMut = useOpenProfile();
  const closeMut = useCloseProfile();
  const [busy, setBusy] = useState<ReadonlySet<Uuid>>(new Set());
  const [watches, setWatches] = useState<ReadonlyMap<Uuid, Watch>>(new Map());
  const [openModal, setOpenModal] = useState<OpenModalTarget | null>(null);
  const [confirm, setConfirm] = useState<CloseTarget | null>(null);
  const [heartbeatFailed, setHeartbeatFailed] = useState(false);

  const patchOpenModal = useCallback((id: Uuid, patch: Partial<OpenModalTarget>) => {
    setOpenModal((prev) => (prev && prev.id === id ? { ...prev, ...patch } : prev));
  }, []);

  const mark = useCallback((id: Uuid, on: boolean) => {
    setBusy((prev) => {
      const next = new Set(prev);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });
  }, []);
  const seq = useRef(0);
  const watch = useCallback((id: Uuid, w: Omit<Watch, "seq"> | null) => {
    if (w) seq.current += 1;
    const entry = w ? { ...w, seq: seq.current } : null;
    setWatches((prev) => {
      const next = new Map(prev);
      if (entry) next.set(id, entry);
      else next.delete(id);
      return next;
    });
  }, []);
  // Only its own entry: a close that replaced an open watch must survive the open watcher's exit.
  const onDone = useCallback(
    (id: Uuid, w: Watch) =>
      setWatches((prev) => {
        if (prev.get(id)?.seq !== w.seq) return prev;
        const next = new Map(prev);
        next.delete(id);
        return next;
      }),
    [],
  );
  const onQueued = useCallback(
    (id: Uuid) =>
      setWatches((prev) => {
        const w = prev.get(id);
        if (!w || w.queuedSaid) return prev;
        return new Map(prev).set(id, { ...w, queuedSaid: true });
      }),
    [],
  );

  const open = useCallback(
    async (t: RunTarget, { quiet = false }: { quiet?: boolean } = {}): Promise<OpenOutcome> => {
      if (!desktop.is_desktop_client && workersOnline === 0) {
        const msg = "Cần mở ứng dụng ProfileHub Desktop trên máy tính để chạy trình duyệt.";
        if (!quiet) {
          toast.notify({
            key: toastKey(t.id),
            tone: "warning",
            title: "Cần mở ứng dụng ProfileHub Desktop",
            description: "Trình duyệt Web không tự bật được nhân trình duyệt. Hãy mở app ProfileHub trên máy tính (đăng nhập cùng tài khoản) rồi bấm Mở lại.",
          });
        }
        return { kind: "refused", code: "desktop_app_required", message: msg, authLoss: false };
      }
      mark(t.id, true);
      if (!quiet) {
        setOpenModal((prev) =>
          prev && prev.id === t.id && !prev.done && !prev.error
            ? { ...prev, kind: "open", runtimeState: prev.runtimeState }
            : {
                id: t.id,
                name: t.name,
                kind: "open",
                startedAt: Date.now(),
                runtimeState: null,
                queuedPosition: null,
                done: false,
                error: null,
              },
        );
      }
      try {
        const st = await openMut.mutateAsync({ id: t.id, preferredWorkerId });
        if (st.runtime) {
          if (st.state === "running") {
            patchOpenModal(t.id, { runtimeState: st.state, queuedPosition: null, done: true });
            if (!quiet) toast.notify({ key: toastKey(t.id), tone: "success", title: `Đã mở ${t.name}`, description: workerNote(st) });
          } else {
            patchOpenModal(t.id, { runtimeState: st.state, queuedPosition: null });
            watch(t.id, { kind: "open", name: t.name, quiet, queuedSaid: false });
          }
          return { kind: "placed" };
        }
        if (st.queued) {
          patchOpenModal(t.id, { runtimeState: st.state, queuedPosition: st.queued.position });
          watch(t.id, { kind: "open", name: t.name, quiet, queuedSaid: true });
          return { kind: "queued", position: st.queued.position };
        }
        const notPlacedMsg = "Máy chủ nhận yêu cầu nhưng không xếp được máy chạy. Thử lại sau.";
        patchOpenModal(t.id, { error: notPlacedMsg });
        if (!quiet)
          toast.notify({
            key: toastKey(t.id),
            tone: "warning",
            title: `Chưa mở được ${t.name}`,
            description: notPlacedMsg,
          });
        return { kind: "not_placed" };
      } catch (e) {
        const msg =
          !desktop.is_desktop_client &&
          isApiError(e) &&
          (e.code === "no_compatible_worker" || e.code === "worker_offline" || e.code === "no_worker")
            ? "Bạn đang xem trên trình duyệt Web. Hãy mở ứng dụng ProfileHub Desktop trên máy tính này rồi bấm Mở lại."
            : errorMessage(e);
        patchOpenModal(t.id, { error: msg });
        if (!quiet) toast.notify({ key: toastKey(t.id), tone: "danger", title: `Không mở được ${t.name}`, description: msg });
        return { kind: "refused", code: isApiError(e) ? e.code : "error", message: msg, authLoss: isAuthLoss(e) };
      } finally {
        mark(t.id, false);
      }
    },
    [desktop.is_desktop_client, mark, openMut, patchOpenModal, preferredWorkerId, toast, watch, workersOnline],
  );

  const openWhenReady = useCallback(
    (t: RunTarget) => {
      setOpenModal({
        id: t.id,
        name: t.name,
        kind: "init_and_open",
        startedAt: Date.now(),
        runtimeState: "maintenance",
        queuedPosition: null,
        done: false,
        error: null,
      });
      watch(t.id, { kind: "init_and_open", name: t.name, quiet: false, queuedSaid: false, startedAt: Date.now() });
    },
    [watch],
  );

  /** Throws only when `inDialog` (the confirm dialog shows the error itself). */
  const doClose = useCallback(
    async (t: CloseTarget, inDialog: boolean) => {
      mark(t.id, true);
      if (!inDialog)
        toast.notify({
          key: toastKey(t.id),
          tone: "info",
          title: t.queued ? `Đang hủy chờ ${t.name}…` : `Đang đóng & lưu ${t.name}…`,
          description: t.queued ? undefined : "Đang đóng trình duyệt và chuẩn bị đồng bộ cookie lên Telegram.",
        });
      try {
        const st = await closeMut.mutateAsync(t.id);
        if (st.runtime) {
          watch(t.id, { kind: "close", name: t.name, quiet: false, queuedSaid: false });
          if (inDialog) {
            toast.notify({
              key: toastKey(t.id),
              tone: "info",
              title: `Đang đóng & lưu ${t.name}…`,
              description: "Đang đóng trình duyệt và chuẩn bị đồng bộ cookie lên Telegram.",
            });
          }
        } else {
          // No runtime in the answer: the waiting open was cancelled.
          watch(t.id, null);
          toast.notify({ key: toastKey(t.id), tone: "success", title: `Đã hủy chờ: ${t.name}`, description: "Yêu cầu mở đã được bỏ khỏi hàng chờ." });
        }
      } catch (e) {
        if (inDialog) throw e;
        toast.notify({ key: toastKey(t.id), tone: "danger", title: t.queued ? `Không hủy chờ được ${t.name}` : `Không đóng được ${t.name}`, description: errorMessage(e) });
      } finally {
        mark(t.id, false);
      }
    },
    [closeMut, mark, toast, watch],
  );

  const close = useCallback(
    (t: CloseTarget) => {
      // Someone else's session (or one with no known holder): admins confirm first.
      if (!t.queued && t.holder?.id !== me.operator.id) setConfirm(t);
      else void doClose(t, false);
    },
    [doClose, me.operator.id],
  );

  const closeQuiet = useCallback(
    async (t: CloseTarget): Promise<{ ok: boolean; code?: string; message?: string; authLoss?: boolean }> => {
      mark(t.id, true);
      try {
        const st = await closeMut.mutateAsync(t.id);
        if (st.runtime) {
          watch(t.id, { kind: "close", name: t.name, quiet: true, queuedSaid: false });
        } else {
          watch(t.id, null);
        }
        return { ok: true };
      } catch (e) {
        return {
          ok: false,
          code: isApiError(e) ? e.code : "error",
          message: errorMessage(e),
          authLoss: isAuthLoss(e),
        };
      } finally {
        mark(t.id, false);
      }
    },
    [closeMut, mark, watch],
  );

  // --- heartbeat -----------------------------------------------------------------------
  const hasLive = useMyRuntimes((d) => d.items.some((i) => i.runtime_id !== null)).data ?? false;
  useEffect(() => {
    if (!hasLive) return;
    let stopped = false;
    const beat = () => {
      if (document.visibilityState !== "visible") return;
      runtimeApi.heartbeat().then(
        () => !stopped && setHeartbeatFailed(false),
        () => !stopped && setHeartbeatFailed(true),
      );
    };
    beat();
    const timer = window.setInterval(beat, HEARTBEAT_MS);
    const onVisibility = () => {
      if (document.visibilityState === "visible") beat();
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      stopped = true;
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [hasLive]);

  const closing = useMemo(() => new Set(Array.from(watches).filter(([, w]) => w.kind === "close").map(([id]) => id)), [watches]);
  const watching = useMemo(() => new Set(watches.keys()), [watches]);

  useEffect(() => {
    if (closing.size === 0) return;
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = "";
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [closing.size]);
  const value = useMemo(
    () => ({ open, close, closeQuiet, openWhenReady, busy, closing, watching, heartbeatFailed: hasLive && heartbeatFailed }),
    [open, close, closeQuiet, openWhenReady, busy, closing, watching, hasLive, heartbeatFailed],
  );

  return (
    <RuntimeContext.Provider value={value}>
      {children}
      {Array.from(watches).map(([id, w]) => (
        <Watcher
          key={w.seq}
          id={id}
          w={w}
          pollMs={watches.size > 5 ? 3500 : 2000}
          onDone={onDone}
          onQueued={onQueued}
          onReadyOpen={(t) => void open(t)}
          onProgress={patchOpenModal}
        />
      ))}
      <OpenProgressModal
        target={openModal}
        isDesktopClient={desktop.is_desktop_client}
        onMinimize={() => {
          if (openModal) toast.notify({ key: toastKey(openModal.id), tone: "info", title: `Đang mở ${openModal.name} ở chế độ nền…` });
          setOpenModal(null);
        }}
        onDismiss={() => setOpenModal(null)}
      />
      <ConfirmDialog
        open={confirm !== null}
        onOpenChange={(o) => {
          if (!o) setConfirm(null);
        }}
        title={confirm?.holder ? `Đóng phiên của ${confirm.holder.name}?` : "Đóng phiên này?"}
        confirmLabel="Lưu và đóng"
        onConfirm={() => (confirm ? doClose(confirm, true) : Promise.resolve())}
      >
        {confirm && (
          <p>
            <strong>{confirm.name}</strong> đang được {confirm.holder ? <strong>{confirm.holder.name}</strong> : "một người khác"} sử dụng.
            Đóng sẽ lưu phiên rồi dừng trình duyệt; người đó mất quyền dùng cho tới khi mở lại.
          </p>
        )}
      </ConfirmDialog>
    </RuntimeContext.Provider>
  );
}
