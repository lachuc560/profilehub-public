"""Shared helper for patching timezone and locale in a canonical identity."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any


def patch_identity_location(engine: str, canonical: dict[str, Any], *, timezone: str, locale: str) -> dict[str, Any]:
    """Update timezone and locale inside an existing canonical identity for any engine."""
    out = copy.deepcopy(canonical)
    out["timezone"] = timezone
    out["locale"] = locale
    payload = out.setdefault("payload", {})
    lang, _, region = locale.partition("-")

    if engine in ("aliasmode_chromium", "chromaphore_chromium"):
        payload["timezone"] = timezone
        payload["locale"] = locale
    elif engine == "aliasmode_firefox":
        payload["timezone"] = timezone
        payload["locale"] = locale
        camou = payload.setdefault("camou_config", {})
        langs = [locale]
        if lang and lang != locale:
            langs.append(lang)
        camou["timezone"] = timezone
        camou["navigator.language"] = locale
        camou["navigator.languages"] = langs
        camou["locale:language"] = lang
        camou["locale:all"] = ", ".join(langs)
        if region:
            camou["locale:region"] = region
        else:
            camou.pop("locale:region", None)
    elif engine == "fingerprint_chromium":
        persona = payload.setdefault("persona", {})
        persona["timezone"] = timezone
        persona["locale"] = locale
    elif engine == "shardx_chromium":
        payload["timezone"] = timezone
        payload["icu_locale"] = locale
        nav = payload.setdefault("navigator", {})
        nav["language"] = locale
        langs = [locale]
        if lang and lang != locale:
            langs.append(lang)
        if lang != "en":
            langs += ["en-US", "en"]
        elif locale != "en-US":
            langs.append("en-US")
        nav["languages"] = langs
        q_parts = [langs[0]] + [f"{lg};q={max(0.5, round(1.0 - 0.1 * idx, 1))}" for idx, lg in enumerate(langs[1:], 1)]
        nav["accept_language"] = ",".join(q_parts)
    return out


def sync_chromium_locale_prefs(profile_dir: Path, locale: str) -> None:
    """Keep Chromium's persisted Default/Preferences language settings aligned with `locale`.

    When a profile's proxy/locale changes after its initial snapshot (e.g. es-AR -> ko-KR),
    Chromium's stored Preferences still keep the old `intl.accept_languages` and
    `spellcheck.dictionaries`, causing HTTP Accept-Language to mismatch JS navigator.language.
    """
    loc = (locale or "").strip()
    if not loc:
        return
    lang, _, _ = loc.partition("-")
    parts = [loc]
    if lang and lang != loc:
        parts.append(lang)
    accept = ",".join(parts)

    path = profile_dir / "Default" / "Preferences"
    try:
        prefs = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(prefs, dict):
            prefs = {}
    except (OSError, ValueError):
        prefs = {}

    intl = prefs.get("intl")
    if not isinstance(intl, dict):
        intl = prefs["intl"] = {}
    intl["accept_languages"] = accept
    intl["selected_languages"] = accept

    if lang:
        spell = prefs.get("spellcheck")
        if not isinstance(spell, dict):
            spell = prefs["spellcheck"] = {}
        spell["dictionaries"] = [lang]

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("Preferences.ph-locale-tmp")
    tmp.write_text(json.dumps(prefs), encoding="utf-8")
    tmp.replace(path)
