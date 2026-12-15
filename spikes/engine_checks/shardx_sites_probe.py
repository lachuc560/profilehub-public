"""Run the three decisive checks against the ShardX engine (headless, no proxy)."""
import asyncio, json, pathlib, sys, tempfile, shutil
sys.path.insert(0, "backend")
from playwright.async_api import async_playwright

ENGINE = "/tmp/shardx/engine/ShardX-Mac-arm64/ShardX.app/Contents/MacOS/ShardX"
FP = "/tmp/shardx/fp/shardx-fingerprints/mac-m1-air13.json"
CREEP = """() => { const f = window.Fingerprint || {};
  const keys = (o) => Object.entries(o || {}).filter(([, v]) => v === true).map(([k]) => k);
  return { lies: f.lies ? f.lies.totalLies : null,
           trash: ((f.trash && f.trash.trashBin) || []).map(t => t.name + ': ' + t.value),
           headless: keys((f.headless||{}).headless), likeHeadless: keys((f.headless||{}).likeHeadless) }; }"""

SITES = [("creepjs", "https://abrahamjuliot.github.io/creepjs/", CREEP, 22),
         ("sannysoft", "https://bot.sannysoft.com/", "() => document.body.innerText.slice(0, 900)", 3),
         ("webrtc", "https://browserleaks.com/webrtc", "() => document.body.innerText.slice(0, 900)", 5)]

async def main():
    work = pathlib.Path(tempfile.mkdtemp(prefix="shardx-sites-"))
    out = {}
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            str(work / "udd"), executable_path=ENGINE, headless=True,
            args=[f"--fingerprint-profile={FP}", "--no-first-run", "--hide-crash-restore-bubble"])
        for name, url, js, wait in SITES:
            page = await ctx.new_page()
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=60000)
                await page.wait_for_timeout(wait * 1000)
                out[name] = await page.evaluate(js)
            except Exception as e:
                out[name] = f"error: {type(e).__name__}"
            finally:
                await page.close()
        await ctx.close()
    shutil.rmtree(work, ignore_errors=True)
    print(json.dumps(out, ensure_ascii=False, indent=1)[:2600])

asyncio.run(main())
