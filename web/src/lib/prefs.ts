/*
 * UI preferences only (theme, density, page size, columns, saved views,
 * create templates…). Never secrets, never proxy data, never tokens.
 * Storage may be unavailable (private mode, blocked site data): every access
 * is wrapped and the UI falls back to defaults.
 */
const PREFIX = "profilehub.ui.";

export function readPref<T>(key: string, fallback: T, validate: (v: unknown) => v is T): T {
  try {
    const raw = window.localStorage.getItem(PREFIX + key);
    if (raw === null) return fallback;
    const parsed: unknown = JSON.parse(raw);
    return validate(parsed) ? parsed : fallback;
  } catch {
    return fallback;
  }
}

export function writePref(key: string, value: unknown): void {
  try {
    window.localStorage.setItem(PREFIX + key, JSON.stringify(value));
  } catch {
    /* storage unavailable: keep the in-memory value only */
  }
}

export function clearPrefs(): void {
  try {
    const keys: string[] = [];
    for (let i = 0; i < window.localStorage.length; i++) {
      const k = window.localStorage.key(i);
      if (k && k.startsWith(PREFIX)) keys.push(k);
    }
    keys.forEach((k) => window.localStorage.removeItem(k));
  } catch {
    /* ignore */
  }
  try {
    const keys: string[] = [];
    for (let i = 0; i < window.sessionStorage.length; i++) {
      const k = window.sessionStorage.key(i);
      if (k && k.startsWith(PREFIX)) keys.push(k);
    }
    keys.forEach((k) => window.sessionStorage.removeItem(k));
  } catch {
    /* ignore */
  }
}

/** Per-tab flags (e.g. the fixture banner dismissed for this session). */
export function readSessionFlag(key: string): boolean {
  try {
    return window.sessionStorage.getItem(PREFIX + key) === "1";
  } catch {
    return false;
  }
}

export function writeSessionFlag(key: string, on: boolean): void {
  try {
    if (on) window.sessionStorage.setItem(PREFIX + key, "1");
    else window.sessionStorage.removeItem(PREFIX + key);
  } catch {
    /* ignore */
  }
}

export const PAGE_SIZES = [25, 50, 100] as const;
export type PageSize = (typeof PAGE_SIZES)[number];

export function isPageSize(v: unknown): v is PageSize {
  return v === 25 || v === 50 || v === 100;
}

export const isString = (v: unknown): v is string => typeof v === "string";
export const isBool = (v: unknown): v is boolean => typeof v === "boolean";

export function oneOf<T extends string>(values: readonly T[]) {
  return (v: unknown): v is T => typeof v === "string" && (values as readonly string[]).includes(v);
}

export function isStringArray(v: unknown): v is string[] {
  return Array.isArray(v) && v.every((x) => typeof x === "string");
}

// --- saved views ("Chế độ xem của tôi") --------------------------------------------

export interface SavedView {
  id: string;
  name: string;
  /** URL query string of /profiles (no page, no secrets). */
  query: string;
}

const SAVED_VIEWS = "profiles.savedViews";

function isSavedViews(v: unknown): v is SavedView[] {
  return (
    Array.isArray(v) &&
    v.every(
      (x) =>
        typeof x === "object" &&
        x !== null &&
        typeof (x as SavedView).id === "string" &&
        typeof (x as SavedView).name === "string" &&
        typeof (x as SavedView).query === "string",
    )
  );
}

export function readSavedViews(): SavedView[] {
  return readPref<SavedView[]>(SAVED_VIEWS, [], isSavedViews);
}

export function writeSavedViews(views: SavedView[]): void {
  writePref(SAVED_VIEWS, views.slice(0, 30));
}

export function newId(): string {
  try {
    return crypto.randomUUID();
  } catch {
    return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
  }
}
