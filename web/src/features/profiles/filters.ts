/*
 * Profile list filters live in the URL query string (shareable, back/forward
 * friendly, used by sidebar, stat strip, toolbar chips and saved views).
 * The API accepts one value per filter parameter.
 */
import { useCallback, useMemo, useSyncExternalStore } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import {
  LIFECYCLE_STATES,
  PROFILE_VIEWS,
  type EngineId,
  type LifecycleState,
  type ProfileListParams,
  type ProfileSort,
  type ProfileView,
  type TargetOs,
} from "../../api/types";
import { ENGINE_IDS, TARGET_OS_IDS } from "../../lib/labels";
import { isPageSize, newId, readPref, readSavedViews, writePref, writeSavedViews, type PageSize, type SavedView } from "../../lib/prefs";

export const SORTS: readonly ProfileSort[] = [
  "name",
  "-name",
  "updated",
  "-updated",
  "last_commit",
  "-last_commit",
  "state",
  "engine",
  "created",
  "-created",
];
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const PLATFORM_RE = /^[a-z0-9][a-z0-9_.-]{0,39}$/;
const PAGE_SIZE_PREF = "profiles.pageSize";

export interface ProfileFilters {
  q: string;
  view: ProfileView;
  engine?: EngineId;
  state?: LifecycleState;
  group_id?: string;
  ungrouped: boolean;
  assignee_id?: string;
  tag?: string;
  platform?: string;
  target_os?: TargetOs;
  trash: boolean;
  sort: ProfileSort;
  page: number;
  page_size: PageSize;
}

export type FilterKey = "q" | "view" | "engine" | "state" | "group_id" | "assignee_id" | "tag" | "platform" | "target_os";

export function parseFilters(sp: URLSearchParams): ProfileFilters {
  const engine = sp.get("engine");
  const state = sp.get("state");
  const sort = sp.get("sort");
  const view = sp.get("view");
  const group = sp.get("group_id");
  const assignee = sp.get("assignee_id");
  const os = sp.get("target_os");
  const platform = (sp.get("platform") ?? "").trim().toLowerCase();
  const pageNum = Number.parseInt(sp.get("page") ?? "1", 10);
  const sizeNum = Number.parseInt(sp.get("page_size") ?? "", 10);
  const tag = (sp.get("tag") ?? "").trim().slice(0, 40);
  return {
    q: (sp.get("q") ?? "").slice(0, 120),
    view: PROFILE_VIEWS.includes(view as ProfileView) ? (view as ProfileView) : "all",
    engine: ENGINE_IDS.includes(engine as EngineId) ? (engine as EngineId) : undefined,
    state: LIFECYCLE_STATES.includes(state as LifecycleState) ? (state as LifecycleState) : undefined,
    group_id: group && UUID_RE.test(group) ? group : undefined,
    ungrouped: !(group && UUID_RE.test(group)) && sp.get("ungrouped") === "1",
    assignee_id: assignee && UUID_RE.test(assignee) ? assignee : undefined,
    tag: tag || undefined,
    platform: PLATFORM_RE.test(platform) ? platform : undefined,
    target_os: TARGET_OS_IDS.includes(os as TargetOs) ? (os as TargetOs) : undefined,
    trash: sp.get("trash") === "1",
    sort: SORTS.includes(sort as ProfileSort) ? (sort as ProfileSort) : "name",
    page: Number.isFinite(pageNum) && pageNum >= 1 ? pageNum : 1,
    page_size: isPageSize(sizeNum) ? sizeNum : readPref<PageSize>(PAGE_SIZE_PREF, 50, isPageSize),
  };
}

export function serializeFilters(f: ProfileFilters, { withPage = true }: { withPage?: boolean } = {}): URLSearchParams {
  const sp = new URLSearchParams();
  if (f.trash) sp.set("trash", "1");
  if (f.view !== "all") sp.set("view", f.view);
  if (f.group_id) sp.set("group_id", f.group_id);
  else if (f.ungrouped) sp.set("ungrouped", "1");
  if (f.platform) sp.set("platform", f.platform);
  if (f.engine) sp.set("engine", f.engine);
  if (f.state) sp.set("state", f.state);
  if (f.target_os) sp.set("target_os", f.target_os);
  if (f.assignee_id) sp.set("assignee_id", f.assignee_id);
  if (f.tag) sp.set("tag", f.tag);
  if (f.q) sp.set("q", f.q);
  if (f.sort !== "name") sp.set("sort", f.sort);
  if (withPage && f.page > 1) sp.set("page", String(f.page));
  if (withPage) sp.set("page_size", String(f.page_size));
  return sp;
}

