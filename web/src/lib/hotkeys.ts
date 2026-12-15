import { useEffect, useRef } from "react";

/** True while the user is typing (inputs, textareas, selects, contenteditable, comboboxes). */
export function isTypingTarget(t: EventTarget | null): boolean {
  if (!(t instanceof HTMLElement)) return false;
  if (t.isContentEditable) return true;
  const tag = t.tagName;
  if (tag === "TEXTAREA" || tag === "SELECT") return true;
  if (tag === "INPUT") {
    const type = (t as HTMLInputElement).type;
    return !["checkbox", "radio", "button", "submit", "reset", "range", "color"].includes(type);
  }
  return t.getAttribute("role") === "combobox" || t.closest("[cmdk-root]") !== null;
}

/** A modal (dialog/sheet with an overlay) or a menu is open: page shortcuts pause. */
export function isModalOpen(): boolean {
  return (
    document.querySelector('.overlay[data-state="open"]') !== null ||
    document.querySelector('[role="menu"][data-state="open"]') !== null ||
    document.querySelector('[role="listbox"][data-state="open"]') !== null
  );
}

export const IS_MAC = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
export const MOD_LABEL = IS_MAC ? "⌘" : "Ctrl";

export interface HotkeyMap {
  [key: string]: (e: KeyboardEvent) => void;
}

/**
 * Single-key shortcuts ("/", "n", "j", "?"…) that never fire while typing or
 * while a modal is open. `mod+k` style keys are matched separately and fire
 * everywhere (they do not type characters).
 */
export function useHotkeys(map: HotkeyMap, enabled = true) {
  const ref = useRef(map);
  ref.current = map;
  useEffect(() => {
    if (!enabled) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.isComposing) return;
      const mod = e.metaKey || e.ctrlKey;
      if (mod && !e.altKey) {
        const handler = ref.current[`mod+${e.key.toLowerCase()}`];
        if (handler) {
          e.preventDefault();
          handler(e);
        }
        return;
      }
      if (e.altKey || e.metaKey || e.ctrlKey) return;
      if (isTypingTarget(e.target)) return;
      const key = e.key === "Escape" ? "Escape" : e.key === "Enter" ? "Enter" : e.key;
      const handler = ref.current[key];
      if (!handler) return;
      if (isModalOpen()) return;
      handler(e);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [enabled]);
}
