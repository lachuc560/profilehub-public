"""Run the public anti-detect checks against one real persona and keep the evidence.

Same engine and the same identity the product draws (one seed, one device), so what
these pages see is what a marketplace would see. Each page is opened in the same
context, screenshotted, and its verdict text is stored; a few pages expose their own
result object and are read from there instead of from pixels.

    FPCHROMIUM_EXECUTABLE_PATH="$PWD/.dev/engines/fpc-148-macos/Chromium.app/Contents/MacOS/Chromium" \
    PYTHONPATH=backend backend/.venv/bin/python spikes/fingerprint_check/sites.py --os macos --wait 9

Output: out/sites/report.json plus out/sites/NN-<name>.png
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from profilehub.engines.fingerprint_chromium import FingerprintChromiumProvider  # noqa: E402

OUT = HERE / "out" / "sites"

SITES = [
    ("sannysoft", "https://bot.sannysoft.com/"),
    ("pixelscan", "https://pixelscan.net/"),
    ("creepjs", "https://abrahamjuliot.github.io/creepjs/"),
    ("amiunique", "https://amiunique.org/fingerprint"),
    ("coveryourtracks", "https://coveryourtracks.eff.org/"),
    ("fpjs-demo", "https://fingerprint.com/demo/"),
    ("whoer", "https://whoer.net/"),
    ("ipqualityscore", "https://www.ipqualityscore.com/free-ip-lookup-proxy-vpn-test"),
    ("scamalytics", "https://scamalytics.com/ip"),
    ("ipinfo", "https://ipinfo.io/"),
    ("browserleaks-webrtc", "https://browserleaks.com/webrtc"),
    ("browserleaks-canvas", "https://browserleaks.com/canvas"),
    ("browserleaks-webgl", "https://browserleaks.com/webgl"),
    ("dnsleaktest", "https://www.dnsleaktest.com/"),
    ("incolumitas", "https://bot.incolumitas.com/"),
    # Marketplaces: a proxy is only useful if these load. They block bare HTTP
    # clients, so the verdict has to come from the real engine, not from curl.
    ("ebay", "https://www.ebay.com/"),
    ("etsy", "https://www.etsy.com/"),
    ("poshmark", "https://poshmark.com/"),
    ("tiktokshop", "https://shop.tiktok.com/"),
    ("tiktok", "https://www.tiktok.com/"),
    ("facebook", "https://www.facebook.com/"),
]

_READ = r"""
() => {
  const text = (document.body?.innerText || "").replace(/\n{3,}/g, "\n\n").slice(0, 6000);
  const out = {title: document.title, text};
  const f = window.Fingerprint;
  if (f) {
    const keys = (o) => Object.entries(o || {}).filter(([, v]) => v === true).map(([k]) => k);
    out.creepjs = {
      lies: f.lies ? f.lies.totalLies : null,
      trash: ((f.trash && f.trash.trashBin) || []).map((t) => t.name + ': ' + t.value),
      headless: keys((f.headless || {}).headless), likeHeadless: keys((f.headless || {}).likeHeadless),
      stealth: keys((f.headless || {}).stealth),
    };
  }
  return out;
}
"""


def identity_for(seed: int, target_os: str, locale: str, timezone: str):
    from profilehub.engines import devices
    from profilehub.engines.fingerprint_chromium import IdentityRequest

    device = devices.draw("fingerprint_chromium", target_os, max_cores=16)
    request = IdentityRequest(target_os=target_os, locale=locale, timezone=timezone, geolocation=None,
                              seed=seed, brand="Chrome", device=device)
    return FingerprintChromiumProvider().generate_identity(request)


async def run(args: argparse.Namespace, identity, proxy=None) -> int:
    provider = FingerprintChromiumProvider()
    work = Path(tempfile.mkdtemp(prefix="ph-sites-"))
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    try:
        display = None if args.window == "headless" else "desktop"
        engine = provider.engine_for(identity, work, proxy, display)
        context = await engine.start()
        try:
            wanted = {x.strip() for x in args.only.split(",") if x.strip()}
            chosen = [s for s in SITES if not wanted or s[0] in wanted]
            for index, (name, url) in enumerate(chosen, 1):
                page = await context.new_page()
                started = time.monotonic()
                row = {"site": name, "url": url}
                try:
                    await page.goto(url, wait_until="domcontentloaded", timeout=60_000)
                    await page.wait_for_timeout(1500)
                    for label in ("Scan My Browser Now", "TEST YOUR BROWSER", "SEE YOUR BROWSER FINGERPRINT "
                                  "PROPERTIES", "Scan", "Start test", "Check fingerprint"):
                        try:
                            button = page.get_by_text(label, exact=False).first
                            if await button.count() and await button.is_visible():
                                await button.click(timeout=4000)
                                break
                        except Exception:  # noqa: BLE001 - a page without that button is normal
                            pass
                    await page.wait_for_timeout(args.wait * 1000)
                    row.update(await page.evaluate(_READ))
                except Exception as exc:  # noqa: BLE001 - a blocked page is a result
                    row["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
                finally:
                    with_suppress = getattr(context, "_impl", None)
                    try:
                        png = OUT / f"{index:02d}-{name}.png"
                        await page.screenshot(path=str(png), full_page=False)
                        row["screenshot"] = str(png.relative_to(HERE))
                    except Exception:  # noqa: BLE001
                        pass
                    await page.close()
                text = (row.get("text") or "").lower()
                blocked = [w for w in ("sorry", "something went wrong", "access denied", "pardon our interruption",
                                       "are you a human", "captcha", "unusual traffic", "request blocked",
                                       "checkpoint", "you must log in", "verify your identity", "browser not supported",
                                       "security check", "verify to continue", "drag the puzzle", "slide to verify",
                                       "press and hold", "confirm you are a human")
                           if w in text]
                # Cookie names only (never values): a platform that accepted the client
                # sets its normal session/identity cookies (datr, ttwid, ...).
                try:
                    row["cookies"] = sorted({c["name"] for c in await context.cookies()})
                except Exception:  # noqa: BLE001
                    row["cookies"] = []
                row["verdict"] = "blocked" if blocked or (row.get("title") or "").lower().startswith("error") else "ok"
                row["blocked_by"] = blocked
                row["seconds"] = round(time.monotonic() - started, 1)
                print(json.dumps({"site": name, "ok": "error" not in row, "verdict": row.get("verdict"),
                                  "title": (row.get("title") or "")[:60], "s": row["seconds"]}), flush=True)
                rows.append(row)
        finally:
            await engine.stop()
    finally:
        shutil.rmtree(work, ignore_errors=True)
    report = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
              "persona": {"os": args.os, "locale": args.locale, "timezone": args.timezone, "seed": args.seed},
              "rows": rows}
    (OUT / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nfile: {OUT / 'report.json'}")
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--os", default="macos" if sys.platform == "darwin" else "windows")
    parser.add_argument("--locale", default="en-US")
    parser.add_argument("--timezone", default="America/New_York")
    parser.add_argument("--seed", type=int, default=424242)
    parser.add_argument("--wait", type=int, default=9)
    parser.add_argument("--window", choices=("headless", "desktop"), default="headless",
                        help="desktop opens a real window: headless-only tells (noTaskbar) disappear")
    parser.add_argument("--only", default="", help="comma separated site names")
    parser.add_argument("--proxy", default=None, help="http://user:pass@host:port")
    args = parser.parse_args(argv)
    # Identity generation opens its own browser for the font check, so it must run
    # before this process has an event loop (the harness in check.py does the same).
    identity = identity_for(args.seed, args.os, args.locale, args.timezone)
    proxy = None
    if args.proxy:
        from urllib.parse import urlsplit
        from profilehub.engines.contract import ProxyConfig
        u = urlsplit(args.proxy)
        proxy = ProxyConfig(scheme=u.scheme or "http", host=u.hostname, port=u.port or 8080,
                            username=u.username, password=u.password)
    return asyncio.run(run(args, identity, proxy))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
