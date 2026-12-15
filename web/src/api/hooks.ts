import { keepPreviousData, useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useCallback } from "react";
import { api, isApiError, type QueryValue } from "./client";
import type {
  AcceptHeadRequest,
  Account,
  AccountCreateRequest,
  AccountListResponse,
  AccountPatchRequest,
  AuditListParams,
  AuditListResponse,
  BulkRequest,
  BulkResponse,
  ChangePasswordRequest,
  ChangePasswordResponse,
  CurrentTotp,
  EmptyTrashResponse,
  Grant,
  GrantListResponse,
  GrantUpsertRequest,
  Group,
  GroupListResponse,
  LoginRequest,
  MachinesResponse,
  SystemMonitorResponse,
  Me,
  CookieExport,
  CookieImport,
  DeviceCatalog,
  ProfileBatchRequest,
  ProfileBatchResponse,
  Meta,
  MfaEnrollment,
  MfaResetRequest,
  MyRuntimes,
  NamedRef,
  OkResponse,
  Operator,
  OperatorCreateRequest,
  OperatorListResponse,
  OperatorPatchRequest,
  ProfileAuditResponse,
  ProfileCreateRequest,
  ProfileDetail,
  ProfileListParams,
  ProfileListResponse,
  ProfilePatchRequest,
  ProfileImportResponse,
  ProfileSnapshotListResponse,
  ProfilesOverview,
  ProfileSummary,
  PowerOffProofRequest,
  Proxy,
  ProxyAssignResult,
  ProxyCheck,
  ProxyCheckManyResult,
  ProxyCreateRequest,
  ProxyListParams,
  MarketplacePreset,
  ProxyListResponse,
  LoginState,
  RevealedPassword,
  RuntimeHeartbeat,
  RuntimeStatus,
  SessionListResponse,
  Uuid,
  WorkerTokenCreateRequest,
  WorkerTokenCreateResponse,
} from "./types";

export const keys = {
  me: ["me"] as const,
  sessions: ["auth", "sessions"] as const,
  meta: ["meta"] as const,
  machines: ["machines"] as const,
  deviceCatalog: ["device-catalog"] as const,
  profiles: (p: ProfileListParams) => ["profiles", p] as const,
  profilesAll: ["profiles"] as const,
  /** Under "profiles" so every profile write also refreshes the sidebar counts. */
  overview: ["profiles", "overview"] as const,
  paletteProfiles: (q: string) => ["palette", "profiles", q] as const,
  paletteProxies: (q: string) => ["palette", "proxies", q] as const,
  profile: (id: Uuid) => ["profile", id] as const,
  profileAudit: (id: Uuid) => ["profile", id, "audit"] as const,
  profileSnapshots: (id: Uuid) => ["profile", id, "snapshots"] as const,
  groups: ["groups"] as const,
  operators: ["operators"] as const,
  grants: (operatorId: Uuid) => ["grants", operatorId] as const,
  proxies: (p: ProxyListParams) => ["proxies", p] as const,
  proxiesAll: ["proxies"] as const,
  audit: (p: AuditListParams) => ["audit", p] as const,
  accounts: (profileId: Uuid) => ["profile", profileId, "accounts"] as const,
  /** Own namespace: profile edits (["profile"]) do not refetch runtime polls. */
  runtime: (profileId: Uuid) => ["runtime", profileId] as const,
  runtimesMine: ["runtimes", "mine"] as const,
  monitor: ["monitor"] as const,
};

function toQuery(p: object): Record<string, QueryValue> {
  return p as Record<string, QueryValue>;
}

// --- auth --------------------------------------------------------------------

export function useMe() {
  return useQuery<Me | null>({
    queryKey: keys.me,
    queryFn: async ({ signal }) => {
      try {
        return await api.get<Me>("/auth/me", undefined, signal);
      } catch (e) {
        if (isApiError(e) && e.status === 401) return null;
        throw e;
      }
    },
    staleTime: 60_000,
    retry: (count, e) => !(isApiError(e) && e.status > 0 && e.status < 500) && count < 1,
  });
}

export function useLogin() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: LoginRequest) => api.post<Me>("/auth/login", body),
    onSuccess: (me) => {
      qc.removeQueries({ predicate: (q) => q.queryKey[0] !== "me" });
      qc.setQueryData(keys.me, me);
    },
  });
}

export function useLogout() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.post<OkResponse>("/auth/logout"),
    // Only a *successful* logout clears the client: on a network error the server session
    // is still valid, so showing the login screen would tell the person they are out when
    // their cookie still works (review 20/11, item 6).
    onSuccess: () => {
      // Flip the auth gate first (the `me` observer stays attached), then drop
      // every other cached response of this session.
      qc.setQueryData(keys.me, null);
      qc.removeQueries({ predicate: (q) => q.queryKey[0] !== "me" });
      qc.getMutationCache().clear();
    },
  });
}

