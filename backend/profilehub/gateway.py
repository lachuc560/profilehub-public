"""Single-port local reverse-proxy gateway for exposing ProfileHub over Tailscale.

Routes:
  /api/*     -> Operator API (http://127.0.0.1:8080) including WebSocket upgrades
  /worker/*  -> Worker API   (http://127.0.0.1:18081)
  /*         -> Static Web UI (profilehub/web/dist) with SPA index.html fallback

Usage:
    python -m profilehub.gateway --port 18080
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import urllib.parse
from pathlib import Path
from typing import Any

from aiohttp import ClientSession, ClientTimeout, DummyCookieJar, WSMsgType, web

from .desktop_client import find_web_dist

log = logging.getLogger("profilehub.gateway")

_HOP_BY_HOP = frozenset({
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "content-encoding",
    "content-length",
    "host",
})


def build_gateway_app(*, api_url: str, worker_url: str, ui_dir: Path) -> web.Application:
    api_base = api_url.rstrip("/")
    worker_base = worker_url.rstrip("/")
    ui_root = ui_dir.resolve()

    async def on_startup(app: web.Application) -> None:
        app["http_client"] = ClientSession(
            auto_decompress=True,
            cookie_jar=DummyCookieJar(),
            timeout=ClientTimeout(total=None, sock_connect=10, sock_read=600),
        )

    async def on_cleanup(app: web.Application) -> None:
        await app["http_client"].close()

    app = web.Application(client_max_size=512 * 1024 * 1024)
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)

    async def _proxy_ws(request: web.Request, upstream_base: str) -> web.WebSocketResponse:
        ws_server = web.WebSocketResponse()
        await ws_server.prepare(request)
        parsed = urllib.parse.urlsplit(upstream_base)
        ws_scheme = "wss" if parsed.scheme == "https" else "ws"
        target_ws_url = f"{ws_scheme}://{parsed.netloc}{request.rel_url}"
        http: ClientSession = request.app["http_client"]
        headers: dict[str, str] = {}
        for h in ("Cookie", "Origin", "User-Agent"):
            if request.headers.get(h):
                headers[h] = request.headers[h]

        async with http.ws_connect(target_ws_url, headers=headers) as ws_client:
            async def c2s() -> None:
                async for msg in ws_server:
                    if msg.type == WSMsgType.TEXT:
                        await ws_client.send_str(msg.data)
                    elif msg.type == WSMsgType.BINARY:
                        await ws_client.send_bytes(msg.data)
                    elif msg.type == WSMsgType.CLOSE:
                        await ws_client.close()

            async def s2c() -> None:
                async for msg in ws_client:
                    if msg.type == WSMsgType.TEXT:
                        await ws_server.send_str(msg.data)
                    elif msg.type == WSMsgType.BINARY:
                        await ws_server.send_bytes(msg.data)
                    elif msg.type == WSMsgType.CLOSE:
                        await ws_server.close()

            await asyncio.gather(c2s(), s2c(), return_exceptions=True)
        return ws_server

    async def _proxy_http(request: web.Request, upstream_base: str) -> web.StreamResponse:
        if request.headers.get("Upgrade", "").lower() == "websocket":
            return await _proxy_ws(request, upstream_base)

        http: ClientSession = request.app["http_client"]
        target = f"{upstream_base}{request.rel_url}"
        fwd_headers = {
            k: v
            for k, v in request.headers.items()
            if k.lower() not in _HOP_BY_HOP
        }
        if "X-Forwarded-Host" not in fwd_headers and request.headers.get("Host"):
            fwd_headers["X-Forwarded-Host"] = request.headers["Host"]
        if "X-Forwarded-Proto" not in fwd_headers:
            fwd_headers["X-Forwarded-Proto"] = request.headers.get("X-Forwarded-Proto") or request.scheme
        body = await request.read() if request.can_read_body else None
        stream_download = request.path.startswith(("/api/v1/client/engines/", "/api/v1/client/installers/"))
        async with http.request(
            request.method,
            target,
            headers=fwd_headers,
            data=body,
            allow_redirects=False,
        ) as upstream:
            if stream_download and upstream.status == 200:
                # Engine archives are 100+ MB: pass them through chunk by chunk, never buffered.
                sresp = web.StreamResponse(status=upstream.status)
                for k, v in upstream.headers.items():
                    if k.lower() in _HOP_BY_HOP:
                        continue
                    sresp.headers.add(k, v)
                if upstream.content_length is not None:
                    sresp.content_length = upstream.content_length
                await sresp.prepare(request)
                async for chunk in upstream.content.iter_chunked(256 * 1024):
                    await sresp.write(chunk)
                await sresp.write_eof()
                return sresp
            resp_body = await upstream.read()
            resp = web.Response(status=upstream.status, body=resp_body)
            for k, v in upstream.headers.items():
                if k.lower() in _HOP_BY_HOP:
                    continue
                resp.headers.add(k, v)
            return resp

    async def proxy_api(request: web.Request) -> web.StreamResponse:
        return await _proxy_http(request, api_base)

    async def proxy_worker(request: web.Request) -> web.StreamResponse:
        return await _proxy_http(request, worker_base)

    async def serve_spa(request: web.Request) -> web.StreamResponse:
        rel = request.path.lstrip("/")
        candidate = (ui_root / rel).resolve()
        if rel and candidate.is_relative_to(ui_root) and candidate.is_file():
            return web.FileResponse(candidate)
        return web.FileResponse(
            ui_root / "index.html",
            headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
        )

    app.router.add_route("*", "/api/{tail:.*}", proxy_api)
    app.router.add_route("*", "/worker/{tail:.*}", proxy_worker)
    app.router.add_route("*", "/{tail:.*}", serve_spa)
    return app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ProfileHub Tailscale Gateway")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18080)
    parser.add_argument("--api-url", default=os.environ.get("PROFILEHUB_API_URL", "http://127.0.0.1:8080"))
    parser.add_argument("--worker-url", default=os.environ.get("PROFILEHUB_WORKER_URL", "http://127.0.0.1:18081"))
    parser.add_argument("--ui-dir", type=Path, default=None)
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    ui_dir = args.ui_dir or find_web_dist()
    if ui_dir is None or not (ui_dir / "index.html").is_file():
        raise SystemExit("Web UI dist not found. Run `npm run build` in profilehub/web first.")

    app = build_gateway_app(api_url=args.api_url, worker_url=args.worker_url, ui_dir=ui_dir)
    web.run_app(app, host=args.host, port=args.port, access_log=None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
