import asyncio, json, pathlib, tempfile, shutil, sys
from playwright.async_api import async_playwright

async def run(exe, args, label):
    work = pathlib.Path(tempfile.mkdtemp(prefix="peet-"))
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(str(work/"udd"), executable_path=exe, headless=True, args=args)
        page = await ctx.new_page()
        try:
            r = await page.goto("https://tls.peet.ws/api/all", wait_until="domcontentloaded", timeout=60000)
            body = await page.evaluate("() => document.body.innerText")
            d = json.loads(body)
            out = {"ja3": d.get("tls", {}).get("ja3_hash"), "ja4": d.get("tls", {}).get("ja4"),
                   "ext_order": (d.get("tls", {}).get("extensions") or [])[:6],
                   "ciphers": (d.get("tls", {}).get("ciphers") or [])[:5],
                   "akamai": d.get("http2", {}).get("akamai_fingerprint_hash")}
        except Exception as e:
            out = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
        await ctx.close()
    shutil.rmtree(work, ignore_errors=True)
    print(label, json.dumps(out)[:600])

asyncio.run(run(sys.argv[1], json.loads(sys.argv[2]), sys.argv[3]))
