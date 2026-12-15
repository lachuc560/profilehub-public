"""Call the runner's control API from inside its own container.

    docker exec -i <container> python -m profilehub.runtime.ctl   < request.json

request.json = {"token": "...", "method": "POST", "path": "/ph/observe", "body": {...}}
Prints {"status": n, "body": ...}. The token travels on stdin, never in argv or
the environment, so it does not show up in `ps` or `docker inspect`.
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

from .runner import TOKEN_HEADER


def main() -> int:
    req = json.loads(sys.stdin.read())
    port = int(req.get("port", 9300))
    data = json.dumps(req.get("body") or {}).encode() if req.get("method", "GET") != "GET" else None
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{req['path']}",
        data=data,
        method=req.get("method", "GET"),
        headers={"Content-Type": "application/json", TOKEN_HEADER: req["token"]},
    )
    try:
        with urllib.request.urlopen(request, timeout=float(req.get("timeout", 120))) as resp:
            status, body = resp.status, resp.read()
    except urllib.error.HTTPError as e:
        status, body = e.code, e.read()
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        print(json.dumps({"status": 0, "body": {"error": f"{type(e).__name__}: {e}"}}))
        return 1
    try:
        parsed = json.loads(body or b"null")
    except ValueError:
        parsed = body.decode("utf-8", "replace")[:2000]
    print(json.dumps({"status": status, "body": parsed}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