/** The seed comes back once; gcTime 0 keeps it out of the mutation cache. */
export function useMfaEnroll() {
  return useMutation({ mutationFn: () => api.post<MfaEnrollment>("/auth/mfa/enroll"), gcTime: 0 });
}

export function useMfaConfirm() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (code: string) => api.post<OkResponse>("/auth/mfa/confirm", { code }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: keys.me });
      void qc.invalidateQueries({ queryKey: keys.sessions });
    },
  });
}

export function useMfaVerify() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (code: string) => api.post<OkResponse>("/auth/mfa/verify", { code }),
    onSuccess: () => qc.invalidateQueries({ queryKey: keys.me }),
  });
}

export function useChangePassword() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: ChangePasswordRequest) => api.post<ChangePasswordResponse>("/auth/change-password", body),
    gcTime: 0,
    onSuccess: () => void qc.invalidateQueries({ queryKey: keys.sessions }),
  });
}

export function useMfaReset() {
  return useMutation({
    mutationFn: (body: MfaResetRequest) => api.post<MfaEnrollment>("/auth/mfa/reset", body),
    gcTime: 0,
  });
}

export function useSessions(enabled = true) {
  return useQuery({
    queryKey: keys.sessions,
    queryFn: ({ signal }) => api.get<SessionListResponse>("/auth/sessions", undefined, signal),
    select: (d) => d.items,
    staleTime: 15_000,
    enabled,
  });
}

export function useRevokeSession() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (sessionId: Uuid) => api.del<OkResponse>(`/auth/sessions/${sessionId}`),
    onSuccess: () => void qc.invalidateQueries({ queryKey: keys.sessions }),
  });
}

export function useRevokeOtherSessions() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.del<{ ok: boolean; revoked: number }>("/auth/sessions/others"),
    onSuccess: () => void qc.invalidateQueries({ queryKey: keys.sessions }),
  });
}

// --- meta, groups, operators ----------------------------------------------------

export function useMeta() {
  return useQuery({
    queryKey: keys.meta,
    queryFn: ({ signal }) => api.get<Meta>("/meta", undefined, signal),
    staleTime: 5 * 60_000,
  });
}

export function useSyncEngines() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.post<{ synced: string[]; count: number }>("/engines/sync", {}),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: keys.meta });
      void qc.invalidateQueries({ queryKey: keys.deviceCatalog });
    },
  });
}

export function useMachines(enabled = true) {
  return useQuery({
    queryKey: keys.machines,
    queryFn: ({ signal }) => api.get<MachinesResponse>("/machines", undefined, signal),
    staleTime: 5_000,
    refetchInterval: 10_000,
    enabled,
  });
}

export function useSystemMonitor(enabled = true, refetchInterval: number | false = 5_000) {
  return useQuery({
    queryKey: keys.monitor,
    queryFn: ({ signal }) => api.get<SystemMonitorResponse>("/monitor", undefined, signal),
    staleTime: 3_000,
    refetchInterval,
    enabled,
  });
}

export function useCreateWorkerToken() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: WorkerTokenCreateRequest) => api.post<WorkerTokenCreateResponse>("/machines/tokens", body),
    gcTime: 0,
    onSuccess: () => void qc.invalidateQueries({ queryKey: keys.machines }),
  });
}

export function useRevokeWorkerTokens() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (workerId: string) => api.del<{ ok: boolean; worker_id: string; revoked: number }>(`/machines/${encodeURIComponent(workerId)}/tokens`),
    onSuccess: () => void qc.invalidateQueries({ queryKey: keys.machines }),
  });
}

export function useDeviceCatalog(enabled = true) {
  return useQuery({
    queryKey: keys.deviceCatalog,
    queryFn: ({ signal }) => api.get<DeviceCatalog>("/device-catalog", undefined, signal),
    staleTime: 60_000,
    enabled,
  });
}

export function useGroups() {
  return useQuery({
    queryKey: keys.groups,
    queryFn: ({ signal }) => api.get<GroupListResponse>("/groups", undefined, signal),
    staleTime: 60_000,
    select: (d) => d.items,
  });
}

export function useCreateGroup() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (name: string) => api.post<Group>("/groups", { name }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: keys.groups });
      void qc.invalidateQueries({ queryKey: keys.overview });
    },
  });
}

export function useRenameGroup() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, name }: { id: Uuid; name: string }) => api.patch<Group>(`/groups/${id}`, { name }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: keys.groups });
      void qc.invalidateQueries({ queryKey: keys.overview });
      void qc.invalidateQueries({ queryKey: keys.profilesAll });
    },
  });
}

export function useDeleteGroup() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: Uuid) => api.del<{ ok: boolean; moved_profiles: number }>(`/groups/${id}`),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: keys.groups });
      void qc.invalidateQueries({ queryKey: keys.overview });
      void qc.invalidateQueries({ queryKey: keys.profilesAll });
    },
  });
}