export function toApiParams(f: ProfileFilters): ProfileListParams {
  return {
    q: f.q.trim() || undefined,
    view: f.view !== "all" ? f.view : undefined,
    engine: f.engine,
    state: f.state,
    group_id: f.group_id,
    ungrouped: f.ungrouped || undefined,
    assignee_id: f.assignee_id,
    tag: f.tag,
    platform: f.platform,
    target_os: f.target_os,
    trash: f.trash || undefined,
    sort: f.sort,
    page: f.page,
    page_size: f.page_size,
  };
}

export function hasAnyFilter(f: ProfileFilters): boolean {
  return Boolean(
    f.q.trim() || f.view !== "all" || f.engine || f.state || f.group_id || f.ungrouped || f.assignee_id || f.tag || f.platform || f.target_os,
  );
}

/** Same filters with everything cleared except trash, sort and page size. */
export function clearedFilters(f: ProfileFilters, trash = f.trash): ProfileFilters {
  return { q: "", view: "all", ungrouped: false, trash, sort: f.sort, page: 1, page_size: f.page_size };
}

export function isProfilesPath(pathname: string): boolean {
  return pathname === "/profiles" || pathname.startsWith("/profiles/");
}

function currentFilters(): ProfileFilters {
  return parseFilters(new URLSearchParams(isProfilesPath(window.location.pathname) ? window.location.search : ""));
}

/**
 * Filters read from the current URL, plus helpers that write them back.
 * Works from anywhere (sidebar, palette): writing always targets /profiles
 * and closes the quick panel when the filter set changes.
 */
export function useProfileFilters() {
  const location = useLocation();
  const navigate = useNavigate();
  const onProfiles = isProfilesPath(location.pathname);
  const sp = useMemo(() => new URLSearchParams(onProfiles ? location.search : ""), [location.search, onProfiles]);
  const filters = useMemo(() => parseFilters(sp), [sp]);

  const go = useCallback(
    (next: ProfileFilters, keepPanel = false) => {
      const search = serializeFilters(next).toString();
      const pathname = keepPanel ? location.pathname : "/profiles";
      navigate({ pathname, search: search ? `?${search}` : "" }, { replace: location.pathname === pathname });
    },
    [location.pathname, navigate],
  );

  const update = useCallback(
    (patch: Partial<ProfileFilters>) => {
      const cur = currentFilters();
      const next: ProfileFilters = { ...cur, ...patch };
      // Any change other than paging/sorting starts from page 1.
      if (!("page" in patch)) next.page = 1;
      if (patch.page_size) writePref(PAGE_SIZE_PREF, patch.page_size);
      const pagingOnly = Object.keys(patch).every((k) => k === "page" || k === "page_size" || k === "sort");
      go(next, pagingOnly);
    },
    [go],
  );

  const replace = useCallback((next: ProfileFilters) => go({ ...next, page: 1 }), [go]);

  const clear = useCallback(() => {
    go(clearedFilters(currentFilters()));
  }, [go]);

  return {
    filters,
    update,
    replace,
    clear,
    hasFilters: hasAnyFilter(filters),
    search: onProfiles ? sp.toString() : "",
    onProfiles,
  };
}

// --- saved views store (localStorage, shared by toolbar + sidebar) -----------------

let savedCache: SavedView[] | null = null;
const listeners = new Set<() => void>();

function getSaved(): SavedView[] {
  savedCache ??= readSavedViews();
  return savedCache;
}

function setSaved(next: SavedView[]) {
  savedCache = next;
  writeSavedViews(next);
  listeners.forEach((l) => l());
}

export function useSavedViews() {
  const views = useSyncExternalStore(
    (cb) => {
      listeners.add(cb);
      return () => listeners.delete(cb);
    },
    getSaved,
    getSaved,
  );
  const save = useCallback((name: string, f: ProfileFilters) => {
    const query = serializeFilters({ ...f, page: 1 }, { withPage: false }).toString();
    const view: SavedView = { id: newId(), name: name.trim().slice(0, 40), query };
    setSaved([...getSaved().filter((v) => v.name !== view.name), view]);
    return view;
  }, []);
  const remove = useCallback((id: string) => setSaved(getSaved().filter((v) => v.id !== id)), []);
  return { views, save, remove };
}

export function resetSavedViewsCache() {
  savedCache = null;
  listeners.forEach((l) => l());
}
