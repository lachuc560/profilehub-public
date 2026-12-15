/*
 * What the open/close control shows for one profile, from API data only:
 * the profile row (state, holder, proxy, permissions), my runtimes
 * (GET /runtimes/mine) and, while it is being polled, the runtime status.
 * The checks follow the API's own order for POST /open: permission, proxy,
 * state. The API stays the judge; a refusal is shown with its message.
 */
import { useMyRuntimes, useProfileRuntime } from "../../api/hooks";
import type { MyRuntimeItem, NamedRef, ProfileSummary, RuntimeStatus } from "../../api/types";
import {
  RUN_CLOSING,
  RUN_NO_PERMISSION,
  RUN_NO_PROXY,
  RUN_NO_WORKER_HINT,
  RUN_QUEUED_BY_OTHER,
  stateInfo,
  type Tone,
} from "../../lib/labels";
import { useCurrentUser } from "../auth/CurrentUser";
import { useRuntime } from "./RuntimeProvider";

export type RunProfile = Pick<ProfileSummary, "id" | "name" | "state" | "pending_operation" | "proxy" | "holder" | "permissions" | "deleted_at" | "allow_direct_egress">;

export type LivePhase = "starting" | "running" | "closing";

export type RunState =
  | { kind: "none" }
  | { kind: "open"; hint: string | null }
  | { kind: "blocked"; reason: string }
  | { kind: "queued"; position: number | null; since: string | null; workersOnline: number | null }
  | { kind: "queued_other" }
  | {
      kind: "live";
      phase: LivePhase;
      /** Saving and closing (lease closing, or a stop sent and not yet acknowledged). */
      closing: boolean;
      runtimeId: string | null;
      remoteReady: boolean;
      holder: NamedRef | null;
      mine: boolean;
      canClose: boolean;
      startedAt: string | null;
    };

const LIVE: ReadonlySet<string> = new Set<LivePhase>(["starting", "running", "closing"]);

export interface RunInput {
  p: RunProfile;
  me: NamedRef;
  isAdmin: boolean;
  /** My entry in GET /runtimes/mine, if any. */
  mine: MyRuntimeItem | null;
  /** Runtime status, only when fresh (being polled). */
  status: RuntimeStatus | undefined;
  /** I sent a close and its save is not confirmed yet. */
  closeSent: boolean;
  /** null: unknown yet. */
  workersOnline: number | null;
}

export function deriveRun({ p, me, isAdmin, mine, status, closeSent, workersOnline }: RunInput): RunState {
  if (p.deleted_at) return { kind: "none" };
  const queuedMine = Boolean(mine?.queued_since) || status?.queued?.operator_id === me.id;
  if (queuedMine) {
    return { kind: "queued", position: status?.queued?.position ?? null, since: status?.queued?.since ?? mine?.queued_since ?? null, workersOnline };
  }
  const canRun = isAdmin || p.permissions?.can_run !== false;
  const hasRuntime = p.holder !== null || Boolean(status?.runtime) || Boolean(mine?.runtime_id);
  if (LIVE.has(p.state) && hasRuntime) {
    const holder = p.holder ?? status?.runtime?.holder ?? (mine?.runtime_id ? me : null);
    const isMine = holder?.id === me.id;
    return {
      kind: "live",
      phase: p.state as LivePhase,
      closing: p.state === "closing" || Boolean(status?.runtime?.closing_requested) || closeSent,
      runtimeId: status?.runtime?.id ?? mine?.runtime_id ?? null,
      remoteReady: Boolean(status?.runtime?.remote_ready ?? mine?.remote_ready),
      holder,
      mine: isMine,
      // A runtime with no known holder can be closed by anyone allowed to run it (API rule).
      canClose: isMine || isAdmin || (holder === null && canRun),
      startedAt: status?.runtime?.started_at ?? mine?.started_at ?? null,
    };
  }
  if (status?.queued) return { kind: "queued_other" };
  const info = stateInfo(p.state, p.pending_operation);
  if (LIVE.has(p.state)) return { kind: "blocked", reason: `${info.label}: ${info.description}` };
  if (!canRun) return { kind: "blocked", reason: RUN_NO_PERMISSION };
  // A profile may have no proxy on purpose (ADR-007): the launch is allowed and the exit
  // address it used is recorded, so the button must not be dead for those rows.
  if (!p.proxy && !p.allow_direct_egress) return { kind: "blocked", reason: RUN_NO_PROXY };
  if (p.state !== "ready") return { kind: "blocked", reason: `${info.label}: ${info.description}` };
  return { kind: "open", hint: workersOnline === 0 ? RUN_NO_WORKER_HINT : null };
}

export interface RunNote {
  text: string;
  tone: Tone;
  busy?: boolean;
}

/** The one-line runtime note under a status badge; null keeps the default line. */
export function runNote(run: RunState): RunNote | null {
  switch (run.kind) {
    case "queued":
      if (run.workersOnline === 0) return { text: "Chờ mở App ProfileHub Desktop", tone: "warning" };
      return { text: run.position ? `Đang chờ slot · vị trí ${run.position}` : "Đang chờ slot", tone: "info" };
    case "queued_other":
      return { text: RUN_QUEUED_BY_OTHER, tone: "neutral" };
    case "live":
      if (run.closing) return { text: RUN_CLOSING, tone: "info", busy: true };
      if (run.mine) return { text: run.phase === "starting" ? "Bạn đang mở…" : "Bạn đang mở", tone: "info" };
      return { text: run.holder ? `Đang mở bởi ${run.holder.name}` : "Đang mở (không rõ người mở)", tone: "neutral" };
    default:
      return null;
  }
}

/**
 * Run state for a profile row or the quick panel. `status` (the panel's own
 * poll) wins; otherwise the cached status is used only while this tab polls
 * it (my queued open, or an open/close it follows), so it is never stale.
 */
export function useRunState(p: RunProfile, status?: RuntimeStatus): RunState {
  const me = useCurrentUser();
  const rt = useRuntime();
  const mineQ = useMyRuntimes((d) => ({ item: d.items.find((i) => i.id === p.id) ?? null, workers: d.workers_online }));
  const mine = mineQ.data?.item ?? null;
  const followed = Boolean(mine?.queued_since) || rt.watching.has(p.id) || rt.busy.has(p.id);
  const cached = useProfileRuntime(p.id, { poll: true, enabled: followed && !status }).data;
  return deriveRun({
    p,
    me: { id: me.operator.id, name: me.operator.name },
    isAdmin: me.operator.role === "admin",
    mine,
    status: status ?? (followed ? cached : undefined),
    closeSent: rt.closing.has(p.id),
    workersOnline: mineQ.data?.workers ?? null,
  });
}

