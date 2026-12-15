"""TEST-SITE and test proxies for the engine vertical slice (DEV only).

    python services.py site     # http://phslice-site:8000   (network phslice-ext only)
    python services.py proxy    # HTTP :3128 and SOCKS5 :1080 with credentials (phslice-int + phslice-ext)

Proxy credentials come from PH_PROXY_USER / PH_PROXY_PASS (generated per run by
the harness, never printed). The proxies are FoxProfile's test proxies
(chrome_engine/tests/servers.py, MIT), bound to 0.0.0.0 inside the container.
Every request the site sees is logged with the peer address, so the report can
show that traffic came through the proxy and never directly from a runtime.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time

from aiohttp import web
from profilehub.vendor.foxprofile.chrome_engine.tests import servers

WRITE_HTML = """<!doctype html><html><head><meta charset="utf-8"><title>writing</title></head><body>
<pre id="result">pending</pre><script>
(async () => {
  const v = new URLSearchParams(location.search).get('v');
  localStorage.setItem('ph_ls', v);
  await new Promise((res, rej) => {
    const r = indexedDB.open('phdb', 1);
    r.onupgradeneeded = () => r.result.createObjectStore('kv');
    r.onerror = () => rej(r.error);
    r.onsuccess = () => {
      const tx = r.result.transaction('kv', 'readwrite');
      tx.objectStore('kv').put(v, 'v');
      tx.oncomplete = () => { r.result.close(); res(); };
      tx.onerror = () => rej(tx.error);
    };
  });
  document.getElementById('result').textContent = JSON.stringify({written: v});
  document.title = 'written';
})().catch(e => { document.title = 'write-error'; document.getElementById('result').textContent = String(e); });
</script></body></html>"""

READ_HTML = """<!doctype html><html><head><meta charset="utf-8"><title>reading</title></head><body>
<pre id="result">pending</pre><script>
(async () => {
  const cookies = Object.fromEntries(document.cookie.split('; ').filter(Boolean).map(c => c.split('=')));
  const idb = await new Promise((res) => {
    const r = indexedDB.open('phdb', 1);
    r.onupgradeneeded = () => r.result.createObjectStore('kv');
    r.onerror = () => res('error:' + r.error);
    r.onsuccess = () => {
      const tx = r.result.transaction('kv', 'readonly');
      const g = tx.objectStore('kv').get('v');
      g.onsuccess = () => { res(g.result ?? null); r.result.close(); };
      g.onerror = () => res('error');
    };
  });
  const out = {cookies, localStorage: localStorage.getItem('ph_ls'), indexedDB: idb};
  document.getElementById('result').textContent = JSON.stringify(out);
  document.title = 'read-done';
})();
</script></body></html>"""

# S1.7: set/delete named values in all three stores at once (cookie, localStorage,
# IndexedDB), and dump everything back, so updates AND deletions can be checked.
KV_HTML = """<!doctype html><html><head><meta charset="utf-8"><title>kv</title></head><body>
<pre id="result">pending</pre><script>
(async () => {
  const q = new URLSearchParams(location.search);
  const ops = (q.get('ops') || '').split(',').filter(Boolean);
  const withCookies = q.get('c') !== '0';
  const db = await new Promise((res, rej) => {
    const r = indexedDB.open('phkv', 1);
    r.onupgradeneeded = () => r.result.createObjectStore('kv');
    r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error);
  });
  const tx = db.transaction('kv', 'readwrite');
  const st = tx.objectStore('kv');
  for (const op of ops) {
    const [kind, rest] = op.split(':');
    const [k, v] = rest.split('=');
    if (kind === 'set') {
      if (withCookies) document.cookie = `ph_${k}=${v}; Max-Age=31536000; Path=/; SameSite=Lax`;
      localStorage.setItem(`ph_${k}`, v); st.put(v, k);
    } else {
      if (withCookies) document.cookie = `ph_${k}=; Max-Age=0; Path=/; SameSite=Lax`;
      localStorage.removeItem(`ph_${k}`); st.delete(k);
    }
  }
  await new Promise((res, rej) => { tx.oncomplete = res; tx.onerror = () => rej(tx.error); });
  db.close();
  document.getElementById('result').textContent = JSON.stringify({applied: ops.length});
  document.title = 'kv-done';
})().catch(e => { document.title = 'kv-error'; document.getElementById('result').textContent = String(e); });
</script></body></html>"""

DUMP_HTML = """<!doctype html><html><head><meta charset="utf-8"><title>dumping</title></head><body>
<pre id="result">pending</pre><script>
(async () => {
  // Read-only: never creates a database that is not there.
  const cookies = Object.fromEntries(document.cookie.split('; ').filter(c => c.startsWith('ph_') && !c.startsWith('ph_persist') && !c.startsWith('ph_sess')).map(c => c.split('=')));
  const ls = {};
  for (let i = 0; i < localStorage.length; i++) { const k = localStorage.key(i); if (k.startsWith('ph_')) ls[k] = localStorage.getItem(k); }
  const dbs = (await indexedDB.databases()).map(d => d.name).sort();
  const idb = !dbs.includes('phkv') ? {} : await new Promise((res) => {
    const r = indexedDB.open('phkv');
    r.onerror = () => res({error: String(r.error)});
    r.onsuccess = () => {
      const out = {}; const tx = r.result.transaction('kv', 'readonly');
      const c = tx.objectStore('kv').openCursor();
      c.onsuccess = () => { const cur = c.result; if (cur) { out[cur.key] = cur.value; cur.continue(); } else { r.result.close(); res(out); } };
      c.onerror = () => res({error: 'cursor'});
    };
  });
  const sw = navigator.serviceWorker ? (await navigator.serviceWorker.getRegistrations()).length : -1;
  document.getElementById('result').textContent = JSON.stringify({cookies, localStorage: ls, indexedDB: idb, databases: dbs, service_workers: sw});
  document.title = 'dump-done';
})();
</script></body></html>"""

# Whole-database / whole-origin deletion, a held connection, a service worker (REVIEW_V5 V5-04).
MKDB_HTML = """<!doctype html><title>mkdb</title><script>
(async () => {
  const name = new URLSearchParams(location.search).get('name');
  const d = await new Promise((res, rej) => { const r = indexedDB.open(name, 1);
    r.onupgradeneeded = () => r.result.createObjectStore('kv'); r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error); });
  await new Promise((res, rej) => { const tx = d.transaction('kv', 'readwrite'); tx.objectStore('kv').put(name, 'k');
    tx.oncomplete = res; tx.onerror = () => rej(tx.error); });
  d.close(); document.title = 'mkdb-done';
})().catch(e => { document.title = 'mkdb-error'; });
</script>"""

DROPDB_HTML = """<!doctype html><title>dropdb</title><script>
const r = indexedDB.deleteDatabase(new URLSearchParams(location.search).get('name'));
r.onsuccess = () => { document.title = 'dropdb-done'; }; r.onerror = () => { document.title = 'dropdb-error'; };
r.onblocked = () => { document.title = 'dropdb-blocked'; };
</script>"""

WIPE_HTML = """<!doctype html><title>wipe</title><script>
(async () => {
  localStorage.clear();
  for (const d of await indexedDB.databases()) await new Promise((res, rej) => {
    const r = indexedDB.deleteDatabase(d.name); r.onsuccess = res; r.onerror = () => rej(r.error); });
  document.title = 'wipe-done';
})().catch(() => { document.title = 'wipe-error'; });
</script>"""

HOLD_HTML = """<!doctype html><title>holding</title><script>
const r = indexedDB.open('phhold', 1);
r.onupgradeneeded = () => r.result.createObjectStore('kv');
r.onsuccess = () => { window._held = r.result; /* never closes, ignores versionchange */ document.title = 'holding'; };
</script>"""

SWREG_HTML = """<!doctype html><title>swreg</title><script>
navigator.serviceWorker.register('/sw.js', {scope: '/'}).then(() => navigator.serviceWorker.ready)
  .then(() => { document.title = 'sw-ready'; }).catch(e => { document.title = 'sw-error'; });