export function useOperators(enabled = true) {
  return useQuery({
    queryKey: keys.operators,
    queryFn: ({ signal }) => api.get<OperatorListResponse>("/operators", undefined, signal),
    staleTime: 60_000,
    select: (d) => d.items,
    enabled,
  });
}

export function useCreateOperator() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: OperatorCreateRequest) => api.post<Operator>("/operators", body),
    onSuccess: () => qc.invalidateQueries({ queryKey: keys.operators }),
  });
}

export function usePatchOperator() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, body }: { id: Uuid; body: OperatorPatchRequest }) => api.patch<Operator>(`/operators/${id}`, body),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: keys.operators });
      void qc.invalidateQueries({ queryKey: keys.runtimesMine });
    },
  });
}

export function useDeleteOperator() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: Uuid) => api.del(`/operators/${id}`),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: keys.operators });
      void qc.invalidateQueries({ queryKey: keys.profilesAll });
      void qc.invalidateQueries({ queryKey: keys.machines });
    },
  });
}

export function useGrants(operatorId: Uuid | null) {
  return useQuery({
    queryKey: keys.grants(operatorId ?? "none"),
    queryFn: ({ signal }) => api.get<GrantListResponse>(`/operators/${operatorId}/grants`, undefined, signal),
    enabled: operatorId !== null,
    select: (d) => d.items,
  });
}

export function useUpsertGrant(operatorId: Uuid) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: GrantUpsertRequest) => api.put<Omit<Grant, "target_name">>(`/operators/${operatorId}/grants`, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: keys.grants(operatorId) }),
  });
}

export function useDeleteGrant(operatorId: Uuid) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (grantId: Uuid) => api.del(`/grants/${grantId}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: keys.grants(operatorId) }),
  });
}

// --- profiles ------------------------------------------------------------------

export function useProfiles(params: ProfileListParams, enabled = true) {
  return useQuery({
    queryKey: keys.profiles(params),
    queryFn: ({ signal }) => api.get<ProfileListResponse>("/profiles", toQuery(params), signal),
    placeholderData: keepPreviousData,
    staleTime: 20_000,
    enabled,
  });
}

/** Sidebar counts: quick views, folders, platforms, engines, tags, trash. */
export function useProfilesOverview(enabled = true) {
  return useQuery({
    queryKey: keys.overview,
    queryFn: ({ signal }) => api.get<ProfilesOverview>("/profiles/overview", undefined, signal),
    staleTime: 30_000,
    placeholderData: keepPreviousData,
    enabled,
  });
}

/** Live search for the command palette (after 2 characters). */
export function usePaletteProfiles(q: string) {
  return useQuery({
    queryKey: keys.paletteProfiles(q),
    queryFn: ({ signal }) => api.get<ProfileListResponse>("/profiles", { q, page_size: 8, sort: "name" }, signal),
    enabled: q.length >= 2,
    staleTime: 10_000,
    placeholderData: keepPreviousData,
  });
}

export function usePaletteProxies(q: string, enabled: boolean) {
  return useQuery({
    queryKey: keys.paletteProxies(q),
    queryFn: ({ signal }) => api.get<ProxyListResponse>("/proxies", { q, page_size: 5 }, signal),
    enabled: enabled && q.length >= 2,
    staleTime: 10_000,
    placeholderData: keepPreviousData,
  });
}

export function useProfile(id: Uuid | undefined) {
  return useQuery({
    queryKey: keys.profile(id ?? "none"),
    queryFn: ({ signal }) => api.get<ProfileDetail>(`/profiles/${id}`, undefined, signal),
    enabled: Boolean(id),
  });
}

export function useProfileAudit(id: Uuid | undefined, enabled: boolean) {
  return useQuery({
    queryKey: keys.profileAudit(id ?? "none"),
    queryFn: ({ signal }) => api.get<ProfileAuditResponse>(`/profiles/${id}/audit`, { limit: 100 }, signal),
    enabled: Boolean(id) && enabled,
    select: (d) => d.items,
  });
}

function useProfileWrites() {
  const qc = useQueryClient();
  return (detail?: ProfileDetail) => {
    if (detail) qc.setQueryData(keys.profile(detail.id), detail);
    void qc.invalidateQueries({ queryKey: keys.profilesAll });
    void qc.invalidateQueries({ queryKey: ["profile"] });
    void qc.invalidateQueries({ queryKey: keys.groups });
    void qc.invalidateQueries({ queryKey: keys.proxiesAll });
    void qc.invalidateQueries({ queryKey: keys.meta });
  };
}

export function useCreateProfile() {
  const after = useProfileWrites();
  return useMutation({
    mutationFn: (body: ProfileCreateRequest) => api.post<ProfileDetail>("/profiles", body),
    onSuccess: (d) => after(d),
  });
}

export function useCreateProfilesBatch() {
  const after = useProfileWrites();
  return useMutation({
    mutationFn: (body: ProfileBatchRequest) => api.post<ProfileBatchResponse>("/profiles/batch", body),
    onSuccess: () => after(),
  });
}

export function usePatchProfile(id: Uuid) {
  const after = useProfileWrites();
  return useMutation({
    mutationFn: (body: ProfilePatchRequest) => api.patch<ProfileDetail>(`/profiles/${id}`, body),
    onSuccess: (d) => after(d),
  });
}

// --- desktop profiles: moving and cookies (D3, ADR-006) --------------------------------

/** POST /profiles/{id}/transfer: an admin gives a closed desktop profile another machine (same OS). */
export function useTransferProfile(id: Uuid) {
  const after = useProfileWrites();
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (workerId: string) => api.post<ProfileDetail>(`/profiles/${id}/transfer`, { worker_id: workerId }),
    onSuccess: (d) => {
      after(d);
      void qc.invalidateQueries({ queryKey: ["machines"] });
    },
  });
}

export function useCookieImports(id: Uuid, enabled = true) {
  return useQuery({
    queryKey: ["profile", id, "cookie-imports"],
    queryFn: ({ signal }) => api.get<{ imports: CookieImport[] }>(`/profiles/${id}/cookies/imports`, undefined, signal),
    select: (d) => d.imports,
    enabled,
  });
}

export function useImportCookies(id: Uuid) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (text: string) => api.post<CookieImport>(`/profiles/${id}/cookies/import`, { text }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["profile", id, "cookie-imports"] }),
  });
}

export function useCancelCookieImport(id: Uuid) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (importId: Uuid) => api.del(`/profiles/${id}/cookies/imports/${importId}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["profile", id, "cookie-imports"] }),
  });
}

