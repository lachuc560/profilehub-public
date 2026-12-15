"""Cookie parsing and export formats.

Cookies travel between three shapes:
- Playwright: what the browser reads and writes (`context.cookies()` /
  `context.add_cookies()`).
- JSON in the EditThisCookie / Cookie-Editor layout, which GoLogin, GPM,
  Multilogin and the Cookie-Editor extension import directly.
- Netscape cookies.txt, used by yt-dlp, curl and wget.

ProfileHub changes (see ../UPSTREAM.md):
- Session cookies stay session cookies. Upstream gave every imported session
  cookie a 365-day lifetime so Firefox would not drop it on close; that changes
  what the site asked for, so the preview reports it instead.
- Nothing is skipped silently. Every entry or line that cannot be imported is
  reported with its position and reason, and `parse_cookies` refuses input
  that has any error unless the caller asks for the valid part only.
- The stopped-profile helper (`cookie_tool.py` subprocess) is not vendored:
  imports run inside a runtime under a maintenance lease (milestone M5).
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any

from .._compat import get_logger

logger = get_logger("browser.cookies")

_SAMESITE_TO_EXT = {"Strict": "strict", "Lax": "lax", "None": "no_restriction"}
_SAMESITE_FROM_EXT = {
    "strict": "Strict",
    "lax": "Lax",
    "no_restriction": "None",
    "none": "None",
}

FORMATS = ("json", "netscape")


class CookieError(Exception):
    pass


@dataclass(frozen=True)
class LineIssue:
    """A problem with one input entry. `position` is the 1-based JSON index or
    text line number, `kind` is "error" (not imported) or "warning" (imported
    with the noted interpretation)."""

    position: int
    kind: str
    code: str
    detail: str = ""


@dataclass
class ParseResult:
    format: str
    cookies: list[dict[str, Any]] = field(default_factory=list)
    issues: list[LineIssue] = field(default_factory=list)

    @property
    def errors(self) -> list[LineIssue]:
        return [i for i in self.issues if i.kind == "error"]

    @property
    def session_count(self) -> int:
        return sum(1 for c in self.cookies if c.get("expires", -1) in (-1, None))

    def summary(self) -> dict[str, Any]:
        """What a preview shows: counts per domain and every issue, no values."""
        domains: dict[str, int] = {}
        for c in self.cookies:
            domains[c["domain"]] = domains.get(c["domain"], 0) + 1
        return {
            "format": self.format,
            "valid": len(self.cookies),
            "session_cookies": self.session_count,
            "domains": dict(sorted(domains.items())),
            "issues": [i.__dict__ for i in self.issues],
        }


# --- Format conversion -------------------------------------------------------


def _to_extension_json(cookies: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for i, c in enumerate(cookies, start=1):
        expires = c.get("expires", -1)
        session = expires is None or expires < 0
        item = {
            "domain": c["domain"],
            "hostOnly": not c["domain"].startswith("."),
            "httpOnly": bool(c.get("httpOnly")),
            "name": c["name"],
            "path": c.get("path", "/"),
            "sameSite": _SAMESITE_TO_EXT.get(c.get("sameSite", ""), "unspecified"),
            "secure": bool(c.get("secure")),
            "session": session,
            "storeId": "0",
            "value": c["value"],
            "id": i,
        }
        if not session:
            item["expirationDate"] = expires
        out.append(item)
    return out


def _to_netscape(cookies: list[dict[str, Any]]) -> str:
    lines = ["# Netscape HTTP Cookie File", "# Exported by ProfileHub", ""]
    for c in cookies:
        domain = c["domain"]
        if c.get("httpOnly"):
            domain = "#HttpOnly_" + domain
        expires = c.get("expires", -1)
        lines.append(
            "\t".join(
                [
                    domain,
                    "TRUE" if c["domain"].startswith(".") else "FALSE",
                    c.get("path", "/"),
                    "TRUE" if c.get("secure") else "FALSE",
                    str(int(expires)) if expires and expires > 0 else "0",
                    c["name"],
                    c["value"],
                ],
            ),
        )
    return "\n".join(lines) + "\n"


def export_text(cookies: list[dict[str, Any]], fmt: str = "json") -> str:
    """Playwright cookies as `fmt` text (json = extension layout)."""
    if fmt not in FORMATS:
        raise CookieError(f"Unknown format '{fmt}'. Use one of: {', '.join(FORMATS)}")
    if fmt == "netscape":
        return _to_netscape(cookies)
    return json.dumps(_to_extension_json(cookies), indent=2, ensure_ascii=False)


def _expiry(value: Any) -> float | None:
    """Expiry as epoch seconds; None when it is not a number."""
    if isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _same_site(raw: Any, position: int, issues: list[LineIssue]) -> str | None:
    if raw in ("Strict", "Lax", "None"):
        return raw
    if raw is None or str(raw).lower() in ("unspecified", ""):
        # Playwright needs a value; Lax is what current browsers apply to a
        # cookie without one. Reported so the operator sees the interpretation.
        issues.append(LineIssue(position, "warning", "same_site_unspecified_as_lax"))
        return "Lax"
    mapped = _SAMESITE_FROM_EXT.get(str(raw).lower())
    if mapped is None:
        issues.append(LineIssue(position, "error", "same_site_invalid", str(raw)[:40]))
    return mapped


def _from_json(items: list[Any], result: ParseResult) -> None:
    now = time.time()
    for position, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            result.issues.append(LineIssue(position, "error", "not_an_object"))
            continue
        missing = [k for k in ("name", "domain") if not item.get(k)]
        if missing:
            result.issues.append(LineIssue(position, "error", "missing_field", ",".join(missing)))
            continue
        domain = str(item["domain"])
        if item.get("hostOnly") is False and not domain.startswith("."):
            domain = "." + domain
        same_site = _same_site(item.get("sameSite"), position, result.issues)
        if same_site is None:
            continue
        secure = bool(item.get("secure"))
        if same_site == "None" and not secure:
            # Browsers reject SameSite=None without Secure. Upstream forced
            # Secure on, which imports a cookie the site never set.
            result.issues.append(LineIssue(position, "error", "same_site_none_requires_secure"))
            continue
        cookie = {
            "name": str(item["name"]),
            "value": str(item.get("value", "")),
            "domain": domain,
            "path": item.get("path") or "/",
            "httpOnly": bool(item.get("httpOnly")),
            "secure": secure,
            "sameSite": same_site,
        }
        # Extension layout uses expirationDate; Playwright layout uses expires.
        raw_expiry = item.get("expirationDate", item.get("expires"))
        if item.get("session") is True or raw_expiry in (None, -1):
            cookie["expires"] = -1
        else:
            expiry = _expiry(raw_expiry)
            if expiry is None:
                result.issues.append(
                    LineIssue(position, "error", "expiry_not_a_number", str(raw_expiry)[:40])
                )
                continue
            if 0 < expiry <= now:
                result.issues.append(LineIssue(position, "error", "already_expired"))
                continue
            cookie["expires"] = expiry if expiry > 0 else -1
        result.cookies.append(cookie)


def _from_netscape(text: str, result: ParseResult) -> None:
    now = time.time()
    for line_no, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip("\r\n")
        http_only = line.startswith("#HttpOnly_")
        if http_only:
            line = line.removeprefix("#HttpOnly_")
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) != 7:
            result.issues.append(
                LineIssue(line_no, "error", "wrong_field_count", f"{len(parts)} fields, need 7")
            )
            continue
        domain, _subdomains, path, secure, expires, name, value = parts
        if not domain or not name:
            result.issues.append(LineIssue(line_no, "error", "missing_field", "domain/name"))
            continue
        if secure.upper() not in ("TRUE", "FALSE"):
            result.issues.append(LineIssue(line_no, "error", "secure_not_boolean", secure[:20]))
            continue
        # Netscape files carry no SameSite; Lax is the browser default.
        result.issues.append(LineIssue(line_no, "warning", "same_site_unspecified_as_lax"))
        cookie = {
            "name": name,
            "value": value,
            "domain": domain,
            "path": path or "/",
            "httpOnly": http_only,
            "secure": secure.upper() == "TRUE",
            "sameSite": "Lax",
        }
        if not expires.strip().isdigit():
            result.issues.append(LineIssue(line_no, "error", "expiry_not_a_number", expires[:20]))
            continue
        expiry = int(expires)
        if 0 < expiry <= now:
            result.issues.append(LineIssue(line_no, "error", "already_expired"))
            continue
        cookie["expires"] = float(expiry) if expiry > 0 else -1
        result.cookies.append(cookie)


def parse_cookies_detailed(text: str) -> ParseResult:
    """Parse JSON (extension or Playwright layout) or Netscape cookies.txt and
    report every entry that is not imported, or imported with an interpretation."""
    stripped = text.strip()
    if stripped.startswith(("[", "{")):
        try:
            data = json.loads(stripped)
        except ValueError as e:
            raise CookieError(f"Invalid cookie JSON: {e}") from e
        if isinstance(data, dict):
            data = data.get("cookies", [data])
        if not isinstance(data, list):
            raise CookieError("Cookie JSON must be a list of cookies")
        result = ParseResult(format="json")
        _from_json(data, result)
        return result
    result = ParseResult(format="netscape")
    _from_netscape(text, result)
    return result


def parse_cookies(text: str, allow_partial: bool = False) -> list[dict[str, Any]]:
    """Parsed cookies. Raises CookieError listing the errors unless every entry
    is valid, or `allow_partial` is set after the operator saw the preview."""
    result = parse_cookies_detailed(text)
    if result.errors and not allow_partial:
        shown = "; ".join(f"#{e.position}: {e.code}" for e in result.errors[:10])
        raise CookieError(f"{len(result.errors)} cookie entries cannot be imported ({shown})")
    return result.cookies
