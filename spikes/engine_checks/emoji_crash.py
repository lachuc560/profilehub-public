"""Engine upgrade gate: does fingerprint-chromium crash drawing emoji on a canvas?

Run inside the runtime image (headed on Xvfb, as the runtime runs):

    docker run --rm --platform linux/amd64 --network none --read-only --tmpfs /tmp:mode=1777 \
      --tmpfs /run/ph:uid=10001,gid=10001,mode=0700 --shm-size 1g --cap-drop=ALL \
      --security-opt no-new-privileges --security-opt seccomp=runtime/seccomp/browser-userns.json \
      -v $PWD/spikes/engine_checks/emoji_crash.py:/e.py:ro --entrypoint sh ph-runtime-fpchromium:dev-amd64 \
      -c 'mkdir -p /run/ph/tmp /run/ph/home && (Xvfb :99 -screen 0 1920x1080x24 -nolisten tcp -ac &) \
          && sleep 2 && DISPLAY=:99 python /e.py headed 30'

2026-10-11: 148.0.7778.215 crashed 0 of 30; 150.0.7871.186 crashed 28 of 30.
An upgrade needs 0 crashes here, the M2 E2E and the probe comparison.
"""
import asyncio, sys, tempfile
from pathlib import Path
from random import Random
from profilehub.engines import get_provider, devices as D
from profilehub.engines.contract import IdentityRequest
from profilehub.vendor.foxprofile.chrome_engine import probe
HEADED = sys.argv[1] == "headed"
HEAVY = r"""() => { const c = document.createElement('canvas'); c.width = 600; c.height = 200; const x = c.getContext('2d');
  const em = '😀😂🥰😍🤩🎉👍❤️🔥✨🙏💯🌸🍀🎁🛍️📦🚚⭐️🇻🇳🇺🇸👨‍👩‍👧‍👦🏳️‍🌈';
  for (const size of [12, 18, 24, 36, 48]) { x.font = size + 'px sans-serif'; x.fillText(em, 2, size + 4); x.strokeText(em, 2, size * 2); }
  return c.toDataURL().length; }"""
N = int(sys.argv[2])
async def main():
    crashes = fails = 0
    for i in range(N):
        os_ = ("windows", "macos", "linux")[i % 3]
        p = get_provider("fingerprint_chromium")
        ident = p.generate_identity(IdentityRequest(os_, "vi-VN", "Asia/Ho_Chi_Minh",
                                                    device=D.draw("fingerprint_chromium", os_, rng=Random(i))))
        ctx = await p.start(ident, Path(tempfile.mkdtemp(dir="/tmp")), None, ":99" if HEADED else None)
        try:
            async with probe.ProbeServer() as server:
                page = ctx.pages[0] if ctx.pages else await ctx.new_page()
                await page.goto(server.url + "/")
                for _ in range(3):
                    n = await asyncio.wait_for(page.evaluate(probe.EMOJI_CANVAS_JS), 20)
                    n = n and await asyncio.wait_for(page.evaluate(HEAVY), 20)
                    if not n > 0:
                        fails += 1
            c = list(p._engine.crashes)
            if c:
                crashes += 1
                print("CRASH", i, os_, c, flush=True)
        except Exception as e:
            crashes += 1
            print("ERROR", i, os_, type(e).__name__, str(e)[:150], flush=True)
        finally:
            await p.stop()
    print(f"{'headed' if HEADED else 'headless'}: {N} launches, crashed {crashes}, empty {fails}")
asyncio.run(main())