</script>"""

SW_JS = """self.addEventListener('install', e => self.skipWaiting());
self.addEventListener('activate', e => { e.waitUntil(self.clients.claim()); fetch('/sw_ping?ev=activate').catch(() => {}); });
self.addEventListener('fetch', e => {
  if (new URL(e.request.url).pathname.startsWith('/sw_ping')) return;
  e.respondWith(fetch(e.request));
});
"""

LOG: list[dict] = []
PINGS: list[dict] = []


async def run_site(host: str = "0.0.0.0", ports: tuple[int, ...] = (8000, 8001)) -> None:
    app = web.Application()

    def record(request: web.Request) -> None:
        LOG.append({
            "at": time.time(),
            "peer": request.remote,
            "path": request.path,
            "ua": request.headers.get("user-agent"),
            "accept_language": request.headers.get("accept-language"),
            "cookie_names": sorted(c.split("=", 1)[0] for c in request.headers.get("cookie", "").split("; ") if c),
        })

    async def write(request: web.Request) -> web.Response:
        record(request)
        v = request.query.get("v", "")
        resp = web.Response(text=WRITE_HTML, content_type="text/html")
        resp.set_cookie("ph_persist", v, max_age=30 * 24 * 3600, path="/", samesite="Lax")
        resp.set_cookie("ph_sess", v, path="/", samesite="Lax")  # session cookie: no expiry
        return resp

    async def read(request: web.Request) -> web.Response:
        record(request)
        return web.Response(text=READ_HTML, content_type="text/html")

    async def kv(request: web.Request) -> web.Response:
        record(request)
        return web.Response(text=KV_HTML, content_type="text/html")

    async def dump(request: web.Request) -> web.Response:
        record(request)
        return web.Response(text=DUMP_HTML, content_type="text/html")

    def page(html: str):
        async def handler(request: web.Request) -> web.Response:
            record(request)
            return web.Response(text=html, content_type="text/html")
        return handler

    async def sw_js(request: web.Request) -> web.Response:
        record(request)
        return web.Response(text=SW_JS, content_type="application/javascript")

    async def sw_ping(request: web.Request) -> web.Response:
        record(request)
        return web.Response(text="ok")

    async def log(_request: web.Request) -> web.Response:
        return web.json_response(LOG)

    async def reset(_request: web.Request) -> web.Response:
        LOG.clear()
        return web.json_response({"ok": True})

    BEAT_HTML = """<!doctype html><html><head><meta charset="utf-8"><title>beat</title></head><body><script>
