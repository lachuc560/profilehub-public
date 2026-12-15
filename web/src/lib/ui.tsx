/*
 * App-wide UI state: theme, density, time format, sidebar rail, and the
 * global sheets/dialogs (create profile, command palette, shortcuts) that can
 * be opened from anywhere (topbar, palette, keyboard).
 * Preferences persist in localStorage (UI prefs only).
 */
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { clearPrefs, isBool, oneOf, readPref, writePref } from "./prefs";

export type ThemePref = "light" | "dark" | "system";
export type Density = "comfortable" | "compact";
export type TimeMode = "relative" | "absolute";

const THEMES = ["light", "dark", "system"] as const;
const DENSITIES = ["comfortable", "compact"] as const;
const TIME_MODES = ["relative", "absolute"] as const;

export const THEME_LABEL: Record<ThemePref, string> = { light: "Sáng", dark: "Tối", system: "Theo hệ thống" };
export const DENSITY_LABEL: Record<Density, string> = { comfortable: "Thoải mái", compact: "Gọn" };
export const TIME_MODE_LABEL: Record<TimeMode, string> = { relative: "Tương đối (3 giờ trước)", absolute: "Chính xác (29/09 05:34)" };

interface UiContextValue {
  theme: ThemePref;
  resolvedTheme: "light" | "dark";
  setTheme: (t: ThemePref) => void;
  density: Density;
  setDensity: (d: Density) => void;
  timeMode: TimeMode;
  setTimeMode: (m: TimeMode) => void;
  sidebarCollapsed: boolean;
  setSidebarCollapsed: (v: boolean) => void;
  createOpen: boolean;
  setCreateOpen: (v: boolean) => void;
  batchOpen: boolean;
  setBatchOpen: (v: boolean) => void;
  importOpen: boolean;
  setImportOpen: (v: boolean) => void;
  paletteOpen: boolean;
  setPaletteOpen: (v: boolean) => void;
  shortcutsOpen: boolean;
  setShortcutsOpen: (v: boolean) => void;
  resetPrefs: () => void;
}

const UiContext = createContext<UiContextValue | null>(null);

export function useUi(): UiContextValue {
  const v = useContext(UiContext);
  if (!v) throw new Error("useUi outside UiProvider");
  return v;
}

function systemDark(): boolean {
  try {
    return window.matchMedia("(prefers-color-scheme: dark)").matches;
  } catch {
    return false;
  }
}

export function UiProvider({ children }: { children: ReactNode }) {
  const [theme, setThemeState] = useState<ThemePref>(() => readPref("theme", "system", oneOf(THEMES)));
  const [density, setDensityState] = useState<Density>(() => readPref("density", "comfortable", oneOf(DENSITIES)));
  const [timeMode, setTimeModeState] = useState<TimeMode>(() => readPref("timeMode", "relative", oneOf(TIME_MODES)));
  const [sidebarCollapsed, setCollapsedState] = useState<boolean>(() => readPref("sidebarCollapsed", false, isBool));
  const [sysDark, setSysDark] = useState(systemDark);
  const [createOpen, setCreateOpen] = useState(false);
  const [batchOpen, setBatchOpen] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);

  useEffect(() => {
    let mq: MediaQueryList | null = null;
    try {
      mq = window.matchMedia("(prefers-color-scheme: dark)");
    } catch {
      return;
    }
    const on = () => setSysDark(mq?.matches ?? false);
    mq.addEventListener("change", on);
    return () => mq?.removeEventListener("change", on);
  }, []);

  useEffect(() => {
    const root = document.documentElement;
    if (theme === "system") root.removeAttribute("data-theme");
    else root.setAttribute("data-theme", theme);
  }, [theme]);

  useEffect(() => {
    const root = document.documentElement;
    if (density === "compact") root.setAttribute("data-density", "compact");
    else root.removeAttribute("data-density");
  }, [density]);

  const setTheme = useCallback((t: ThemePref) => {
    setThemeState(t);
    writePref("theme", t);
  }, []);
  const setDensity = useCallback((d: Density) => {
    setDensityState(d);
    writePref("density", d);
  }, []);
  const setTimeMode = useCallback((m: TimeMode) => {
    setTimeModeState(m);
    writePref("timeMode", m);
  }, []);
  const setSidebarCollapsed = useCallback((v: boolean) => {
    setCollapsedState(v);
    writePref("sidebarCollapsed", v);
  }, []);
  const resetPrefs = useCallback(() => {
    clearPrefs();
    setThemeState("system");
    setDensityState("comfortable");
    setTimeModeState("relative");
    setCollapsedState(false);
  }, []);

  const resolvedTheme: "light" | "dark" = theme === "system" ? (sysDark ? "dark" : "light") : theme;

  const value = useMemo<UiContextValue>(
    () => ({
      theme,
      resolvedTheme,
      setTheme,
      density,
      setDensity,
      timeMode,
      setTimeMode,
      sidebarCollapsed,
      setSidebarCollapsed,
      createOpen,
      setCreateOpen,
      batchOpen,
      setBatchOpen,
      importOpen,
      setImportOpen,
      paletteOpen,
      setPaletteOpen,
      shortcutsOpen,
      setShortcutsOpen,
      resetPrefs,
    }),
    [
      theme,
      resolvedTheme,
      setTheme,
      density,
      setDensity,
      timeMode,
      setTimeMode,
      sidebarCollapsed,
      setSidebarCollapsed,
      createOpen,
      batchOpen,
      importOpen,
      paletteOpen,
      shortcutsOpen,
      resetPrefs,
    ],
  );
  return <UiContext.Provider value={value}>{children}</UiContext.Provider>;
}
