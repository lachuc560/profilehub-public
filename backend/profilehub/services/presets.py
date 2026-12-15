"""Marketplace presets: one click gives a profile the machine, place and language a
buyer on that marketplace normally has.

Why presets exist: the fields that decide whether a marketplace treats a profile as
"someone in Ohio on a work laptop" are boring and easy to get wrong one by one —
OS, brand and OS version (client hints), locale, timezone, screen class, start URLs.
A preset is a named bundle of those values; the operator still chooses the proxy and
the name, and the proxy's real exit can override the place afterwards
(`profiles.align_geo`).

Values follow public audience data for each marketplace, not a guess about any one
account: eBay/Etsy/Poshmark sellers are overwhelmingly US desktop Windows users,
Facebook's Vietnamese seller groups are Windows + vi-VN. `screen` is a class
(office = 1920×1080, laptop = 1440×900-ish) because `engines/devices.py` owns the
concrete sizes and GPUs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class PresetError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Preset:
    id: str
    label: str
    platform: str
    target_os: str
    locale: str
    timezone: str
    device_kind: str
    brand: str
    platform_version: str
    start_urls: tuple[str, ...] = field(default_factory=tuple)
    tags: tuple[str, ...] = field(default_factory=tuple)
    note: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "label": self.label, "platform": self.platform,
            "target_os": self.target_os, "locale": self.locale, "timezone": self.timezone,
            "device_kind": self.device_kind, "brand": self.brand, "platform_version": self.platform_version,
            "screen_hint": "1920×1080" if self.device_kind == "office" else "1440×900",
            "start_urls": list(self.start_urls), "tags": list(self.tags), "note": self.note,
        }


PRESETS: dict[str, Preset] = {p.id: p for p in (
    Preset("ebay-us", "eBay · Mỹ", "ebay", "windows", "en-US", "America/New_York", "office", "Chrome", "19.0.0",
           ("https://www.ebay.com/", "https://www.ebay.com/sh/ovw"), ("ebay", "us"),
           "Windows 11 23H2, văn phòng 1920×1080, giờ New York. Proxy nên là resident/Mỹ."),
    Preset("etsy-us", "Etsy · Mỹ", "etsy", "windows", "en-US", "America/Chicago", "laptop", "Chrome", "10.0.0",
           ("https://www.etsy.com/", "https://www.etsy.com/your/shops/me/dashboard"), ("etsy", "us"),
           "Windows 10, laptop 1440×900, giờ Chicago. Etsy soi font + canvas kỹ; giữ persona cùng máy."),
    Preset("poshmark-us", "Poshmark · Mỹ", "poshmark", "windows", "en-US", "America/Los_Angeles", "laptop",
           "Chrome", "19.0.0", ("https://poshmark.com/", "https://poshmark.com/closet"),
           ("poshmark", "us"), "Windows 11, laptop, giờ Los Angeles. Poshmark hay khoá theo IP lạ."),
    Preset("facebook-vn", "Facebook · Việt Nam", "facebook", "windows", "vi-VN", "Asia/Ho_Chi_Minh", "office",
           "Chrome", "10.0.0", ("https://www.facebook.com/", "https://www.facebook.com/marketplace/"),
           ("facebook", "vn"), "Windows 10, văn phòng, giờ Việt Nam. Khớp proxy VN để không lệch dấu."),
    Preset("facebook-us", "Facebook · Mỹ", "facebook", "windows", "en-US", "America/New_York", "office",
           "Chrome", "19.0.0", ("https://www.facebook.com/",), ("facebook", "us"),
           "Windows 11 23H2, giờ New York, cho Page bán hàng Mỹ."),
    Preset("tiktok-us", "TikTok Shop · Mỹ", "tiktok", "windows", "en-US", "America/New_York", "laptop",
           "Chrome", "19.0.0", ("https://www.tiktok.com/", "https://seller-us.tiktok.com/"), ("tiktok", "us"),
           "TikTok Shop US: Windows 11, laptop. Đăng bài vẫn phải qua API chính thức, không qua trình duyệt."),
)}


def get(preset_id: str) -> Preset:
    preset = PRESETS.get((preset_id or "").strip().lower())
    if preset is None:
        raise PresetError("preset_not_found", f"Không có mẫu “{preset_id}”.")
    return preset


def catalog() -> list[dict[str, Any]]:
    return [p.as_dict() for p in PRESETS.values()]


def apply(preset_id: str | None) -> dict[str, Any]:
    """The fields a preset contributes. Never overrides what the operator typed:
    callers merge with `setdefault`."""
    if not preset_id:
        return {}
    p = get(preset_id)
    return {
        "target_os": p.target_os,
        "locale": p.locale,
        "timezone": p.timezone,
        "brand": p.brand,
        "platform_version": p.platform_version,
        "device_kind": p.device_kind,
        "start_urls": list(p.start_urls),
        "tags": list(p.tags),
        "preset": p.id,
    }
