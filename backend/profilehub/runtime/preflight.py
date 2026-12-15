"""The proxy preflight contract of a managed launch (REVIEW_V6 §5, V4-04).

Operators get control (READY) only after one request made by this browser,
through its proxy, reached a probe that reports the egress address it saw, and
that address is the expected one. A launch spec without a valid probe is
refused before any browser starts; a probe that fails, answers non-2xx,
returns an unreadable body or shows an unexpected egress never reaches READY.
There is no direct fallback: the runtime network has no route but the proxy.

The probe must answer DIRECTLY: 2xx JSON, no redirect (REVIEW_V7 V7-01), with
`Access-Control-Allow-Origin: *`. The runner requests it with fetch() from a
blank page of this browser (so through its proxy), with redirect "manual" and
no credentials: a redirect is never followed, so no request reaches a
redirect target (no downgrade to HTTP, no other host), and the attempt fails.
The answer must come from the configured URL, and the probe may cause no
other request.

Production probes are HTTPS. A plain-HTTP probe is accepted only with
scope "dev_fixture" on a runtime started with PH_DEPLOYMENT=dev (the DEV test
site has no TLS); an unset PH_DEPLOYMENT is production.

Spec:
    "preflight": {"url": "https://probe.example/ip",
                  "expect": {"egress_ip_in": [...], "egress_ip_not_in": [...]},   # at least one, non-empty
                  "scope": "production" | "dev_fixture",
                  "timeout_ms": 20000}
The probe answers JSON {"ip": "<address it saw>"}. egress_ip_in lists the
proxy's expected exits (static proxies); egress_ip_not_in lists the worker's
own direct exits, so a request that bypassed the proxy is caught.
"""

from __future__ import annotations

import ipaddress
import json
import os
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

SCOPES = ("production", "dev_fixture")


class PreflightConfigError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def deployment() -> str:
    return os.environ.get("PH_DEPLOYMENT") or "production"


@dataclass(frozen=True)
class Preflight:
    url: str
    scope: str
    egress_in: frozenset[str]
    egress_not_in: frozenset[str]
    timeout_ms: int
    direct: bool = False

    def describe(self) -> dict[str, Any]:
        u = urlsplit(self.url)
        return {"probe": f"{u.scheme}://{u.hostname}{':' + str(u.port) if u.port else ''}{u.path}", "scope": self.scope,
                "egress_in": sorted(self.egress_in), "egress_not_in": sorted(self.egress_not_in)}


def _ips(values: Any, field: str) -> frozenset[str]:
    if values is None:
        return frozenset()
    if not isinstance(values, list):
        raise PreflightConfigError("preflight_bad_expectation", f"{field} must be a list")
    try:
        return frozenset(str(ipaddress.ip_address(v)) for v in values)
    except (TypeError, ValueError) as e:
        raise PreflightConfigError("preflight_bad_expectation", f"{field}: {e}") from None


