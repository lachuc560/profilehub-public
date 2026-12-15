import type { JsonValue } from "../api/types";

/** Tags from "a, b\nc": trimmed, unique, max 20 × 40 chars (same rule as the API). */
export function parseTags(text: string): string[] {
  return cleanTags(text.split(/[,\n]/));
}

export function cleanTags(tags: string[]): string[] {
  return Array.from(new Set(tags.map((t) => t.trim().slice(0, 40)).filter(Boolean))).slice(0, 20);
}

/** Lowercase, no Vietnamese diacritics: for client-side matching only. */
export function fold(s: string): string {
  return s
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "")
    .replace(/đ/g, "d")
    .replace(/Đ/g, "D")
    .toLowerCase();
}

/** "key: value · key: value" for audit details, skipping nested objects. */
export function summarizeDetails(details: Record<string, JsonValue>): string {
  const parts: string[] = [];
  for (const [k, v] of Object.entries(details)) {
    if (v === null || v === undefined) continue;
    if (typeof v === "object") {
      if (Array.isArray(v)) parts.push(`${k}: ${v.map((x) => (typeof x === "object" ? "…" : String(x))).join(", ")}`);
      continue;
    }
    const text = v === "[redacted]" ? "[ẩn]" : String(v);
    parts.push(`${k}: ${text.length > 60 ? `${text.slice(0, 57)}…` : text}`);
  }
  return parts.join(" · ");
}

/** "Nhóm A 007" style counter, zero-padded to 3 digits. */
/** One page per line (or comma separated), blanks dropped: the server checks and normalises them. */
export function splitUrls(text: string): string[] {
  return text
    .split(/[\n,]+/)
    .map((u) => u.trim())
    .filter(Boolean);
}

export function padCounter(n: number): string {
  return String(Math.max(1, n)).padStart(3, "0");
}