/** POST /profiles/{id}/cookies/export: the last saved session's cookies (never cached). */
export function exportCookies(id: Uuid): Promise<CookieExport> {
  return api.post<CookieExport>(`/profiles/${id}/cookies/export`);
}

export function exportProfileBundle(
  id: Uuid,
  opts: { include_proxy?: boolean; passphrase?: string },
): Promise<{ blob: Blob; filename: string | null }> {
  return api.postBlob(`/profiles/${id}/export`, opts);
}

export function useImportProfileBundle() {
  const after = useProfileWrites();
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (opts: {
      file: File;
      passphrase?: string;
      name?: string;
      home_worker_id?: string;
      group_id?: string;
      import_proxy?: boolean;
      allow_direct_egress?: boolean;
    }) => {
      const fd = new FormData();
      fd.append("file", opts.file);
      if (opts.passphrase) fd.append("passphrase", opts.passphrase);
      if (opts.name) fd.append("name", opts.name);
      if (opts.home_worker_id) fd.append("home_worker_id", opts.home_worker_id);
      if (opts.group_id) fd.append("group_id", opts.group_id);
      fd.append("import_proxy", String(opts.import_proxy ?? true));
      if (opts.allow_direct_egress !== undefined) {
        fd.append("allow_direct_egress", String(opts.allow_direct_egress));
      }
      return api.postForm<ProfileImportResponse>("/profiles/import", fd);
    },
    onSuccess: () => {
      after();
      void qc.invalidateQueries({ queryKey: keys.proxiesAll });
    },
  });
}

export function useDeleteProfile(id: Uuid) {
  const after = useProfileWrites();
  return useMutation({
    mutationFn: () => api.del(`/profiles/${id}`),
    onSuccess: () => after(),
  });
}

/**
 * POST /profiles/bulk. One call handles up to 100 ids; each row succeeds or
 * fails on its own and the response lists every row. Callers chunk larger
 * selections and refresh the caches once at the end (useAfterProfileWrite).
 */
export const bulkApi = {
  run: (body: BulkRequest) => api.post<BulkResponse>("/profiles/bulk", body),
};

/** Refresh list, overview, details, groups and proxies after profile writes. */
export function useAfterProfileWrite() {
  return useProfileWrites();
}

export function useRestoreProfile(id: Uuid) {
  const after = useProfileWrites();
  return useMutation({
    mutationFn: () => api.post<ProfileDetail>(`/profiles/${id}/restore`),
    onSuccess: (d) => after(d),
  });
}

// --- runtime: open / close / queue (M2) ---------------------------------------------

const RUNTIME_POLL_MS = 2_000;
const MINE_POLL_MS = 3_000;

