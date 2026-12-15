"""Fingerprint identity: one persona seed per profile, never shared (P1).

Why a seed lives here instead of being drawn inside the engine:

- fingerprint-chromium derives canvas, WebGL, audio, font metrics and client-rect
  noise from one 32-bit seed (`--fingerprint=<seed>`). Two profiles with the same
  seed are the same machine as far as a site can tell, so the control plane draws
  the seed itself, keeps it in `browser_profile.fingerprint_seed` under a unique
  index per workspace, and hands it to the engine at identity creation.
- A collision is therefore impossible by construction, not by luck: the insert of
  the second profile with the same seed fails, and the caller draws again.
- What the identity ended up presenting (OS, screen, cores, brand, tz, locale,
  the expected UA) is stored as a summary so the list can show it and so two
  profiles that look alike at the coarse level can be reported. Coarse specs
  *may* repeat — real machines do (two identical office PCs) — the noise never
  does.

Camoufox draws its own values per launch and ignores the seed; it is paused for
new account profiles (`cli.PAUSED_FOR_NEW`), so the guarantee above applies to
the engine the product uses.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from typing import Any
from uuid import UUID

import psycopg

from .common import ServiceError

SEED_MIN, SEED_MAX = 1, 2**31 - 1
DRAWS = 25

# Chrome's UA string for each persona platform. platform_version only reaches
# `navigator.userAgentData`, never the UA string, so these are the frozen values
# a real Chrome sends; brand major version comes from the pinned build.
_UA_PLATFORM = {
    "windows": "Windows NT 10.0; Win64; x64",
    "macos": "Macintosh; Intel Mac OS X 10_15_7",
    "linux": "X11; Linux x86_64",
}


def draw_seed(conn: psycopg.Connection, workspace_id: UUID) -> int:
    """A seed no live profile in this workspace holds."""
    for _ in range(DRAWS):
        seed = secrets.randbelow(SEED_MAX) + 1
        taken = conn.execute(
            "SELECT 1 FROM browser_profile WHERE workspace_id = %s AND fingerprint_seed = %s AND deleted_at IS NULL",
            (workspace_id, seed)).fetchone()
        if not taken:
            return seed
    raise ServiceError("fingerprint_seed_exhausted",
                       "Không sinh được seed fingerprint mới; thử lại hoặc kiểm tra số profile đang có.")


def user_agent(target_os: str, brand: str | None, browser_version: str) -> str:
    """The UA a Chrome/Edge of this build sends on this platform."""
    major = (browser_version or "148").split(".")[0]
    platform = _UA_PLATFORM.get(target_os, _UA_PLATFORM["windows"])
    base = (f"Mozilla/5.0 ({platform}) AppleWebKit/537.36 (KHTML, like Gecko) "
            f"Chrome/{major}.0.0.0 Safari/537.36")
    if (brand or "Chrome") == "Edge":
        base += f" Edg/{major}.0.0.0"
    return base


def identity_hash(identity: dict[str, Any]) -> str:
    """One stable id for the whole identity (payload included): the short hash the
    UI shows as "Fingerprint"."""
    canonical = json.dumps(identity, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def summary(identity: dict[str, Any], browser_version: str = "") -> dict[str, Any]:
    """What the profile will present, flattened for the list and for duplicate
    reports. Unknown shapes keep whatever the payload does have.

    Two payload shapes exist: fingerprint-chromium/camoufox keep a ``persona`` block
    generated from a seed, while ShardX stores the captured device document itself at
    the top level (navigator / screen / webgl). Both end up in the same summary so the
    list, the duplicate check and the UI do not care which engine produced them."""
    payload = identity.get("payload") or {}
    engine = identity.get("engine") or ""
    captured = payload if engine.startswith("shardx") else {}
    persona = payload.get("persona") or payload.get("fpgen") or {}
    nav = captured.get("navigator") or {}
    webgl = captured.get("webgl") or {}
    screen = payload.get("screen") or captured.get("screen") or {}
    out: dict[str, Any] = {
        "engine": engine.split("@")[0] or engine,
        "engine_build": identity.get("engine_build_id"),
        "os": identity.get("target_os"),
        "locale": identity.get("locale"),
        "timezone": identity.get("timezone"),
        "brand": persona.get("brand") or "Chrome",
        "platform_version": persona.get("platform_version"),
        "cores": nav.get("hardware_concurrency") or persona.get("hardware_concurrency"),
        "screen": ({"width": screen.get("width"), "height": screen.get("height")} if screen else None),
        "seed": persona.get("seed") if persona.get("seed") is not None else payload.get("seed"),
        "persona": (captured.get("_meta") or {}).get("library") if captured else None,
        "variant": ((identity.get("payload") or {}).get("_meta") or {}).get("variant") if captured else None,
        "gpu": ((webgl.get("renderer") or "")[:64] or None) if captured else None,
        "user_agent": nav.get("user_agent") or None,
    }
    if out["engine"].startswith(("fingerprint_chromium", "aliasmode_chromium", "chromaphore_chromium")):
        out["user_agent"] = user_agent(out["os"] or "windows", out["brand"], browser_version)
    elif out["engine"] == "aliasmode_firefox":
        camou = payload.get("camou_config") or {}
        out["brand"] = "Firefox"
        out["cores"] = camou.get("navigator.hardwareConcurrency")
        out["user_agent"] = camou.get("navigator.userAgent")
    return out


def coarse_key(summary_row: dict[str, Any]) -> str:
    """The part a site can see without noise: two profiles with the same key look
    like two identical machines. Reported, never blocked."""
    picked = {k: summary_row.get(k) for k in
              ("engine", "os", "locale", "timezone", "brand", "platform_version", "cores", "screen")}
    return hashlib.sha256(json.dumps(picked, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]


def duplicates(conn: psycopg.Connection, workspace_id: UUID, key: str,
               exclude: UUID | None = None) -> list[dict[str, Any]]:
    """Live profiles whose coarse specs match `key` (a report, not a constraint)."""
    rows = conn.execute(
        """SELECT id, name, fingerprint_summary FROM browser_profile
           WHERE workspace_id = %s AND deleted_at IS NULL AND fingerprint_summary IS NOT NULL
             AND (%s::uuid IS NULL OR id <> %s::uuid)""",
        (workspace_id, exclude, exclude)).fetchall()
    return [{"id": str(r["id"]), "name": r["name"]} for r in rows
            if coarse_key(r["fingerprint_summary"]) == key]


def publish(conn: psycopg.Connection, profile_id: UUID, identity: dict[str, Any], browser_version: str = "") -> dict[str, Any]:
    """Store the hash + summary after the identity was accepted. Called inside the
    coordinator's transaction that stores the identity."""
    row = summary(identity, browser_version)
    conn.execute("UPDATE browser_profile SET fingerprint_hash = %s, fingerprint_summary = %s WHERE id = %s",
                 (identity_hash(identity), json.dumps(row, ensure_ascii=False), profile_id))
    return row


def public(profile_row: dict[str, Any]) -> dict[str, Any] | None:
    """The fingerprint block of a profile API response."""
    if not (profile_row.get("fingerprint_hash") or profile_row.get("fingerprint_summary")
            or profile_row.get("fingerprint_seed")):
        return None
    summary_row = profile_row.get("fingerprint_summary") or {}
    return {
        "hash": profile_row.get("fingerprint_hash"),
        "short": (profile_row.get("fingerprint_hash") or "")[:12],
        "seed": profile_row.get("fingerprint_seed"),
        "specs": summary_row,
        "coarse_key": coarse_key(summary_row) if summary_row else None,
    }
