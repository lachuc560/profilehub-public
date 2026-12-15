"""D1 spike: fingerprint-chromium 148 run natively on this Mac (desktop mode).

What it answers, on real hardware instead of Docker/Xvfb:
  1. Two macOS profiles on one Mac: which values differ per profile (seed) and
     which come from the machine (GPU, screen, fonts, voices).
  2. A Windows profile on a Mac: what still shows macOS (why the app pins a
     profile to hosts of its own OS).
  3. Moving a profile to "another machine": (a) the user-data directory copied
     as is, (b) a fresh directory plus the exported cookies / web storage
     (storage_state), which is what crosses Windows machines, where DPAPI ties
     the on-disk cookie key to the machine.

Only a loopback test site is visited; no proxy, no real account.

    FPC_MAC_APP=/path/Chromium.app PYTHONPATH=backend backend/.venv/bin/python spikes/desktop_d1/mac_native.py

Windows are headful but placed off screen ("offscreen"), so the real GPU path
is measured. Output: spikes/desktop_d1/out/report.json.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from profilehub.vendor.foxprofile.chrome_engine.engine import ChromeEngine
from profilehub.vendor.foxprofile.chrome_engine.persona import Persona

OUT = Path(__file__).resolve().parent / "out"
APP = Path(os.environ.get("FPC_MAC_APP", ""))
EXE = APP / "Contents" / "MacOS" / "Chromium"

PAGE = b"""<!doctype html><meta charset=utf-8><title>d1</title><body>d1</body>"""

# Fonts that exist on only one OS by default: present = the host leaks through.
MAC_FONTS = ["Helvetica Neue", "Menlo", "Apple Color Emoji", "Avenir", "Geneva", "Lucida Grande",
             "Apple SD Gothic Neo", "Hiragino Sans", "PingFang SC", "Monaco", "Optima", "Futura"]
WIN_FONTS = ["Segoe UI", "Calibri", "Cambria", "Consolas", "Tahoma", "Segoe UI Emoji", "Malgun Gothic",
             "Microsoft YaHei", "MS Gothic", "Franklin Gothic Medium", "Ebrima", "Gadugi"]

COLLECT_JS = r"""
async ({mac, win}) => {
  const sha = async (s) => {
    const b = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(s));
    return [...new Uint8Array(b)].slice(0, 8).map(x => x.toString(16).padStart(2, '0')).join('');
  };
  const out = {};
  out.userAgent = navigator.userAgent;
  out.platform = navigator.platform;
  out.hardwareConcurrency = navigator.hardwareConcurrency;
  out.deviceMemory = navigator.deviceMemory;
  out.languages = navigator.languages;
  out.timezone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  out.webdriver = navigator.webdriver;
  try {
    const h = await navigator.userAgentData.getHighEntropyValues(
      ['platform', 'platformVersion', 'architecture', 'model', 'fullVersionList']);
    out.uaData = {platform: h.platform, platformVersion: h.platformVersion, architecture: h.architecture,
                  brands: (h.fullVersionList || []).map(b => b.brand + ' ' + b.version)};
  } catch (e) { out.uaData = 'error: ' + e; }
  out.screen = {w: screen.width, h: screen.height, availW: screen.availWidth, availH: screen.availHeight,
                dpr: devicePixelRatio, depth: screen.colorDepth};
  // WebGL: reported GPU + a pixel hash of a fixed scene
  try {
    const c = document.createElement('canvas'); c.width = 64; c.height = 64;
    const gl = c.getContext('webgl');
    const ext = gl.getExtension('WEBGL_debug_renderer_info');
    out.webglVendor = ext ? gl.getParameter(ext.UNMASKED_VENDOR_WEBGL) : gl.getParameter(gl.VENDOR);
    out.webglRenderer = ext ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER);
    const vs = gl.createShader(gl.VERTEX_SHADER);
    gl.shaderSource(vs, 'attribute vec2 p;void main(){gl_Position=vec4(p,0,1);}'); gl.compileShader(vs);
    const fs = gl.createShader(gl.FRAGMENT_SHADER);
    gl.shaderSource(fs, 'precision mediump float;void main(){gl_FragColor=vec4(gl_FragCoord.x/64.0,gl_FragCoord.y/64.0,0.37,1);}');
    gl.compileShader(fs);
    const pr = gl.createProgram(); gl.attachShader(pr, vs); gl.attachShader(pr, fs); gl.linkProgram(pr); gl.useProgram(pr);
    const buf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1,-1, 1,-1, 0,1]), gl.STATIC_DRAW);
    const loc = gl.getAttribLocation(pr, 'p'); gl.enableVertexAttribArray(loc);
    gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0); gl.drawArrays(gl.TRIANGLES, 0, 3);
    const px = new Uint8Array(64 * 64 * 4); gl.readPixels(0, 0, 64, 64, gl.RGBA, gl.UNSIGNED_BYTE, px);
    out.webglPixels = await sha(px.join(','));
  } catch (e) { out.webglVendor = 'error: ' + e; }
  // Canvas 2D: text, emoji, shapes
  {
    const c = document.createElement('canvas'); c.width = 280; c.height = 60;
    const x = c.getContext('2d');
    x.textBaseline = 'top'; x.font = '16px Arial'; x.fillStyle = '#f60'; x.fillRect(100, 1, 62, 20);
    x.fillStyle = '#069'; x.fillText('ProfileHub d1 éß', 2, 15);
    x.font = '24px sans-serif'; x.fillText('😀🎉👍', 150, 25);
    out.canvas = await sha(c.toDataURL());
    const e = document.createElement('canvas'); e.width = 40; e.height = 40;
    const ex = e.getContext('2d'); ex.font = '32px sans-serif'; ex.textBaseline = 'top'; ex.fillText('😀', 0, 0);
    out.emojiOnly = await sha(e.toDataURL());
  }
  // Audio
  try {
    const ac = new OfflineAudioContext(1, 44100, 44100);
    const o = ac.createOscillator(); o.type = 'triangle'; o.frequency.value = 10000;
    const comp = ac.createDynamicsCompressor(); o.connect(comp); comp.connect(ac.destination); o.start(0);
    const buf = await ac.startRendering(); const d = buf.getChannelData(0);
    let s = 0; for (let i = 4500; i < 5000; i++) s += Math.abs(d[i]);
    out.audio = s.toFixed(10);
  } catch (e) { out.audio = 'error: ' + e; }
  // Fonts: width test against the generic fallbacks
  {
    const span = document.createElement('span'); span.style.fontSize = '72px'; span.textContent = 'mmmmmmmmmmlli1WQ';
    span.style.position = 'absolute'; span.style.left = '-9999px'; document.body.appendChild(span);
    const base = {};
    for (const g of ['monospace', 'sans-serif', 'serif']) { span.style.fontFamily = g; base[g] = span.offsetWidth + 'x' + span.offsetHeight; }
    const has = (f) => ['monospace', 'sans-serif', 'serif'].some(g => {
      span.style.fontFamily = `"${f}",${g}`; return span.offsetWidth + 'x' + span.offsetHeight !== base[g]; });
    out.fontsMac = mac.filter(has); out.fontsWin = win.filter(has);
    span.remove();
  }
  // Scrollbar width (macOS overlay scrollbars are 0)
  {
    const d = document.createElement('div'); d.style.cssText = 'width:100px;height:100px;overflow:scroll;position:absolute;top:-999px';
    document.body.appendChild(d); out.scrollbarWidth = d.offsetWidth - d.clientWidth; d.remove();
  }
  // Speech voices: OS voice names
  out.voices = await new Promise(res => {
    const done = () => { const v = speechSynthesis.getVoices(); res({count: v.length, sample: v.slice(0, 4).map(x => x.name)}); };
    if (speechSynthesis.getVoices().length) done(); else { speechSynthesis.onvoiceschanged = done; setTimeout(done, 1500); }
  });
  out.cookie = document.cookie;
  out.localStorage = localStorage.getItem('d1');
  return out;
}
"""


class Site(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        if self.path.startswith("/set"):
            # A login-like cookie: persistent, HttpOnly, SameSite=Lax.
            self.send_header("Set-Cookie", "session=d1-login-token; Max-Age=86400; Path=/; HttpOnly; SameSite=Lax")
        self.end_headers()
        seen = "yes" if "session=d1-login-token" in (self.headers.get("Cookie") or "") else "no"
        self.wfile.write(PAGE.replace(b"d1</body>", b"server-saw-session=" + seen.encode() + b"</body>"))


def serve() -> tuple[ThreadingHTTPServer, str]:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


async def run(profile_dir: Path, persona: Persona, url: str, *, before=None, storage=None) -> dict:
    engine = ChromeEngine(profile_dir, persona=persona, headless="offscreen", geoip=False, executable=EXE)
    ctx = await engine.start()
    try:
        if storage is not None:  # the import path: cookies + localStorage from another machine
            await ctx.add_cookies(storage["cookies"])
        page = await ctx.new_page()
        await page.goto(url + (before or "/"), wait_until="load")
        if storage is not None:
            for origin in storage.get("origins", []):
                if url.startswith(origin["origin"]):
                    for item in origin.get("localStorage", []):
                        await page.evaluate("([k, v]) => localStorage.setItem(k, v)", [item["name"], item["value"]])
            await page.goto(url + "/", wait_until="load")
        if before == "/set":
            await page.evaluate("() => localStorage.setItem('d1', 'kept-' + Date.now())")
            await page.goto(url + "/", wait_until="load")
        data = await page.evaluate(COLLECT_JS, {"mac": MAC_FONTS, "win": WIN_FONTS})
        data["serverSawSession"] = "server-saw-session=yes" in await page.content()
        data["args"] = [a for a in engine.args if a.startswith("--fingerprint") or a.startswith("--password")]
        data["warnings"] = engine.warnings
        data["crashes"] = engine.crashes
        state = await ctx.storage_state()
        await page.close()
        return {"data": data, "state": state}
    finally:
        await engine.stop()


def diff(a: dict, b: dict) -> dict:
    keys = sorted(set(a) | set(b))
    return {k: ("same" if a.get(k) == b.get(k) else "differs") for k in keys
            if k not in ("args", "warnings", "crashes", "cookie", "localStorage", "serverSawSession")}


async def main() -> int:
    if not EXE.is_file():
        print("set FPC_MAC_APP to the Chromium.app of fingerprint-chromium", file=sys.stderr)
        return 2
    OUT.mkdir(exist_ok=True)
    srv, url = serve()
    tmp = Path(tempfile.mkdtemp(prefix="d1-"))
    report: dict = {"host": {"platform": sys.platform}}
    try:
        mac1 = Persona(seed=1111, platform="macos", platform_version="15.6.1", hardware_concurrency=10,
                       timezone="America/Chicago", locale="en-US")
        mac2 = Persona(seed=2222, platform="macos", platform_version="15.6.1", hardware_concurrency=8,
                       timezone="America/New_York", locale="en-US")
        win = Persona(seed=3333, platform="windows", platform_version="19.0.0", hardware_concurrency=8,
                      timezone="America/New_York", locale="en-US")

        a = await run(tmp / "mac1", mac1, url, before="/set")
        a2 = await run(tmp / "mac1", mac1, url)  # relaunch: stable per profile?
        b = await run(tmp / "mac2", mac2, url)
        w = await run(tmp / "win", win, url)
        report["mac1"], report["mac1_relaunch"], report["mac2"], report["win_on_mac"] = (
            a["data"], a2["data"], b["data"], w["data"])
        report["mac1_vs_relaunch"] = diff(a["data"], a2["data"])
        report["mac1_vs_mac2"] = diff(a["data"], b["data"])

        # (a) the directory copied to "another machine" (same Mac here: proves the key is not the keychain's)
        shutil.copytree(tmp / "mac1", tmp / "mac1-copied", symlinks=True)
        for lock in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
            (tmp / "mac1-copied" / lock).unlink(missing_ok=True)
        c = await run(tmp / "mac1-copied", mac1, url)
        # (b) a fresh directory + the exported cookies / web storage
        d = await run(tmp / "mac1-imported", mac1, url, storage=a2["state"])
        report["move_copied_dir"] = {k: c["data"][k] for k in ("serverSawSession", "localStorage", "canvas", "audio")}
        report["move_import_state"] = {k: d["data"][k] for k in ("serverSawSession", "localStorage", "canvas", "audio")}
        report["exported_cookie_names"] = [x["name"] for x in a2["state"]["cookies"]]
    finally:
        srv.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)
    (OUT / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    print(json.dumps({k: report[k] for k in ("mac1_vs_relaunch", "mac1_vs_mac2", "move_copied_dir",
                                             "move_import_state")}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