export const runtimeApi = {
  open: (id: Uuid, preferredWorkerId?: string | null) =>
    api.post<RuntimeStatus>(`/profiles/${id}/open`, preferredWorkerId ? { preferred_worker_id: preferredWorkerId } : undefined),
  close: (id: Uuid) => api.post<RuntimeStatus>(`/profiles/${id}/close`),
  /** "I am here": keeps my live runtimes from the 30-minute idle close. */
  heartbeat: () => api.post<RuntimeHeartbeat>("/runtimes/heartbeat"),
};

/** Starting, closing, a stop not yet acknowledged, or waiting for a slot. */
export function isRuntimeTransitional(st: RuntimeStatus | undefined): boolean {
  if (!st) return false;
  return st.state === "starting" || st.state === "closing" || st.queued !== null || Boolean(st.runtime?.closing_requested);
}

function statusSig(st: RuntimeStatus): string {
  return `${st.state}|${st.runtime?.id ?? ""}|${st.runtime?.closing_requested ? "c" : ""}|${st.queued ? "q" : ""}`;
}

function sameRef(a: NamedRef | null, b: NamedRef | null): boolean {
  return (a?.id ?? null) === (b?.id ?? null) && (a?.name ?? null) === (b?.name ?? null);
}

type RunRow = Pick<ProfileSummary, "id" | "state" | "pending_operation" | "holder">;

/**
 * The row as the runtime status says it is now. Maintenance carries a
 * pending operation the status does not have, so that one waits for the
 * refetch; every other state has no pending operation.
 */
function patchRow<T extends RunRow>(row: T, st: RuntimeStatus): T {
  if (row.id !== st.profile_id || st.state === "maintenance") return row;
  const holder = st.runtime?.holder ?? null;
  if (row.state === st.state && row.pending_operation === null && sameRef(row.holder, holder)) return row;
  return { ...row, state: st.state, pending_operation: null, holder };
}

function patchList(old: unknown, st: RuntimeStatus): unknown {
  if (typeof old !== "object" || old === null || !Array.isArray((old as ProfileListResponse).items)) return old;
  const list = old as ProfileListResponse;
  let changed = false;
  const items = list.items.map((r) => {
    const next = patchRow(r, st);
    if (next !== r) changed = true;
    return next;
  });
  return changed ? { ...list, items } : old;
}

/**
 * A fresh status from the API: every cached copy of the profile (list pages,
 * palette, detail) shows it at once, then lists, detail, audit, my runtimes
 * and meta (free slots) are refetched.
 */
function applyRuntimeStatus(qc: QueryClient, st: RuntimeStatus, setStatus = true) {
  if (setStatus) qc.setQueryData(keys.runtime(st.profile_id), st);
  qc.setQueriesData({ queryKey: keys.profilesAll }, (old: unknown) => patchList(old, st));
  qc.setQueriesData({ queryKey: ["palette", "profiles"] }, (old: unknown) => patchList(old, st));
  qc.setQueryData<ProfileDetail>(keys.profile(st.profile_id), (old) => (old ? patchRow(old, st) : old));
  // Neither live nor waiting any more: drop it from my list until the refetch.
  if (!st.runtime && !st.queued) {
    qc.setQueryData<MyRuntimes>(keys.runtimesMine, (old) =>
      old && old.items.some((i) => i.id === st.profile_id) ? { ...old, items: old.items.filter((i) => i.id !== st.profile_id) } : old,
    );
  }
  refreshAfterRuntime(qc, st.profile_id);
}

/** `status`: also refetch the runtime status (never from inside its own fetch: that would loop). */
function refreshAfterRuntime(qc: QueryClient, profileId: Uuid, status = false) {
  if (status) void qc.invalidateQueries({ queryKey: keys.runtime(profileId) });
  void qc.invalidateQueries({ queryKey: keys.profilesAll });
  void qc.invalidateQueries({ queryKey: keys.profile(profileId) });
  void qc.invalidateQueries({ queryKey: keys.runtimesMine });
  void qc.invalidateQueries({ queryKey: keys.meta });
}

/** For callers that run open/close outside the hooks (bulk open). */
export function useRuntimeStatusWrites() {
  const qc = useQueryClient();
  return useCallback((st: RuntimeStatus) => applyRuntimeStatus(qc, st), [qc]);
}

/**
 * GET /profiles/{id}/runtime. With `poll`, refetches every 2 s while the
 * profile is starting, closing or queued (`always`: while mounted). When the
 * answer differs from what the screen shows, the rest of the cache follows.
 */