const rt = new URLSearchParams(location.search).get('rt'); let n = 0;
setInterval(() => { fetch('/ping?rt=' + encodeURIComponent(rt) + '&n=' + (n++), {cache: 'no-store'}).catch(() => {}); }, 250);
</script></body></html>"""

    async def beat(request: web.Request) -> web.Response:
        record(request)
        return web.Response(text=BEAT_HTML, content_type="text/html")

    async def ping(request: web.Request) -> web.Response:
        PINGS.append({"at": time.time(), "rt": request.query.get("rt"), "n": int(request.query.get("n", -1)),
                      "peer": request.remote})
        return web.Response(text="ok")

    async def pings(_request: web.Request) -> web.Response:
        return web.json_response(PINGS)

    async def now(_request: web.Request) -> web.Response:
        return web.json_response({"now": time.time()})

    async def egress(request: web.Request) -> web.Response:
        """The managed preflight probe (runtime/preflight.py): the address this request
        came from, answered directly (no redirect) and readable cross-origin."""
        record(request)
        return web.json_response({"ip": request.remote},
                                 headers={"Cache-Control": "no-store", "Access-Control-Allow-Origin": "*"})

    # REVIEW_V7 V7-01 fixtures: probes that redirect. Every hop is logged, so a
    # report shows which hops the browser actually requested.
    REDIRECTS = {
        "/_egress_redirect_same": "/_egress",
        "/_egress_redirect_other": f"http://{os.environ.get('PH_SITE_NAME', 'phslice-site')}:8001/_egress",
        "/_egress_redirect_chain": f"http://{os.environ.get('PH_SITE_NAME', 'phslice-site')}:8001/_egress_hop",
        "/_egress_hop": f"http://{os.environ.get('PH_SITE_NAME', 'phslice-site')}:8000/_egress",
    }

    async def egress_redirect(request: web.Request) -> web.Response:
        record(request)
        return web.Response(status=302, headers={"Location": REDIRECTS[request.path], "Cache-Control": "no-store",
                                                 "Access-Control-Allow-Origin": "*"})

    app.router.add_get("/_now", now)
    app.router.add_get("/_egress", egress)
    for path in REDIRECTS:
        app.router.add_get(path, egress_redirect)
    app.router.add_get("/beat", beat)
    app.router.add_get("/ping", ping)
    app.router.add_get("/_pings", pings)
    app.router.add_get("/write", write)
    app.router.add_get("/read", read)
    app.router.add_get("/kv", kv)
    app.router.add_get("/dump", dump)
    app.router.add_get("/mkdb", page(MKDB_HTML))
    app.router.add_get("/dropdb", page(DROPDB_HTML))
    app.router.add_get("/wipe", page(WIPE_HTML))
    app.router.add_get("/holddb", page(HOLD_HTML))
    app.router.add_get("/swreg", page(SWREG_HTML))
    app.router.add_get("/sw.js", sw_js)
    app.router.add_get("/sw_ping", sw_ping)
    app.router.add_get("/_log", log)
    app.router.add_post("/_reset", reset)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    for port in ports:  # 8000 and 8001: two origins on one host
        await web.TCPSite(runner, host, port).start()
    print("site ready", flush=True)
    await asyncio.Event().wait()


class _Bind0:
    async def start(self):
        self._server = await asyncio.start_server(self._accept, "0.0.0.0", self.listen_port)
        self.port = self.listen_port
        return self


class HttpProxy(_Bind0, servers.HttpProxy):
    """FoxProfile's test proxy answers 407 without Proxy-Authenticate, which
    Chromium never notices (its bridge sends credentials up front) but Firefox
    needs in order to retry with Basic auth, as with any real proxy."""

    listen_port = 3128

    async def handle(self, reader, writer) -> None:
        # Same as servers.HttpProxy.handle, plus the Proxy-Authenticate header.
        from urllib.parse import urlsplit

        head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1")
        method, target, _ = head.split("\r\n", 1)[0].split(" ", 2)
        if not self._authorized(head):
            self.rejected += 1
            writer.write(b'HTTP/1.1 407 Proxy Authentication Required\r\n'
                         b'Proxy-Authenticate: Basic realm="phslice"\r\n'
                         b'Content-Length: 0\r\nConnection: close\r\n\r\n')
            await writer.drain()
            return
        self.requests.append((method, target))
        if method == "CONNECT":
            host, _, port = target.rpartition(":")
            upstream = await asyncio.open_connection(host.strip("[]"), int(port))
            writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await writer.drain()
            await servers._splice((reader, writer), upstream)
            return
        url = urlsplit(target)
        upstream = await asyncio.open_connection(url.hostname, url.port or 80)
        lines = head.split("\r\n")
        path = url.path + (("?" + url.query) if url.query else "")
        out = [f"{method} {path} {lines[0].rsplit(' ', 1)[1]}"]
        out += [ln for ln in lines[1:] if ln and not ln.lower().startswith("proxy-")]
        upstream[1].write(("\r\n".join(out) + "\r\n\r\n").encode("latin-1"))
        await upstream[1].drain()
        await servers._splice((reader, writer), upstream)


class Socks5Proxy(_Bind0, servers.Socks5Proxy):
    listen_port = 1080


async def run_proxy() -> None:
    user, password = os.environ["PH_PROXY_USER"], os.environ["PH_PROXY_PASS"]
    http = await HttpProxy(user, password).start()
    socks = await Socks5Proxy(user, password).start()

    async def log(_request: web.Request) -> web.Response:
        return web.json_response({
            "http_requests": http.requests,
            "http_rejected": http.rejected,
            "socks_targets": socks.targets,
            "socks_auth_failures": socks.auth_failures,
        })

    app = web.Application()
    app.router.add_get("/_log", log)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", 8099).start()
    print("proxy ready", flush=True)
    await asyncio.Event().wait()


if __name__ == "__main__":
    if sys.argv[1] == "site":
        asyncio.run(run_site())
    elif sys.argv[1] == "site-loopback":
        # Inside a runtime container (docker exec): http://127.0.0.1:18765 is a
        # secure context, so service workers can register there (S1.3E, V5-04).
        asyncio.run(run_site("127.0.0.1", (18765,)))
    else:
        asyncio.run(run_proxy())