def parse(value: Any, *, deployment_name: str, direct: bool = False) -> Preflight:
    """Validate the spec's preflight before any browser exists.

    `direct` is a launch with no proxy (ADR-007): the probe still runs and its answer is
    recorded, but there is no proxy exit to match, so `expect` must stay empty — a list
    there would be a claim nobody measured."""
    if not isinstance(value, dict) or not value.get("url"):
        raise PreflightConfigError("preflight_required", "a managed launch needs a proxy preflight probe")
    scope = value.get("scope", "production")
    if scope not in SCOPES:
        raise PreflightConfigError("preflight_bad_scope", f"unknown scope {scope!r}")
    if scope == "dev_fixture" and deployment_name != "dev":
        raise PreflightConfigError("preflight_dev_fixture_outside_dev", "a DEV fixture probe on a non-DEV runtime")
    u = urlsplit(str(value["url"]))
    allowed = ("https",) if scope == "production" else ("https", "http")
    if u.scheme not in allowed or not u.hostname:
        raise PreflightConfigError("preflight_not_https", f"probe must be {' or '.join(allowed)} with a host")
    if u.username or u.password:
        raise PreflightConfigError("preflight_bad_url", "credentials never go in the probe URL")
    expect = value.get("expect") or {}
    if not isinstance(expect, dict):
        raise PreflightConfigError("preflight_bad_expectation", "expect must be an object")
    egress_in, egress_not_in = _ips(expect.get("egress_ip_in"), "egress_ip_in"), _ips(expect.get("egress_ip_not_in"), "egress_ip_not_in")
    if direct:
        if egress_in or egress_not_in:
            raise PreflightConfigError(
                "preflight_direct_expectation",
                "a profile without a proxy has no known exit to expect: record the measured address instead")
    elif not egress_in and not egress_not_in:
        raise PreflightConfigError("preflight_no_expectation", "the probe needs an expected egress (in or not-in)")
    mode = "direct" if direct else value.get("mode", "proxy")
    timeout_ms = value.get("timeout_ms", 20_000)
    if not isinstance(timeout_ms, int) or not 1_000 <= timeout_ms <= 60_000:
        raise PreflightConfigError("preflight_bad_timeout", "timeout_ms must be 1000..60000")
    return Preflight(str(value["url"]), scope, egress_in, egress_not_in, timeout_ms, direct=direct)


def normalize_url(url: str) -> str:
    """scheme/host lower-cased, default port dropped, empty path = "/", no fragment."""
    u = urlsplit(url)
    scheme, host = u.scheme.lower(), (u.hostname or "").lower()
    try:
        port = u.port
    except ValueError:
        return ""
    netloc = f"[{host}]" if ":" in host else host
    if port is not None and port != {"http": 80, "https": 443}.get(scheme):
        netloc += f":{port}"
    return urlunsplit((scheme, netloc, u.path or "/", u.query, ""))


def safe_url(url: str) -> str:
    """For logs: no query, no credentials."""
    u = urlsplit(url)
    try:
        port = f":{u.port}" if u.port else ""
    except ValueError:
        port = ""
    return f"{u.scheme}://{u.hostname or ''}{port}{u.path}"


def judge_fetch(pf: Preflight, result: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
    """The in-browser fetch result -> (ok, detail).

    result: {status, type, url, redirected, body} or {error}, plus what the
    page saw during the probe: requests [url] and responses [[url, status]]."""
    want = normalize_url(pf.url)
    responses = result.get("responses") or []
    if result.get("type") == "opaqueredirect" or result.get("redirected") or any(300 <= s < 400 for _u, s in responses):
        hops = [[safe_url(u), s] for u, s in responses]
        return False, {"reason": "probe_redirect", "status": result.get("status"), "responses": hops}
    others = [safe_url(u) for u in result.get("requests") or [] if normalize_url(u) != want]
    if others:
        return False, {"reason": "probe_extra_request", "requests": others}
    if result.get("error"):
        return False, {"reason": "probe_error", "error": str(result["error"])[:160]}
    if normalize_url(result.get("url") or "") != want:
        return False, {"reason": "probe_url_mismatch", "url": safe_url(result.get("url") or "")}
    body = result.get("body")
    return judge(pf, result.get("status"), body.encode() if isinstance(body, str) else body)


def judge(pf: Preflight, status: int | None, body: bytes | None) -> tuple[bool, dict[str, Any]]:
    """The probe's answer -> (ok, detail). Anything unexpected fails closed."""
    if status is None or not 200 <= status < 300:
        return False, {"status": status, "reason": "probe_status"}
    try:
        seen = str(ipaddress.ip_address(json.loads(body or b"")["ip"]))
    except (ValueError, KeyError, TypeError):
        return False, {"status": status, "reason": "probe_body"}
    if pf.egress_in and seen not in pf.egress_in:
        return False, {"status": status, "egress_ip": seen, "reason": "egress_unexpected"}
    if seen in pf.egress_not_in:
        return False, {"status": status, "egress_ip": seen, "reason": "egress_direct"}
    return True, {"status": status, "egress_ip": seen}