export function useProfileRuntime(
  id: Uuid | undefined,
  {
    poll = false,
    always = false,
    enabled = true,
    pollMs = RUNTIME_POLL_MS,
  }: { poll?: boolean; always?: boolean; enabled?: boolean; pollMs?: number } = {},
) {
  const qc = useQueryClient();
  return useQuery({
    queryKey: keys.runtime(id ?? "none"),
    queryFn: async ({ signal }) => {
      const pid = id as Uuid;
      const prev = qc.getQueryData<RuntimeStatus>(keys.runtime(pid));
      const next = await api.get<RuntimeStatus>(`/profiles/${pid}/runtime`, undefined, signal);
      const detail = qc.getQueryData<ProfileDetail>(keys.profile(pid));
      const changed = prev ? statusSig(prev) !== statusSig(next) : Boolean(detail && patchRow(detail, next) !== detail);
      if (changed) applyRuntimeStatus(qc, next, false);
      return next;
    },
    enabled: Boolean(id) && enabled,
    staleTime: 1_000,
    refetchInterval: (q) => (poll && (always || isRuntimeTransitional(q.state.data)) ? pollMs : false),
  });
}

function mineSig(d: MyRuntimes): Map<Uuid, string> {
  return new Map(d.items.map((i) => [i.id, `${i.lifecycle_state}|${i.runtime_id ?? ""}|${i.queued_since ?? ""}`]));
}

/**
 * GET /runtimes/mine every 5 s: my live and queued profiles, my quota, free
 * slots and online workers. A change (placed, closed, crashed, auto-closed)
 * refetches the profile list, the affected details and meta.
 */
export function useMyRuntimes<T = MyRuntimes>(select?: (d: MyRuntimes) => T) {
  const qc = useQueryClient();
  return useQuery<MyRuntimes, Error, T>({
    queryKey: keys.runtimesMine,
    queryFn: async ({ signal }) => {
      const prev = qc.getQueryData<MyRuntimes>(keys.runtimesMine);
      const next = await api.get<MyRuntimes>("/runtimes/mine", undefined, signal);
      if (prev) {
        const a = mineSig(prev);
        const b = mineSig(next);
        const changed = new Set<Uuid>();
        for (const [k, v] of a) if (b.get(k) !== v) changed.add(k);
        for (const k of b.keys()) if (!a.has(k)) changed.add(k);
        if (changed.size) {
          void qc.invalidateQueries({ queryKey: keys.profilesAll });
          void qc.invalidateQueries({ queryKey: keys.meta });
          for (const k of changed) {
            void qc.invalidateQueries({ queryKey: keys.profile(k) });
            void qc.invalidateQueries({ queryKey: keys.runtime(k) });
          }
        }
      }
      return next;
    },
    staleTime: 2_000,
    refetchInterval: MINE_POLL_MS,
    select,
  });
}

/** POST /profiles/{id}/open: placed on a worker now, or queued for a slot. */
export function useOpenProfile() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (arg: Uuid | { id: Uuid; preferredWorkerId?: string | null }) =>
      typeof arg === "string" ? runtimeApi.open(arg) : runtimeApi.open(arg.id, arg.preferredWorkerId),
    onSuccess: (st) => applyRuntimeStatus(qc, st),
    // Refused (already open, not ready…): what the screen showed was stale.
    onError: (_e, arg) => refreshAfterRuntime(qc, typeof arg === "string" ? arg : arg.id, true),
  });
}

/** POST /profiles/{id}/close: a stop for the worker, or cancels a queued open. */
export function useCloseProfile() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: Uuid) => runtimeApi.close(id),
    onSuccess: (st) => applyRuntimeStatus(qc, st),
    onError: (_e, id) => refreshAfterRuntime(qc, id, true),
  });
}

/** Admin: accept the last committed save of a profile that needs recovery. */
export function useAcceptHead(profileId: Uuid) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: AcceptHeadRequest) => api.post<RuntimeStatus>(`/profiles/${profileId}/accept-head`, body),
    onSuccess: (st) => applyRuntimeStatus(qc, st),
    onError: () => refreshAfterRuntime(qc, profileId, true),
  });
}

/** Admin: the worker that ran this runtime is really powered off. */
export function usePowerOffProof(profileId: Uuid) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ runtimeId, body }: { runtimeId: Uuid; body: PowerOffProofRequest }) =>
      api.post<RuntimeStatus>(`/runtimes/${runtimeId}/power-off-proof`, body),
    onSuccess: (st) => applyRuntimeStatus(qc, st),
    onError: () => refreshAfterRuntime(qc, profileId, true),
  });
}

export function useInjectCredential() {
  return useMutation({
    mutationFn: ({ runtimeId, accountId, field }: { runtimeId: Uuid; accountId: Uuid; field: "login_id" | "password" | "totp" }) =>
      api.post<{ ok: boolean }>(`/runtimes/${runtimeId}/inject-credential`, { account_id: accountId, field }),
  });
}

// --- storage (S3 / Telegram Cloud) ---------------------------------------------

export function useStorageConfig(enabled = true) {
  return useQuery({
    queryKey: ["storage", "config"],
    queryFn: ({ signal }) => api.get<import("./types").StorageConfig>("/storage/config", undefined, signal),
    enabled,
  });
}

