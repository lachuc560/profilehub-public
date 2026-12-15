"""One real egress check per proxy (P1): where it exits, which country, how slow.

Run by the control plane, never by a browser: the point is to know the exit
before a profile opens, so a profile is not launched through a dead endpoint and
a country/timezone mismatch is caught while it is still cheap to fix.

What is kept is only the result (`proxy_check`): exit IP, country, timezone,
latency, error code. The username and password are read from the vault right
before the call and never logged, never put in `details`, never in an error.

Two lookups, in this order:
  1. the exit IP, through the proxy;
  2. the geo record of that IP (ip-api, HTTP only on the free tier), from this
     machine — asking the proxy about its own IP would need a second tunnel for
     no extra truth.

Endpoints are configurable because a self-hosted probe is the only option on a
network that blocks the public ones:

    PROFILEHUB_PROXY_PROBE_IP_URL=https://api.ipify.org?format=json
    PROFILEHUB_PROXY_PROBE_GEO_URL=http://ip-api.com/json/{ip}?fields=status,message,country,countryCode,timezone,proxy,hosting
    PROFILEHUB_PROXY_PROBE_TIMEOUT=8

SOCKS5 is used as `socks5h` on purpose: the proxy resolves the name, so the
machine's own DNS server never sees the probe (the same reason the browser goes
through the proxy for DNS).
"""

from __future__ import annotations

import ipaddress
import json
import os
import socket
import time
from typing import Any
from urllib.parse import quote

DEFAULT_IP_URL = "https://api.ipify.org?format=json"
DEFAULT_GEO_URL = ("http://ip-api.com/json/{ip}?fields=status,message,country,countryCode,timezone,proxy,hosting")
DEFAULT_IPINFO_URL = "https://ipinfo.io/{ip}/json"
DEFAULT_TIMEOUT = 8.0
REMOTE_DNS = {"socks5": "socks5h", "socks4": "socks4a"}
_MAX_PROBE_BYTES = 65536


def ip_url() -> str:
    return os.environ.get("PROFILEHUB_PROXY_PROBE_IP_URL") or DEFAULT_IP_URL


def geo_url() -> str:
    return os.environ.get("PROFILEHUB_PROXY_PROBE_GEO_URL") or DEFAULT_GEO_URL


def ipinfo_url() -> str:
    val = os.environ.get("PROFILEHUB_PROXY_PROBE_IPINFO_URL")
    return DEFAULT_IPINFO_URL if val is None else val.strip()


def timeout_s() -> float:
    try:
        return max(2.0, min(30.0, float(os.environ.get("PROFILEHUB_PROXY_PROBE_TIMEOUT", DEFAULT_TIMEOUT))))
    except ValueError:
        return DEFAULT_TIMEOUT


def proxy_url(protocol: str, host: str, port: int, username: str | None, password: str | None) -> str:
    """The URL requests uses. Credentials are percent-encoded: a password with
    `@` or `:` would otherwise split the URL somewhere else."""
    scheme = REMOTE_DNS.get(protocol, protocol)
    auth = ""
    if username:
        auth = quote(username, safe="")
        if password:
            auth += ":" + quote(password, safe="")
        auth += "@"
    host_part = f"[{host}]" if ":" in host and not host.startswith("[") else host
    return f"{scheme}://{auth}{host_part}:{port}"


def _is_disallowed_ip(ip: ipaddress._BaseAddress) -> bool:
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def _is_private_host(host: str) -> bool:
    if os.environ.get("PROFILEHUB_ALLOW_PRIVATE_PROXIES") == "1":
        return False
    clean = host.strip("[]")
    try:
        return _is_disallowed_ip(ipaddress.ip_address(clean))
    except ValueError:
        pass
    if clean.lower() in ("localhost", "localhost.localdomain") or clean.lower().endswith(".local"):
        return True
    try:
        infos = socket.getaddrinfo(clean, None, type=socket.SOCK_STREAM)
    except OSError:
        return False
    for info in infos:
        addr = info[4][0].split("%", 1)[0]
        try:
            if _is_disallowed_ip(ipaddress.ip_address(addr)):
                return True
        except ValueError:
            continue
    return False


class ProbeUnavailable(RuntimeError):
    """The probe could not run at all (no HTTP client installed)."""


def _http_get(url: str, proxies: dict[str, str] | None, timeout: float) -> tuple[int, Any]:
    try:
        import requests
    except ImportError as e:  # pragma: no cover - the control plane installs it
        raise ProbeUnavailable("requests is not installed") from e
    with requests.get(
        url,
        proxies=proxies,
        timeout=(min(5.0, timeout), timeout),
        headers={"Accept": "application/json"},
        allow_redirects=False,
        stream=True,
    ) as resp:
        chunks: list[bytes] = []
        total = 0
        for chunk in resp.iter_content(chunk_size=8192):
            if not chunk:
                continue
            remaining = _MAX_PROBE_BYTES - total
            if remaining <= 0:
                break
            chunks.append(chunk[:remaining])
            total += len(chunks[-1])
        raw = b"".join(chunks).decode(resp.encoding or "utf-8", errors="replace")
        body: Any
        try:
            body = json.loads(raw)
        except ValueError:
            body = raw
        return resp.status_code, body


def _exit_ip(body: Any) -> str | None:
    if isinstance(body, dict):
        for key in ("ip", "query", "origin", "YourFuckingIPAddress"):
            value = body.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return None
    if isinstance(body, str):
        text = body.strip().splitlines()[0] if body.strip() else ""
        return text[:64] or None
    return None


