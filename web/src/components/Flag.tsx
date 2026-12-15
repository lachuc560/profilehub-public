import { Globe } from "lucide-react";
import { cx } from "../lib/cx";

/*
 * Country flags from the local flag-icons package (MIT). SVG files are
 * bundled as separate static assets and loaded only when a flag is shown;
 * Windows does not render flag emoji, so emoji are never used.
 */
const FILES = import.meta.glob<string>("/node_modules/flag-icons/flags/4x3/*.svg", {
  eager: true,
  query: "?url",
  import: "default",
});

const URLS = new Map<string, string>();
for (const [path, url] of Object.entries(FILES)) {
  const code = path.slice(path.lastIndexOf("/") + 1, -4).toUpperCase();
  URLS.set(code, url);
}

export function hasFlag(code: string | null | undefined): boolean {
  return Boolean(code && URLS.has(code.toUpperCase()));
}

/** Decorative flag (the country code/name is always shown as text next to it). */
export function Flag({ code, className }: { code: string | null | undefined; className?: string }) {
  const url = code ? URLS.get(code.toUpperCase()) : undefined;
  if (!url) return <Globe className={cx("flag flag--unknown", className)} aria-hidden />;
  return <img className={cx("flag", className)} src={url} alt="" aria-hidden width={18} height={13.5} loading="lazy" decoding="async" />;
}
