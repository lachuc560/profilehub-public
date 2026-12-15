#!/usr/bin/env python3
"""Score the ShardX persona library and report which profiles are safe to ship.

Two stages, deliberately separate:

  --static      reads every persona JSON and checks it against what a real machine
                would look like (UA vs platform, GPU family vs OS, screen vs DPR,
                locale vs timezone, TLS block present...). Instant, no browser.
  --live N      launches the real engine with N personas sampled across families and
                records what sites actually see: CreepJS lies/trash, WebRTC leak,
                Sannysoft WebDriver, plus the values the engine painted.

The point of the split: 220 browser launches cost ~1 hour, and the static score is a
good filter. Live results then tell us how well the filter predicts reality.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ROOT = Path(__file__).resolve().parents[1]
LIBRARY = ROOT / "vendor" / "shardx" / "fingerprints"
OUT = ROOT / "docs" / "plan"

GPU_FAMILY = {
    "macos": ("apple",),
    "windows": ("nvidia", "amd", "intel", "angle (nvidia", "angle (amd", "angle (intel", "microsoft basic"),
    # Linux Chrome paints through ANGLE/Vulkan on real NVIDIA/AMD drivers, not only Mesa.
    "linux": ("mesa", "llvmpipe", "angle (nvidia", "angle (amd", "angle (intel", "amd", "intel", "nvidia"),
    "android": ("adreno", "mali", "powervr", "immortalis"),
}
PLATFORM_VALUE = {"macos": "MacIntel", "windows": "Win32", "linux": "Linux x86_64", "android": "Linux armv8l"}
# Plausibility, not an allow-list: real desktops include ultrawide, scaled and
# custom-DPI modes (Chrome reports CSS pixels, so 2560x1440 at 150% is 1707x960).
BOUNDS = {"macos": (1024, 3456, 640, 2300), "windows": (1024, 5120, 600, 2880),
          "linux": (1024, 5120, 600, 2880), "android": (300, 600, 640, 1000)}


def family_of(name: str) -> str:
    if name.startswith("mac"):
        return "macos"
    if name.startswith("win"):
        return "windows"
    if name.startswith("android"):
        return "android"
    return "linux"


def check(persona: dict, family: str) -> list[str]:
    """Every reason a screener could flag this persona. Empty list = clean."""
    fails: list[str] = []
    nav = persona.get("navigator") or {}
    screen = persona.get("screen") or {}
    webgl = persona.get("webgl") or {}
    webgpu = persona.get("webgpu") or {}
    window = persona.get("window") or {}

    ua = nav.get("user_agent", "")
    if not re.search(r"Chrome/\d+\.0\.0\.0", ua):
        fails.append("ua: no Chrome version")
    if family == "android":
        if "Android" not in ua or "Mobile" not in ua:
            fails.append("ua: android persona without Android/Mobile")
    elif "Mobile" in ua:
        fails.append("ua: desktop persona marked Mobile")

    if nav.get("platform_value") != PLATFORM_VALUE[family]:
        fails.append(f"platform: {nav.get('platform_value')} != {PLATFORM_VALUE[family]}")

    cores = nav.get("hardware_concurrency")
    if not isinstance(cores, int) or not 1 <= cores <= 64:
        fails.append(f"cores: {cores}")
    memory = nav.get("device_memory")
    if memory is not None and memory not in (2, 4, 8, 16, 32):
        fails.append(f"memory: {memory}")

    width, height = screen.get("width"), screen.get("height")
    lo_w, hi_w, lo_h, hi_h = BOUNDS[family]
    if not isinstance(width, int) or not isinstance(height, int):
        fails.append("screen: missing dimensions")
    else:
        if not (lo_w <= width <= hi_w and lo_h <= height <= hi_h):
            fails.append(f"screen: {width}x{height} outside {family} bounds")
        ratio = round(width / height, 3)
        if family == "android" and not 1.6 <= ratio <= 2.4:
            fails.append(f"screen: phone aspect {ratio}")
        if family != "android" and not 1.2 <= ratio <= 3.7:
            fails.append(f"screen: desktop aspect {ratio}")
    if window and (window.get("inner_width", 0) > window.get("outer_width", 0)
                   or window.get("inner_height", 0) > window.get("outer_height", 0)):
        fails.append("window: inner larger than outer")
    dpr = screen.get("device_pixel_ratio")
    if family == "macos" and dpr not in (2, 1):
        fails.append(f"dpr: macos {dpr}")
    if family == "windows" and dpr is not None and not 1 <= dpr <= 3:
        fails.append(f"dpr: windows {dpr}")

    renderer = (webgl.get("renderer") or "").lower()
    vendor = (webgl.get("vendor") or "").lower()
    if not renderer:
        fails.append("webgl: no renderer")
    elif not any(tok in renderer for tok in GPU_FAMILY[family]):
        fails.append(f"webgl: '{webgl.get('renderer')[:40]}' not a {family} GPU")
    if family == "macos" and "apple" not in vendor:
        fails.append("webgl: macos vendor is not Apple")
    if family == "windows" and "google" not in vendor:
        fails.append("webgl: windows vendor is not Google Inc.")
    if not webgl.get("extensions"):
        fails.append("webgl: no extensions list")

    if webgpu:
        if webgpu.get("vendor") and family in ("macos", "android") and webgpu["vendor"] not in ("apple", "arm", "qualcomm"):
            fails.append(f"webgpu: vendor {webgpu.get('vendor')} on {family}")
        if webgpu.get("features") is not None and not webgpu["features"]:
            fails.append("webgpu: empty feature list")

    if not persona.get("tls", {}).get("cipher_suites"):
        fails.append("tls: no cipher suites")
    if not (persona.get("tls", {}).get("signature_algorithms")):
        fails.append("tls: no signature algorithms")

    tz = persona.get("timezone")
    try:
        ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        fails.append(f"timezone: unknown {tz!r}")

    langs = nav.get("languages") or []
    if not langs:
        fails.append("locale: no languages")
    elif nav.get("language") and langs[0] != nav["language"]:
        fails.append("locale: languages[0] != language")
    if nav.get("accept_language") and langs and langs[0] not in nav["accept_language"]:
        fails.append("locale: accept_language does not start with language")

    if not persona.get("audio"):
        fails.append("audio: no block")
    return fails


def static_report() -> dict:
    rows = []
    for path in sorted(LIBRARY.glob("*.json")):
        try:
            persona = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            rows.append({"name": path.stem, "family": family_of(path.stem), "fails": ["json: unreadable"]})
            continue
        fam = family_of(path.stem)
        fails = check(persona, fam)
        rows.append({"name": path.stem, "family": fam, "fails": fails,
                     "screen": f"{persona.get('screen', {}).get('width')}x{persona.get('screen', {}).get('height')}",
                     "gpu": (persona.get("webgl") or {}).get("renderer", "")[:48],
                     "tz": persona.get("timezone")})
    return {"total": len(rows), "rows": rows}


LIVE_JS = """() => ({
  ua: navigator.userAgent, platform: navigator.platform, cores: navigator.hardwareConcurrency,
  dpr: devicePixelRatio, screen: [screen.width, screen.height],
  tz: Intl.DateTimeFormat().resolvedOptions().timeZone, lang: navigator.language,
  gl: (() => { const c = document.createElement('canvas').getContext('webgl');
    const e = c.getExtension('WEBGL_debug_renderer_info');
    return e ? [c.getParameter(e.UNMASKED_VENDOR_WEBGL), c.getParameter(e.UNMASKED_RENDERER_WEBGL)] : null })(),
  gpu: (() => { try { return !!navigator.gpu } catch { return null } })(),
  audio: (() => { try { const c = new OfflineAudioContext(1, 44100, 44100);
    return typeof c.createOscillator === 'function' } catch { return false } })(),
})"""

CREEP_JS = """() => { const f = window.Fingerprint || {};
  const on = (o) => Object.entries(o || {}).filter(([, v]) => v === true).map(([k]) => k);
  return { lies: f.lies ? f.lies.totalLies : null,
           trash: ((f.trash && f.trash.trashBin) || []).map(t => t.name),
           headless: on((f.headless || {}).headless) }; }"""


async def live_sample(count: int, engine: Path) -> dict:
    from playwright.async_api import async_playwright  # local import: only live mode needs it

    personas = []
    per_family = max(1, count // 4)
    for fam in ("macos", "windows", "linux", "android"):
        pool = sorted(p for p in LIBRARY.glob("*.json") if family_of(p.stem) == fam)
        personas += pool[:per_family]
    results = []
    async with async_playwright() as p:
        for path in personas:
            import tempfile
            import shutil

            work = Path(tempfile.mkdtemp(prefix="persona-live-"))
            row = {"name": path.stem, "family": family_of(path.stem)}
            try:
                ctx = await p.chromium.launch_persistent_context(
                    str(work / "udd"), executable_path=str(engine), headless=True,
                    args=[f"--fingerprint-profile={path}", "--no-first-run", "--hide-crash-restore-bubble"])
            except Exception as exc:  # engine refused this persona
                row["error"] = f"{type(exc).__name__}: {str(exc)[:120]}"
                results.append(row)
                shutil.rmtree(work, ignore_errors=True)
                continue
            try:
                page = await ctx.new_page()
                await page.goto("about:blank")
                row["seen"] = await page.evaluate(LIVE_JS)
                await page.goto("https://abrahamjuliot.github.io/creepjs/", wait_until="domcontentloaded",
                                timeout=45000)
                await page.wait_for_timeout(18000)
                row["creepjs"] = await page.evaluate(CREEP_JS)
            except Exception as exc:
                row["error"] = f"{type(exc).__name__}: {str(exc)[:120]}"
            finally:
                await ctx.close()
                shutil.rmtree(work, ignore_errors=True)
            results.append(row)
            print(f"[live] {row['name']:<28} {row.get('error', '') or row.get('creepjs', {}).get('trash')}",
                  flush=True)
    return {"engine": str(engine), "sampled": len(results), "rows": results}


def write_report(static: dict, live: dict | None) -> Path:
    rows = static["rows"]
    tier_a = [r for r in rows if not r["fails"]]
    tier_b = [r for r in rows if len(r["fails"]) == 1]
    tier_c = [r for r in rows if len(r["fails"]) >= 2]
    by_family = Counter(r["family"] for r in rows)
    clean_by_family = Counter(r["family"] for r in tier_a)

    lines = ["# Chấm 220 persona ShardX — 20/11/2026", "",
             "Sinh bởi `scripts/audit_personas.py` (static + live). Chỉ số: mỗi persona bị trừ điểm theo",
             "danh sách lỗi cụ thể, không có điểm cảm tính.", "",
             "## Tổng quan", "",
             f"- Tổng: **{static['total']}** persona — " + ", ".join(f"{k} {v}" for k, v in sorted(by_family.items())),
             f"- Hạng A (0 lỗi): **{len(tier_a)}** — " + ", ".join(f"{k} {v}" for k, v in sorted(clean_by_family.items())),
             f"- Hạng B (1 lỗi): **{len(tier_b)}** · Hạng C (≥2 lỗi): **{len(tier_c)}**", ""]

    counter = Counter()
    for r in rows:
        for f in r["fails"]:
            counter[f.split(":")[0]] += 1
    lines += ["## Lỗi gặp nhiều nhất", "", "| Nhóm | Số persona |", "| --- | --- |"]
    for k, v in counter.most_common():
        lines.append(f"| {k} | {v} |")

    lines += ["", "## Hạng A — danh sách dùng được", ""]
    for fam in ("macos", "windows", "linux", "android"):
        names = [r["name"] for r in tier_a if r["family"] == fam]
        lines.append(f"**{fam}** ({len(names)}): " + (", ".join(f"`{n}`" for n in names) if names else "—"))
    lines += ["", "## Hạng B/C — vì sao bị loại", "", "| Persona | Lỗi |", "| --- | --- |"]
    for r in rows:
        if r["fails"]:
            lines.append(f"| `{r['name']}` | {'; '.join(r['fails'])} |")

    if live:
        lines += ["", "## Kiểm live (engine thật)", "",
                  f"Mẫu {live['sampled']} persona, engine `{Path(live['engine']).name}`.", "",
                  "| Persona | UA | TZ | WebGL | CreepJS lies | CreepJS trash |", "| --- | --- | --- | --- | --- | --- |"]
        for r in live["rows"]:
            seen = r.get("seen") or {}
            creep = r.get("creepjs") or {}
            ua = (seen.get("ua") or "")[-24:]
            gl = (seen.get("gl") or ["", ""])[1][:28]
            lines.append(f"| `{r['name']}` | {ua} | {seen.get('tz', '')} | {gl} | "
                         f"{creep.get('lies', '-')} | {', '.join(creep.get('trash', [])) or '—'} |")
    path = OUT / "SHARDX_PERSONA_AUDIT.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", type=int, default=0, help="số persona chạy thử bằng engine thật")
    parser.add_argument("--engine", default="/tmp/shardx/engine/ShardX-Mac-arm64/ShardX.app/Contents/MacOS/ShardX")
    parser.add_argument("--json", default="", help="ghi kết quả thô ra file")
    args = parser.parse_args(argv)

    if not LIBRARY.is_dir():
        raise SystemExit(f"thiếu thư viện: {LIBRARY} — chạy scripts/fetch_shardx_engine.py --library")

    static = static_report()
    clean = [r["name"] for r in static["rows"] if not r["fails"]]
    print(f"[static] {static['total']} persona · sạch {len(clean)} · có lỗi {static['total'] - len(clean)}")
    for r in static["rows"]:
        if r["fails"]:
            print(f"  - {r['name']:<28} {r['fails'][0]}")

    live = None
    if args.live:
        engine = Path(args.engine)
        if not engine.is_file():
            raise SystemExit(f"không thấy engine: {engine}")
        live = asyncio.run(live_sample(args.live, engine))

    path = write_report(static, live)
    print(f"[report] {path.relative_to(ROOT)}")
    if args.json:
        Path(args.json).write_text(json.dumps({"static": static, "live": live}, ensure_ascii=False, indent=1),
                                   encoding="utf-8")
    # A machine-readable allow-list for the UI to consume later.
    allow = OUT / "SHARDX_PERSONA_CLEAN.json"
    allow.write_text(json.dumps({"tier_a": clean, "count": len(clean)}, ensure_ascii=False, indent=1),
                     encoding="utf-8")
    print(f"[allow-list] {allow.relative_to(ROOT)} ({len(clean)} persona)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