def _classify(exc: Exception) -> tuple[str, str]:
    """(error_code, short reason). The reason is a class of failure, never the
    proxy URL: that one carries the password."""
    text = str(exc)
    lowered = text.lower()
    name = type(exc).__name__
    if "407" in text or "proxy authentication" in lowered:
        return "proxy_auth_failed", "proxy từ chối xác thực (407)"
    if "tunnel connection failed" in lowered or "proxyerror" in name.lower() and "connect" in lowered:
        return "proxy_unreachable", "không mở được đường tới proxy"
    if "nodename nor servname" in lowered or "name or service not known" in lowered or "getaddrinfo" in lowered:
        return "proxy_dns", "không phân giải được tên proxy"
    if "timed out" in lowered or "timeout" in name.lower():
        return "proxy_timeout", "quá thời gian chờ"
    if "certificate" in lowered or "ssl" in lowered:
        return "proxy_tls", "TLS không hợp lệ"
    return "proxy_error", "lỗi không xác định qua proxy"


def probe(protocol: str, host: str, port: int, username: str | None, password: str | None) -> dict[str, Any]:
    """Measure one proxy. Never raises for a proxy-side failure: the failure is
    the answer (`ok: False`, `error_code`)."""
    started = time.monotonic()
    url = proxy_url(protocol, host, port, username, password)
    proxies = {"http": url, "https": url}
    budget = timeout_s()
    result: dict[str, Any] = {
        "ok": False, "exit_ip": None, "country": None, "timezone": None, "latency_ms": None,
        "error_code": None, "error": None,
        "details": {"ip_source": ip_url(), "geo_source": geo_url(), "protocol": protocol},
    }
    if _is_private_host(host):
        result["error_code"] = "proxy_host_blocked"
        result["error"] = "không cho phép kiểm tra địa chỉ nội bộ hoặc loopback"
        return result
    try:
        status, body = _http_get(ip_url(), proxies, budget)
        result["latency_ms"] = int((time.monotonic() - started) * 1000)
        exit_ip = _exit_ip(body)
        if status >= 400 or not exit_ip:
            result["error_code"] = "proxy_probe_failed"
            result["error"] = f"dịch vụ đo IP trả về {status}"
            return result
        first_ip = exit_ip.split(",")[0].strip()
        try:
            parsed_ip = ipaddress.ip_address(first_ip)
        except ValueError:
            result["error_code"] = "proxy_probe_failed"
            result["error"] = "phản hồi không chứa địa chỉ IP hợp lệ"
            return result
        result["exit_ip"] = str(parsed_ip)
    except Exception as exc:  # noqa: BLE001 - every failure is a check result here
        result["latency_ms"] = int((time.monotonic() - started) * 1000)
        result["error_code"], result["error"] = _classify(exc)
        return result

    try:
        status, geo = _http_get(geo_url().replace("{ip}", quote(result["exit_ip"], safe="")), None, budget)
        if status < 400 and isinstance(geo, dict) and geo.get("status", "success") == "success":
            result["country"] = (geo.get("countryCode") or None)
            result["timezone"] = geo.get("timezone") or None
            result["details"].update({"country_name": geo.get("country"), "hosting": geo.get("hosting"),
                                      "anonymous_proxy": geo.get("proxy")})
        else:
            result["details"]["geo_error"] = f"geo trả về {status}"
    except Exception as exc:  # noqa: BLE001 - geo is a bonus, the exit IP is the fact
        result["details"]["geo_error"] = type(exc).__name__

    # Cross-check with ipinfo.io (matches MaxMind/Pixelscan) when using the default GeoIP source.
    if not os.environ.get("PROFILEHUB_PROXY_PROBE_GEO_URL") and ipinfo_url():
        try:
            st_info, info = _http_get(ipinfo_url().replace("{ip}", quote(result["exit_ip"], safe="")), None, min(budget, 4.0))
            if st_info < 400 and isinstance(info, dict):
                cc = str(info.get("country") or "").strip().upper()
                tz = str(info.get("timezone") or "").strip()
                if info.get("org"):
                    result["details"]["org"] = info.get("org")
                if len(cc) == 2 and cc.isalpha():
                    if result["country"] and result["country"] != cc:
                        result["details"]["geo_ipapi_country"] = result["country"]
                        result["details"]["geo_mismatch"] = True
                    result["country"] = cc
                if tz:
                    if result["timezone"] and result["timezone"] != tz:
                        result["details"]["geo_ipapi_timezone"] = result["timezone"]
                        result["details"]["geo_mismatch"] = True
                    result["timezone"] = tz
        except Exception:  # noqa: BLE001 - optional cross-check must not fail probe
            pass

    result["ok"] = True
    return result


def healthy(result: dict[str, Any]) -> bool:
    return bool(result.get("ok")) and bool(result.get("exit_ip"))


def summarise(result: dict[str, Any]) -> str:
    """One Vietnamese line for the UI toast; never contains credentials."""
    if not healthy(result):
        return f"Proxy lỗi: {result.get('error') or result.get('error_code') or 'không rõ'}"
    where = result.get("country") or "không rõ quốc gia"
    line = f"IP thoát {result['exit_ip']} · {where} · {result.get('latency_ms')} ms"
    details = result.get("details") or {}
    if details.get("hosting") or details.get("anonymous_proxy"):
        line += " · Cảnh báo: IP Datacenter/Proxy"
    if details.get("geo_mismatch"):
        line += " · Lệch GeoIP giữa các nguồn"
    return line


def _json_default(value: Any) -> str:  # pragma: no cover - defensive
    return json.dumps(value, ensure_ascii=False, default=str)
