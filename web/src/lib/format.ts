/*
 * Date/number formatting for Vietnamese UI. Dates are always day/month order
 * ("29/09/2026 05:34") built from parts, so the result does not depend on how
 * a browser's vi-VN locale orders time and date.
 */
const partsFmt = new Intl.DateTimeFormat("vi-VN", {
  day: "2-digit",
  month: "2-digit",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hourCycle: "h23",
});
const zoneFmt = new Intl.DateTimeFormat("vi-VN", { timeZoneName: "short" });
const relFmt = new Intl.RelativeTimeFormat("vi", { numeric: "auto" });
const numberFmt = new Intl.NumberFormat("vi-VN");

function parse(iso: string | null | undefined): Date | null {
  if (!iso) return null;
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? null : d;
}

interface Parts {
  day: string;
  month: string;
  year: string;
  hour: string;
  minute: string;
  second: string;
}

function parts(d: Date): Parts {
  const out: Record<string, string> = {};
  for (const p of partsFmt.formatToParts(d)) out[p.type] = p.value;
  return {
    day: out.day ?? "",
    month: out.month ?? "",
    year: out.year ?? "",
    hour: out.hour ?? "",
    minute: out.minute ?? "",
    second: out.second ?? "",
  };
}

/** 29/09/2026 05:34 */
export function formatDateTime(iso: string | null | undefined): string {
  const d = parse(iso);
  if (!d) return "—";
  const p = parts(d);
  return `${p.day}/${p.month}/${p.year} ${p.hour}:${p.minute}`;
}

/** Full timestamp for title/tooltips: 29/09/2026 05:34:10 GMT+7 */
export function formatFull(iso: string | null | undefined): string {
  const d = parse(iso);
  if (!d) return "";
  const p = parts(d);
  const zone = zoneFmt.formatToParts(d).find((x) => x.type === "timeZoneName")?.value ?? "";
  return `${p.day}/${p.month}/${p.year} ${p.hour}:${p.minute}:${p.second}${zone ? ` ${zone}` : ""}`;
}

/** Compact for tables: "29/09 05:34" this year, "29/09/2025" otherwise. */
export function formatShort(iso: string | null | undefined): string {
  const d = parse(iso);
  if (!d) return "—";
  const p = parts(d);
  return d.getFullYear() === new Date().getFullYear() ? `${p.day}/${p.month} ${p.hour}:${p.minute}` : `${p.day}/${p.month}/${p.year}`;
}

/** "5 phút trước", "hôm qua"… (lowercase, so it reads inside a sentence: "Lưu hôm qua"). */
export function formatRelative(iso: string | null | undefined, now: number = Date.now()): string {
  const s = relativeRaw(iso, now);
  return s.charAt(0).toLocaleLowerCase("vi") + s.slice(1);
}

function relativeRaw(iso: string | null | undefined, now: number): string {
  const d = parse(iso);
  if (!d) return "—";
  const diffS = Math.round((d.getTime() - now) / 1000);
  const abs = Math.abs(diffS);
  if (abs < 45) return "vừa xong";
  if (abs < 45 * 60) return relFmt.format(Math.round(diffS / 60), "minute");
  if (abs < 22 * 3600) return relFmt.format(Math.round(diffS / 3600), "hour");
  if (abs < 26 * 86400) return relFmt.format(Math.round(diffS / 86400), "day");
  if (abs < 320 * 86400) return relFmt.format(Math.round(diffS / (30 * 86400)), "month");
  return relFmt.format(Math.round(diffS / (365 * 86400)), "year");
}

export function formatNumber(n: number): string {
  return numberFmt.format(n);
}