export function useUpdateStorageConfig() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { backend?: "s3" | "telegram"; keep_versions?: number; chat_id?: string }) =>
      api.patch<import("./types").StorageConfig>("/storage/config", body),
    onSuccess: (d) => qc.setQueryData(["storage", "config"], d),
  });
}

export function useStartTelegramQr() {
  return useMutation({
    mutationFn: (body: { api_id?: number; api_hash?: string }) =>
      api.post<import("./types").TelegramQrStartResponse>("/storage/telegram/qr/start", body),
  });
}

export function usePollTelegramQr(loginId: string | null, enabled: boolean) {
  return useQuery({
    queryKey: ["storage", "telegram", "qr", loginId],
    queryFn: ({ signal }) => api.get<import("./types").TelegramQrPollResponse>(`/storage/telegram/qr/${loginId}`, undefined, signal),
    enabled: Boolean(loginId) && enabled,
    refetchInterval: 2000,
  });
}

export function useSubmitTelegramPassword() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ loginId, password }: { loginId: string; password: string }) =>
      api.post<import("./types").TelegramQrPollResponse>(`/storage/telegram/qr/${loginId}/password`, { password }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["storage", "config"] }),
  });
}

export function useTestTelegramStorage() {
  return useMutation({
    mutationFn: () => api.post<{ ok: boolean; user_id: number; username: string | null; display_name: string }>("/storage/telegram/test", {}),
  });
}

export function useDisconnectTelegramStorage() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.post<import("./types").StorageConfig>("/storage/telegram/disconnect", {}),
    onSuccess: (d) => qc.setQueryData(["storage", "config"], d),
  });
}

// --- proxies -------------------------------------------------------------------

export function usePresets(enabled = true) {
  return useQuery({
    queryKey: ["presets"],
    queryFn: ({ signal }) => api.get<{ items: MarketplacePreset[] }>("/presets", undefined, signal),
    staleTime: 5 * 60_000,
    enabled,
  });
}

export function useProxies(params: ProxyListParams, enabled = true) {
  return useQuery({
    queryKey: keys.proxies(params),
    queryFn: ({ signal }) => api.get<ProxyListResponse>("/proxies", toQuery(params), signal),
    placeholderData: keepPreviousData,
    staleTime: 15_000,
    enabled,
  });
}

export function useCreateProxy() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: ProxyCreateRequest) => api.post<Proxy>("/proxies", body),
    onSuccess: () => qc.invalidateQueries({ queryKey: keys.proxiesAll }),
  });
}

