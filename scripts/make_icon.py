#!/usr/bin/env python3
"""Draw the app icon and write `assets/AppIcon.icns` (no design tool needed).

Same shape Apple uses: a 1024 square with the squircle mask, a soft vertical
gradient, three white profile cards fanned like a hand, and a small fingerprint dot
on each. Generated rather than downloaded so the icon ships with the repo and can
be rebuilt on any machine.
"""
from __future__ import annotations

import math
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "assets"
ICNS = OUT / "AppIcon.icns"
S = 1024
TOP, BOTTOM = (30, 42, 120), (47, 107, 255)


def squircle(size: int, radius: int) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    d = ImageDraw.Draw(mask)
    # a superellipse reads closer to Apple's shape than a plain rounded rectangle
    n = 4.2
    pts = []
    for i in range(720):
        t = 2 * math.pi * i / 720
        ct, st = math.cos(t), math.sin(t)
        x = math.copysign(abs(ct) ** (2 / n), ct)
        y = math.copysign(abs(st) ** (2 / n), st)
        pts.append((size / 2 + x * size / 2, size / 2 + y * size / 2))
    d.polygon(pts, fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(1.2))
    return mask


def gradient(size: int) -> Image.Image:
    img = Image.new("RGB", (size, size))
    d = ImageDraw.Draw(img)
    for y in range(size):
        t = y / (size - 1)
        d.line([(0, y), (size, y)], fill=tuple(int(TOP[i] + (BOTTOM[i] - TOP[i]) * t) for i in range(3)))
    return img


def card(base: Image.Image, x: int, y: int, angle: float, alpha: int = 255, scale: float = 1.0) -> None:
    w, h = int(430 * scale), int(540 * scale)
    layer = Image.new("RGBA", (w + 80, h + 80), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.rounded_rectangle([40, 40, 40 + w, 40 + h], radius=44, fill=(255, 255, 255, alpha))
    # a browser bar
    d.rounded_rectangle([40 + 30, 40 + 34, 40 + w - 30, 40 + 96], radius=18, fill=(226, 233, 255, alpha))
    # profile lines
    for i, yy in enumerate((150, 230, 310)):
        d.rounded_rectangle([40 + 44, 40 + yy, 40 + w - 44 - (40 if i == 2 else 0), 40 + yy + 26],
                            radius=13, fill=(180, 198, 245, alpha))
    # fingerprint dot
    cx, cy, r = 40 + w - 96, 40 + h - 92, 30
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(47, 107, 255, alpha))
    d.ellipse([cx - r + 12, cy - r + 12, cx + r - 12, cy + r - 12], fill=(255, 255, 255, alpha))
    layer = layer.rotate(angle, resample=Image.BICUBIC, expand=True)
    base.alpha_composite(layer, (x - layer.width // 2, y - layer.height // 2))


def main() -> int:
    OUT.mkdir(exist_ok=True)
    mask = squircle(S, 230)
    img = gradient(S).convert("RGBA")
    # light from the top: a soft white sheen
    sheen = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(sheen).ellipse([-S * 0.5, -S * 0.9, S * 1.5, S * 0.55], fill=(255, 255, 255, 22))
    sheen = sheen.filter(ImageFilter.GaussianBlur(70))
    img.alpha_composite(sheen)
    shadow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).ellipse([190, 700, 850, 900], fill=(8, 16, 60, 60))
    img.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(50)))
    cards = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    card(cards, 360, 560, 12, alpha=170, scale=0.92)
    card(cards, 250, 540, -14, alpha=210, scale=0.96)
    card(cards, 512, 520, 0, alpha=255, scale=1.0)
    img.alpha_composite(cards)
    img.putalpha(mask)

    png = OUT / "AppIcon-1024.png"
    img.save(png)
    iconset = OUT / "AppIcon.iconset"
    subprocess.run(["rm", "-rf", str(iconset)], check=True)
    iconset.mkdir()
    for base in (16, 32, 64, 128, 256, 512, 1024):
        img.resize((base, base), Image.LANCZOS).save(iconset / f"icon_{base}x{base}.png")
        if base * 2 <= 1024:
            img.resize((base * 2, base * 2), Image.LANCZOS).save(iconset / f"icon_{base}x{base}@2x.png")
    subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(ICNS)], check=True)
    subprocess.run(["rm", "-rf", str(iconset)], check=True)
    print(f"{ICNS} ({ICNS.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
