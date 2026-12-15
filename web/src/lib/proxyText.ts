/*
 * Client-side preview of pasted proxy lines. Only used to show protocol /
 * host / port / username and to flag obvious mistakes and duplicates before
 * sending; the server parses each line again and is authoritative.
 * The password is never returned from here (only `hasPassword`).
 */
import type { ProxyProtocol } from "../api/types";

export interface ParsedProxy {
  ok: true;
  protocol: ProxyProtocol;
  host: string;
  port: number;
  username: string | null;
  hasPassword: boolean;
  /** Same identity the server uses for proxy_duplicate. */
  key: string;
}

export interface ProxyParseError {
  ok: false;
  error: string;
}

export type ProxyParse = ParsedProxy | ProxyParseError;

const URL_FORM = /^(?:([A-Za-z0-9]+):\/\/)?(?:([^:@/\s]*)(?::([^@/\s]*))?@)?([A-Za-z0-9.-]+|\[[0-9a-fA-F:]+\]):(\d{1,5})\/?$/;
const HOST = /^([A-Za-z0-9.-]{1,253}|\[[0-9a-fA-F:]+\])$/;

function result(protocol: ProxyProtocol, host: string, portText: string, username: string | null, hasPassword: boolean): ProxyParse {
  const port = Number(portText);
  if (!Number.isInteger(port) || port < 1 || port > 65535) return { ok: false, error: "Port phải từ 1 đến 65535." };
  if (!HOST.test(host)) return { ok: false, error: "Host không hợp lệ." };
  const user = username ? decodeSafe(username) : null;
  return {
    ok: true,
    protocol,
    host,
    port,
    username: user,
    hasPassword,
    key: `${protocol}|${host.toLowerCase()}|${port}|${user ?? ""}`,
  };
}

function decodeSafe(s: string): string {
  try {
    return decodeURIComponent(s);
  } catch {
    return s;
  }
}

export function applyDefaultProtocol(line: string, defaultProtocol: ProxyProtocol = "http"): string {
  const raw = line.trim();
  if (!raw) return "";
  const m = /^([A-Za-z0-9]+):\/\/(.*)$/.exec(raw);
  if (!m) return `${defaultProtocol}://${raw}`;
  const rawScheme = (m[1] ?? "").toLowerCase();
  const scheme = rawScheme === "socks5h" || rawScheme === "sock5" || rawScheme === "socks" ? "socks5" : rawScheme;
  return `${scheme}://${m[2] ?? ""}`;
}

export function parseProxyLine(line: string, defaultProtocol: ProxyProtocol = "http"): ProxyParse {
  const raw = line.trim();
  if (!raw) return { ok: false, error: "Dòng trống." };
  if (/\s/.test(raw)) return { ok: false, error: "Dòng có khoảng trắng; mỗi dòng một proxy." };

  let explicitProtocol: ProxyProtocol | null = null;
  let body = raw;
  const schemeMatch = /^([A-Za-z0-9]+):\/\/(.*)$/.exec(raw);
  if (schemeMatch) {
    const scheme = (schemeMatch[1] ?? "").toLowerCase();
    const normalized = scheme === "socks5h" || scheme === "sock5" || scheme === "socks" ? "socks5" : scheme;
    if (normalized !== "http" && normalized !== "https" && normalized !== "socks5") {
      return { ok: false, error: `Giao thức “${schemeMatch[1]}” chưa hỗ trợ (http, https, socks5).` };
    }
    explicitProtocol = normalized;
    body = schemeMatch[2] ?? "";
  }

  const protocol = explicitProtocol ?? defaultProtocol;
  const m = URL_FORM.exec(body);
  if (m && !m[1]) {
    return result(protocol, m[4] ?? "", m[5] ?? "", m[2] || null, Boolean(m[3]));
  }
  const parts = body.split(":");
  if (parts.length === 4 && /^\d{1,5}$/.test(parts[1] ?? "")) {
    return result(protocol, parts[0] ?? "", parts[1] ?? "", parts[2] || null, Boolean(parts[3]));
  }
  return { ok: false, error: "Chưa nhận ra định dạng. Dùng scheme://user:pass@host:port hoặc host:port:user:pass." };
}

/** host:port only (no scheme, no credentials), for previews. */
export function proxyAddress(p: ParsedProxy): string {
  return `${p.host}:${p.port}`;
}

export const PROTOCOL_LABEL: Record<ProxyProtocol, string> = { http: "HTTP", https: "HTTPS", socks5: "SOCKS5" };