export function useDeleteProxy() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: Uuid) => api.del(`/proxies/${id}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: keys.proxiesAll }),
  });
}

/** One real egress check (services/proxy_probe.py): exit IP, country, latency. */
export function useCheckProxy() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: Uuid) => api.post<{ proxy: Proxy; check: ProxyCheck; message: string }>(`/proxies/${id}/check`, {}),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: keys.proxiesAll });
      void qc.invalidateQueries({ queryKey: keys.profilesAll });  // rows show the last check
      void qc.invalidateQueries({ queryKey: ["profile"] });
    },
  });
}

/** POST /proxies/probe: measure a pasted proxy line before anything is saved. */
export function useProbeProxyText() {
  return useMutation({
    mutationFn: (text: string) =>
      api.post<{ check: Omit<ProxyCheck, "checked_at"> & { error?: string | null }; message: string }>("/proxies/probe", { text }),
  });
}

export function useCheckProxies() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (ids: Uuid[]) => api.post<ProxyCheckManyResult>("/proxies/check", { ids }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: keys.proxiesAll });
      void qc.invalidateQueries({ queryKey: keys.profilesAll });
      void qc.invalidateQueries({ queryKey: ["profile"] });
    },
  });
}

/** Hand free proxies to profiles, one per profile (DB-enforced). */
export function useAssignProxies() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { profile_ids: Uuid[]; proxy_ids?: Uuid[]; prefer_country?: boolean }) =>
      api.post<ProxyAssignResult>("/proxies/assign", body),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: keys.proxiesAll });
      void qc.invalidateQueries({ queryKey: keys.profilesAll });
      void qc.invalidateQueries({ queryKey: ["profile"] });
    },
  });
}

/** Set timezone + locale from the profile's measured proxy exit. */
export function useAlignProfileGeo() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (profileId: Uuid) => api.post<ProfileSummary>(`/profiles/${profileId}/align-geo`, {}),
    onSuccess: (profile) => {
      void qc.invalidateQueries({ queryKey: keys.profile(profile.id) });
      void qc.invalidateQueries({ queryKey: keys.profilesAll });
      void qc.invalidateQueries({ queryKey: ["overview"] });
    },
  });
}

/** Admin: update timezone and/or locale of a closed profile. */
export function useUpdateProfileLocation() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ profileId, ...body }: { profileId: Uuid; timezone?: string; locale?: string }) =>
      api.patch<ProfileDetail>(`/profiles/${profileId}/location`, body),
    onSuccess: (profile) => {
      void qc.invalidateQueries({ queryKey: keys.profile(profile.id) });
      void qc.invalidateQueries({ queryKey: keys.profilesAll });
      void qc.invalidateQueries({ queryKey: ["overview"] });
    },
  });
}

/** Attach or replace the proxy of a closed profile (audited server-side). */
export function useSetProfileProxy() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ profileId, proxyId }: { profileId: Uuid; proxyId?: Uuid }) =>
      api.post<ProfileDetail>(`/profiles/${profileId}/proxy`, { proxy_id: proxyId }),
    onSuccess: (profile) => {
      qc.setQueryData(keys.profile(profile.id), profile);
      void qc.invalidateQueries({ queryKey: keys.profile(profile.id) });
      void qc.invalidateQueries({ queryKey: keys.profilesAll });
      void qc.invalidateQueries({ queryKey: keys.proxiesAll });
    },
  });
}

// --- audit ---------------------------------------------------------------------

export function useAudit(params: AuditListParams) {
  return useQuery({
    queryKey: keys.audit(params),
    queryFn: ({ signal }) => api.get<AuditListResponse>("/audit", toQuery(params), signal),
    placeholderData: keepPreviousData,
    staleTime: 10_000,
  });
}

// --- vault ---------------------------------------------------------------------

export function useAccounts(profileId: Uuid, enabled = true) {
  return useQuery({
    queryKey: keys.accounts(profileId),
    queryFn: ({ signal }) => api.get<AccountListResponse>(`/profiles/${profileId}/accounts`, undefined, signal),
    select: (d) => d.items,
    enabled,
  });
}

function useAccountWrites(profileId: Uuid) {
  const qc = useQueryClient();
  return () => {
    void qc.invalidateQueries({ queryKey: keys.accounts(profileId) });
    void qc.invalidateQueries({ queryKey: keys.profileAudit(profileId) });
  };
}

export function useAddAccount(profileId: Uuid) {
  const after = useAccountWrites(profileId);
  return useMutation({
    mutationFn: (body: AccountCreateRequest) => api.post<Account>(`/profiles/${profileId}/accounts`, body),
    onSuccess: after,
    // The request carried write-only secrets: do not keep it around.
    gcTime: 0,
  });
}

export function usePatchAccount(profileId: Uuid) {
  const after = useAccountWrites(profileId);
  return useMutation({
    mutationFn: ({ id, body }: { id: Uuid; body: AccountPatchRequest }) => api.patch<Account>(`/accounts/${id}`, body),
    onSuccess: after,
    gcTime: 0,
  });
}

export function useUnbindAccount(profileId: Uuid) {
  const after = useAccountWrites(profileId);
  return useMutation({ mutationFn: (id: Uuid) => api.del(`/accounts/${id}`), onSuccess: after });
}

export function useSetLoginStatus(profileId: Uuid) {
  const after = useAccountWrites(profileId);
  return useMutation({
    mutationFn: ({ id, state }: { id: Uuid; state: LoginState }) =>
      api.put<{ state: LoginState }>(`/accounts/${id}/login-status`, { state }),
    onSuccess: after,
  });
}

/**
 * Plaintext reads go straight through the client, not React Query, so the
 * value is never cached. Callers use it at once and drop it.
 */
export const vaultApi = {
  revealPassword: (accountId: Uuid) => api.post<RevealedPassword>(`/vault/accounts/${accountId}/reveal-password`),
  currentTotp: (accountId: Uuid) => api.get<CurrentTotp>(`/vault/accounts/${accountId}/current-totp`),
};

// --- snapshots & trash purge ---------------------------------------------------

export function useProfileSnapshots(profileId: Uuid, enabled = true) {
  return useQuery({
    queryKey: keys.profileSnapshots(profileId),
    queryFn: ({ signal }) => api.get<ProfileSnapshotListResponse>(`/profiles/${profileId}/snapshots`, undefined, signal),
    select: (d) => d.items,
    staleTime: 15_000,
    enabled,
  });
}

export function useEmptyTrash() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.post<EmptyTrashResponse>("/profiles/trash/empty", {}),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: keys.profilesAll });
      void qc.invalidateQueries({ queryKey: keys.overview });
    },
  });
}

// --- desktop installers --------------------------------------------------------

export interface ClientInstallerItem {
  id: string;
  label: string;
  filename: string;
  size: number;
  download_url: string;
}

export function formatInstallerMb(bytes: number): string {
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function useClientInstallers(enabled = true) {
  return useQuery({
    queryKey: ["client-installers"],
    queryFn: ({ signal }) => api.get<{ items: ClientInstallerItem[] }>("/client/installers", undefined, signal),
    select: (d) => d.items,
    staleTime: 5 * 60_000,
    enabled,
  });
}
