/** Initials + a stable palette slot (0–7) for name-based avatars. */

export function initials(name: string): string {
  const words = name
    .replace(/\(.*?\)/g, "")
    .replace(/[·_\-.]+/g, " ")
    .trim()
    .split(/\s+/)
    .filter(Boolean);
  // Counters ("fx-cam-0001", "Nhóm A 007") say nothing about who/what it is.
  const named = words.filter((w) => !/^\d+$/.test(w));
  const parts = named.length ? named : words;
  if (parts.length === 0) return "?";
  const first = parts[0] ?? "";
  if (parts.length === 1) return first.slice(0, 2).toUpperCase();
  const last = parts[parts.length - 1] ?? "";
  return ((first[0] ?? "") + (last[0] ?? "")).toUpperCase();
}

/** FNV-1a over the name: same name, same color, everywhere. */
export function paletteSlot(name: string): number {
  let h = 0x811c9dc5;
  for (let i = 0; i < name.length; i++) {
    h ^= name.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  return (h >>> 0) % 8;
}
