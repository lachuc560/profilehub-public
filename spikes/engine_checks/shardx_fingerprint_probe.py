"""Measure the ShardX (ShardBrowser) Chromium 157 engine with a library fingerprint."""
import asyncio, json, pathlib, subprocess, sys, tempfile, shutil
sys.path.insert(0, "backend")
from playwright.async_api import async_playwright

ENGINE = "/tmp/shardx/engine/ShardX-Mac-arm64/ShardX.app/Contents/MacOS/ShardX"
FP = "/tmp/shardx/fp/shardx-fingerprints/mac-m1-air13.json"

PROBE = """() => ({
  ua: navigator.userAgent, platform: navigator.platform, cores: navigator.hardwareConcurrency,
  mem: navigator.deviceMemory, langs: navigator.languages, webdriver: navigator.webdriver,
  tz: Intl.DateTimeFormat().resolvedOptions().timeZone,
  gl: (() => { const c=document.createElement('canvas').getContext('webgl');
    const d=c.getExtension('WEBGL_debug_renderer_info');
    return d ? [c.getParameter(d.UNMASKED_VENDOR_WEBGL), c.getParameter(d.UNMASKED_RENDERER_WEBGL)] : null })(),
  gpu: (() => { try { return !!navigator.gpu } catch { return null } })(),
})"""

async def main():
    work = pathlib.Path(tempfile.mkdtemp(prefix="shardx-probe-"))
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            str(work / "udd"), executable_path=ENGINE, headless=True,
            args=[f"--fingerprint-profile={FP}", "--no-first-run", "--no-default-browser-check",
                  "--hide-crash-restore-bubble"],
        )
        page = await ctx.new_page()
        await page.goto("about:blank")
        print(json.dumps(await page.evaluate(PROBE), ensure_ascii=False))
        await ctx.close()
    shutil.rmtree(work, ignore_errors=True)

asyncio.run(main())
