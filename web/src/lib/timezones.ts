/*
 * IANA timezone list, built locally (no network). Browsers expose
 * Intl.supportedValuesOf("timeZone"); Chromium returns some legacy CLDR ids
 * (Asia/Saigon, Asia/Calcutta…), mapped here to their current IANA names.
 * The server validates against the tz database (bad_timezone).
 */

const LEGACY_TO_IANA: Record<string, string> = {
  "Asia/Saigon": "Asia/Ho_Chi_Minh",
  "Asia/Calcutta": "Asia/Kolkata",
  "Asia/Katmandu": "Asia/Kathmandu",
  "Asia/Rangoon": "Asia/Yangon",
  "Europe/Kiev": "Europe/Kyiv",
  "America/Buenos_Aires": "America/Argentina/Buenos_Aires",
  "America/Catamarca": "America/Argentina/Catamarca",
  "America/Cordoba": "America/Argentina/Cordoba",
  "America/Jujuy": "America/Argentina/Jujuy",
  "America/Mendoza": "America/Argentina/Mendoza",
  "America/Indianapolis": "America/Indiana/Indianapolis",
  "America/Louisville": "America/Kentucky/Louisville",
  "America/Godthab": "America/Nuuk",
  "Atlantic/Faeroe": "Atlantic/Faroe",
  "Pacific/Truk": "Pacific/Chuuk",
  "Pacific/Ponape": "Pacific/Pohnpei",
  "Pacific/Enderbury": "Pacific/Kanton",
  "Africa/Asmera": "Africa/Asmara",
};

export const POPULAR_TIMEZONES = [
  "Asia/Ho_Chi_Minh",
  "Asia/Bangkok",
  "Asia/Singapore",
  "Asia/Jakarta",
  "Asia/Manila",
  "Asia/Kuala_Lumpur",
  "Asia/Hong_Kong",
  "Asia/Shanghai",
  "Asia/Taipei",
  "Asia/Tokyo",
  "Asia/Seoul",
  "Asia/Kolkata",
  "Asia/Dubai",
  "Europe/London",
  "Europe/Paris",
  "Europe/Berlin",
  "America/New_York",
  "America/Chicago",
  "America/Denver",
  "America/Los_Angeles",
  "America/Sao_Paulo",
  "Australia/Sydney",
  "UTC",
];

export const DEFAULT_TIMEZONE = "Asia/Ho_Chi_Minh";

let cache: string[] | null = null;

export function allTimezones(): string[] {
  if (cache) return cache;
  let list: string[] = [];
  try {
    const intl = Intl as unknown as { supportedValuesOf?: (key: string) => string[] };
    list = intl.supportedValuesOf ? intl.supportedValuesOf("timeZone") : [];
  } catch {
    list = [];
  }
  const set = new Set<string>(POPULAR_TIMEZONES);
  for (const tz of list) set.add(LEGACY_TO_IANA[tz] ?? tz);
  cache = Array.from(set).sort((a, b) => a.localeCompare(b));
  return cache;
}

/** "+07:00" for a zone right now, or "" if the browser cannot tell. */
export function utcOffset(tz: string, at: Date = new Date()): string {
  try {
    const parts = new Intl.DateTimeFormat("en-US", { timeZone: tz, timeZoneName: "longOffset" }).formatToParts(at);
    const name = parts.find((p) => p.type === "timeZoneName")?.value ?? "";
    if (name === "GMT") return "+00:00";
    return name.replace("GMT", "");
  } catch {
    return "";
  }
}

export const LOCALE_SUGGESTIONS = [
  { value: "vi-VN", label: "Tiếng Việt (Việt Nam)" },
  { value: "en-US", label: "English (United States)" },
  { value: "en-GB", label: "English (United Kingdom)" },
  { value: "en-SG", label: "English (Singapore)" },
  { value: "th-TH", label: "ไทย (Thailand)" },
  { value: "id-ID", label: "Bahasa Indonesia" },
  { value: "ms-MY", label: "Bahasa Melayu" },
  { value: "ja-JP", label: "日本語" },
  { value: "ko-KR", label: "한국어" },
  { value: "zh-CN", label: "中文 (简体)" },
  { value: "zh-TW", label: "中文 (繁體)" },
  { value: "fr-FR", label: "Français" },
  { value: "de-DE", label: "Deutsch" },
  { value: "es-ES", label: "Español" },
  { value: "pt-BR", label: "Português (Brasil)" },
];

/** Same shape the server accepts: vi-VN, en-US, zh-Hant-TW, es-419. */
export const LOCALE_PATTERN = /^[a-z]{2,3}(-[A-Z][a-z]{3})?-([A-Z]{2}|\d{3})$/;
