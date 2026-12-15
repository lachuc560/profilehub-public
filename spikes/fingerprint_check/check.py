"""Do two profiles really look like two machines? Measure it (P1b, evidence).

This is the check a marketplace's anti-fraud sees: it starts the real
fingerprint-chromium build, with a real identity drawn the way the product draws
it (one unique seed per profile), loads the probe page and records what a page can
read: user agent, platform, languages, cores, memory, timezone, `navigator.webdriver`,
canvas hash, WebGL vendor/renderer, audio hash, WebDriver/CDP tells, WebRTC
candidates. Then it compares profiles with each other.

    FPCHROMIUM_EXECUTABLE_PATH="$PWD/.dev/engines/fpc-148-macos/Chromium.app/Contents/MacOS/Chromium" \
    PYTHONPATH=backend backend/.venv/bin/python spikes/fingerprint_check/check.py --profiles 3

Output: one line per profile with the hashes, a distinctness table (canvas / audio /
WebGL / UA), and a report file `spikes/fingerprint_check/out/report.json`.
Exit code 1 when a pair shares canvas or audio, or when the probe reports an issue.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import shutil
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from profilehub.engines import devices  # noqa: E402
from profilehub.engines.contract import Geolocation, IdentityRequest  # noqa: E402
from profilehub.engines.fingerprint_chromium import FingerprintChromiumProvider  # noqa: E402
from profilehub.vendor.foxprofile.chrome_engine import probe  # noqa: E402

OUT = HERE / "out"
CREEPJS = "https://abrahamjuliot.github.io/creepjs/"
# The objective half of CreepJS's trust score (their own docs say the "crowd
# blending" percentage needs their server, so it is out of scope): lies, trash,
# and the headless / like-headless / stealth tells.
_CREEP_JS = r"""
() => {
  const f = window.Fingerprint || {};
  const keys = (o) => Object.entries(o || {}).filter(([, v]) => v === true).map(([k]) => k);
  const h = f.headless || {};
  return {
    ready: Boolean(f.lies),
    lies: f.lies ? f.lies.totalLies : null,
    liesIn: Object.keys((f.lies && f.lies.data) || {}),
    trash: ((f.trash && f.trash.trashBin) || []).map((t) => t.name + ': ' + t.value),
    likeHeadless: keys(h.likeHeadless), headless: keys(h.headless), stealth: keys(h.stealth),
  };
}
"""
# fingerprintjs-style audio: the whole 1 s render, hashed. The vendored probe keeps
# only 500 samples of a deterministic tail, which is too coarse to see the engine's
# per-seed audio noise; this one is what a site actually hashes.
_AUDIO_JS = r"""
async () => {
  // No crypto.subtle on an about:blank page (opaque origin), so hash in JS: FNV-1a
  // over the rounded samples is stable across runs and sensitive to the last bit.
  const ac = new OfflineAudioContext(1, 44100, 44100);
  const osc = ac.createOscillator(); osc.type = 'triangle'; osc.frequency.value = 10000;
  const comp = ac.createDynamicsCompressor();
  osc.connect(comp); comp.connect(ac.destination); osc.start(0);
  const buf = await ac.startRendering();
  const data = buf.getChannelData(0);
  let h = 2166136261 >>> 0;
  for (let i = 0; i < data.length; i++) {
    h ^= (Math.round(data[i] * 1e7) | 0);
    h = Math.imul(h, 16777619) >>> 0;
  }
  return h.toString(16);
}
"""
KEEP = (
    "userAgent", "platform", "languages", "hardwareConcurrency", "deviceMemory", "timezone", "webdriver",
    "canvas", "webgl", "audio", "cdp", "webrtc",
)


def identity_for(seed: int, target_os: str, locale: str, timezone: str, geo: Geolocation | None,
                 provider: FingerprintChromiumProvider):
    device = devices.draw("fingerprint_chromium", target_os, max_cores=16)
    request = IdentityRequest(target_os=target_os, locale=locale, timezone=timezone, geolocation=geo,
                              seed=seed, brand="Chrome", device=device)
    return provider.generate_identity(request)


async def creep_check(page) -> dict:
    """Open CreepJS and read its verdict. Their own harness waits up to 40 s; the
    page fills `window.Fingerprint` in stages."""
    try:
        await page.goto(CREEPJS, wait_until="domcontentloaded", timeout=60_000)
    except Exception as exc:  # noqa: BLE001 - offline is a result, not a crash
        return {"error": f"cannot open CreepJS: {type(exc).__name__}", "verdict": "unmeasured"}
    for _ in range(22):
        await page.wait_for_timeout(2000)
        try:
            result = await page.evaluate(_CREEP_JS)
        except Exception:  # noqa: BLE001 - page still navigating
            continue
        if result.get("ready"):
            dirty = (result["lies"] or 0) > 0 or bool(result["trash"]) or bool(
                result["headless"] or result["likeHeadless"] or result["stealth"])
            return {**result, "verdict": "flagged" if dirty else "clean"}
    return {"verdict": "timeout"}


async def measure(identity, provider: FingerprintChromiumProvider, creepjs: bool = False) -> dict:
    profile_dir = Path(tempfile.mkdtemp(prefix="ph-fpcheck-"))
    engine = provider.engine_for(identity, profile_dir, None, None)
    try:
        context = await engine.start()
        try:
            fp = await probe.collect(context)
            page = await context.new_page()
            try:
                fp["audioRich"] = await page.evaluate(_AUDIO_JS)
                if creepjs:
                    fp["creepjs"] = await creep_check(page)
            finally:
                await page.close()
        finally:
            await engine.stop()
    finally:
        shutil.rmtree(profile_dir, ignore_errors=True)
    persona = provider._persona(identity)  # noqa: SLF001 - the probe's check needs it
    issues = [str(i) for i in probe.check(persona, fp)]
    return {"fingerprint": fp, "issues": issues}


def summarise(seed: int, identity, fp: dict) -> dict:
    """What a page reads, flattened. `main` is the identity as the page's own
    script sees it; canvasHash/audioHash are the noise a site hashes."""
    main = fp.get("main") or {}
    ua_data = fp.get("uaData") or {}
    return {
        "seed": seed,
        "os": identity.target_os,
        "locale": identity.locale,
        "timezone": identity.timezone,
        "ua": main.get("userAgent"),
        "platform": main.get("platform"),
        "languages": main.get("languages"),
        "cores": main.get("hardwareConcurrency"),
        "memory": main.get("deviceMemory"),
        "timezone_seen": main.get("timezone"),
        "webdriver": main.get("webdriver"),
        "canvas": fp.get("canvasHash"),
        "audio": fp.get("audioHash"),
        "audio_rich": fp.get("audioRich"),
        "webgl": fp.get("webgl"),
        "ua_ch": {"architecture": ua_data.get("architecture"), "platform": ua_data.get("platform"),
                  "brands": [b.get("brand") for b in ua_data.get("brands") or []]},
        "screen": fp.get("screen"),
        "scrollbar": fp.get("scrollbarWidth"),
        "cdp": fp.get("cdpDetected"),
        "webrtc": fp.get("webrtcCandidates"),
        "issues": [],
        "raw": fp,
    }


def build_identities(args: argparse.Namespace, provider: FingerprintChromiumProvider) -> list:
    """Identity generation runs its own event loop (the font check starts a browser),
    so it happens before ours: one loop per profile would otherwise nest."""
    out = []
    for n in range(args.profiles):
        seed = 424242 + n * 7919 if args.seed is None else args.seed + n * 7919
        out.append((seed, identity_for(seed, args.os, args.locale, args.timezone,
                                       Geolocation(args.lat, args.lon, 50) if args.lat is not None else None,
                                       provider)))
    return out


async def run(args: argparse.Namespace, identities: list) -> int:
    provider = FingerprintChromiumProvider()
    rows = []
    for seed, identity in identities:
        started = time.monotonic()
        measured = await measure(identity, provider, creepjs=args.creepjs)
        row = summarise(seed, identity, measured["fingerprint"])
        row["issues"] = measured["issues"]
        row["creepjs"] = (measured["fingerprint"].get("creepjs") or {})
        row["ms"] = int((time.monotonic() - started) * 1000)
        rows.append(row)
        print(json.dumps({k: row[k] for k in ("seed", "os", "locale", "timezone", "cores", "timezone_seen",
                                              "webdriver", "cdp", "canvas", "audio", "issues")},
                         ensure_ascii=False),
              flush=True)

    # --- distinctness -----------------------------------------------------
    def collide(key: str) -> list[tuple[int, int]]:
        seen: dict[object, int] = {}
        out = []
        for n, row in enumerate(rows):
            value = json.dumps(row[key], sort_keys=True) if isinstance(row[key], (dict, list)) else row[key]
            if value in seen:
                out.append((seen[value], n))
            else:
                seen[value] = n
        return out

    creep_rows = [r for r in rows if r.get("creepjs")]
    report = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "rows": rows,
              "collisions": {k: collide(k) for k in ("canvas", "audio", "audio_rich", "webgl", "ua")},
              "creepjs": {str(r["seed"]): r["creepjs"] for r in creep_rows}}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    print("\n== so sánh ==")
    print(f"{'seed':>8} {'canvas':>10} {'audio':>10} {'webgl renderer':<46} {'tz':<20} {'webdriver'}")
    for row in rows:
        print(f"{row['seed']:>8} {str(row['canvas'])[:10]:>10} {str(row['audio_rich'])[:10]:>10} "
              f"{str((row['webgl'] or {}).get('renderer'))[:46]:<46} {str(row['timezone_seen'])[:20]:<20} "
              f"{row['webdriver']}")

    bad_pairs = {k: v for k, v in report["collisions"].items() if v and k in ("canvas", "audio_rich")}
    issue_rows = [r for r in rows if r["issues"]]
    for r in creep_rows:
        c = r["creepjs"]
        print(f"CreepJS seed {r['seed']}: {c.get('verdict')} · lies={c.get('lies')} · trash={len(c.get('trash') or [])}"
              f" · headless={c.get('headless')} · likeHeadless={c.get('likeHeadless')} · stealth={c.get('stealth')}")
    creep_failed = [r for r in creep_rows if r["creepjs"].get("verdict") != "clean"]
    print(f"\nfile: {OUT / 'report.json'}")
    if bad_pairs:
        print(f"TRÙNG: {bad_pairs}")
    if issue_rows:
        for r in issue_rows:
            print(f"ISSUE seed {r['seed']}: {r['issues']}")
    ok = not bad_pairs and not issue_rows and not creep_failed
    print("KẾT LUẬN:", "mỗi profile là một máy khác nhau, không lộ dấu tự động hoá" if ok else "CÓ VẤN ĐỀ")
    return 0 if ok else 1


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Đo fingerprint thật của N profile")
    parser.add_argument("--profiles", type=int, default=3)
    # The persona must be the host's OS on a desktop (fonts/scrollbars are real here);
    # a Windows persona on a Mac shows 0px scrollbars, which is itself a tell.
    parser.add_argument("--os", default=platform.system().lower().replace("darwin", "macos"),
                        choices=("windows", "macos", "linux"))
    parser.add_argument("--locale", default="en-US")
    parser.add_argument("--timezone", default="America/New_York")
    parser.add_argument("--lat", type=float, default=None)
    parser.add_argument("--lon", type=float, default=None)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--creepjs", action="store_true", help="also open CreepJS and read lies/trash/headless")
    args = parser.parse_args(argv)
    if not os.environ.get("FPCHROMIUM_EXECUTABLE_PATH"):
        print("thiếu FPCHROMIUM_EXECUTABLE_PATH (đường dẫn tới Chromium của fpc 148)", file=sys.stderr)
        return 2
    identities = build_identities(args, FingerprintChromiumProvider())
    return asyncio.run(run(args, identities))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
