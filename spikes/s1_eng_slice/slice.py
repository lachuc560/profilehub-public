"""S1-ENG: vertical slice per engine on DEV Docker (TEST-SITE, MOCK store).

For each engine:  identity (generated in-image, no network) -> open behind an
authenticated proxy -> observe identity on a loopback probe -> write cookie /
localStorage / IndexedDB on the test site -> clean close -> pack + encrypt the
profile directory -> restore into a new volume -> reopen behind the SOCKS5
proxy -> observe again -> read the data back -> clean close.
Negative cases: wrong proxy password, dead proxy, damaged identity, identity
drift (camoufox), hard kill (no clean close -> no full snapshot), cross-engine
restore.

Scope (also printed in the report): coordinator, lease and object store are
MOCKED (local files, AES-256-GCM envelope with a per-run key). Results are
DEV evidence on this Mac's Docker; they do not qualify production x86_64.

    backend/.venv/bin/python spikes/s1_eng_slice/slice.py [--engines camoufox,fingerprint_chromium]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import queue
import secrets
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from profilehub.engines import get_provider
from profilehub.engines.contract import Identity
from profilehub.security import envelope

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"
NET_INT, NET_EXT = "phslice-int", "phslice-ext"
SITE, PROXY = "phslice-site", "phslice-proxy"
IMAGES = {
    "camoufox": ("ph-runtime-camoufox:dev-arm64", "linux/arm64"),
    "fingerprint_chromium": ("ph-runtime-fpchromium:dev-amd64", "linux/amd64"),
}
SVC_IMAGE = IMAGES["camoufox"]
# Docker's default seccomp profile plus unprivileged user namespaces for the
# browser sandbox (runtime/seccomp/make_profile.py).
SECCOMP = str(HERE.parents[1] / "runtime" / "seccomp" / "browser-userns.json")
GEO = {"lat": 40.7128, "lon": -74.006}
PROXY_USER = "phslice"
PROXY_PASS = secrets.token_urlsafe(18)  # per run, never written out
WS_ID = str(uuid.uuid4())
MASTER_KEY = secrets.token_bytes(32)  # per run: the MOCK store's wrapping key


def sh(args: list[str], *, input: bytes | str | None = None, check: bool = True, timeout: float = 900,
       binary: bool = False) -> subprocess.CompletedProcess:
    proc = subprocess.run(args, input=input, capture_output=True, timeout=timeout, text=not binary)
    if check and proc.returncode != 0:
        err = proc.stderr if not binary else proc.stderr.decode("utf-8", "replace")
        raise RuntimeError(f"{' '.join(args[:4])}... exit {proc.returncode}: {err[-800:]}")
    return proc


def redact(text: str) -> str:
    return text.replace(PROXY_PASS, "[redacted]")


def log_path(name: str) -> Path:
    p = OUT / "logs" / f"{name}.log"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


# --- test network -------------------------------------------------------------


# Host ports (127.0.0.1). A second test network beside a running DEV stack changes
# SITE/PROXY/NET_* and these before setup_network().
SITE_HOST_PORT = 18100  # the test site (its request log)
PROXY_LOG_PORT = 18199  # the test proxy's request log
PROXY_HOST_PORT = 18128  # the HTTP proxy on the Mac itself, for a desktop (native) runner (ADR-006)
PROXY_HOST_PORTS = tuple(range(PROXY_HOST_PORT, PROXY_HOST_PORT + 8))  # one proxy row per port (unique endpoint)


def setup_network(publish_proxy: bool = False) -> dict[str, Any]:
    for c in (SITE, PROXY):
        sh(["docker", "rm", "-f", c], check=False)
    for n in (NET_INT, NET_EXT):
        sh(["docker", "network", "rm", n], check=False)
    # The runtime network is --internal: no route out except through the proxy container.
    sh(["docker", "network", "create", "--internal", NET_INT])
    sh(["docker", "network", "create", NET_EXT])
    image, plat = SVC_IMAGE
    common = ["docker", "run", "-d", "--platform", plat, "-e", "PH_NO_DISPLAY=1", "-v", f"{HERE}:/spike:ro",
              "--read-only", "--tmpfs", "/run/ph:uid=10001,gid=10001,mode=0700", "--tmpfs", "/tmp"]
    sh(common + ["--name", SITE, "--network", NET_EXT, "-p", f"127.0.0.1:{SITE_HOST_PORT}:8000", image,
                 "python", "/spike/services.py", "site"])
    extra = [a for port in PROXY_HOST_PORTS for a in ("-p", f"127.0.0.1:{port}:3128")] if publish_proxy else []
    sh(common + ["--name", PROXY, "--network", NET_EXT, "-p", f"127.0.0.1:{PROXY_LOG_PORT}:8099", *extra,
                 "-e", f"PH_PROXY_USER={PROXY_USER}", "-e", f"PH_PROXY_PASS={PROXY_PASS}", image,
                 "python", "/spike/services.py", "proxy"])
    sh(["docker", "network", "connect", NET_INT, PROXY])
    for _ in range(60):
        logs = sh(["docker", "logs", SITE], check=False).stdout + sh(["docker", "logs", PROXY], check=False).stdout
        if "site ready" in logs and "proxy ready" in logs:
            break
        time.sleep(0.5)
    ips = {}
    for c in (SITE, PROXY):
        info = json.loads(sh(["docker", "inspect", c]).stdout)[0]["NetworkSettings"]["Networks"]
        ips[c] = {net: v["IPAddress"] for net, v in info.items()}
    return ips


def site_log() -> list[dict]:
    import urllib.request

    with urllib.request.urlopen(f"http://127.0.0.1:{SITE_HOST_PORT}/_log", timeout=10) as r:
        return json.loads(r.read())


def proxy_log() -> dict:
    import urllib.request

    with urllib.request.urlopen(f"http://127.0.0.1:{PROXY_LOG_PORT}/_log", timeout=10) as r:
        return json.loads(r.read())


def proxy_spec(kind: str, password: str | None = None) -> dict[str, Any]:
    if kind == "http":
        return {"scheme": "http", "host": PROXY, "port": 3128, "username": PROXY_USER,
                "password": password or PROXY_PASS}
    return {"scheme": "socks5", "host": PROXY, "port": 1080, "username": PROXY_USER,
            "password": password or PROXY_PASS}


# --- runtime container -------------------------------------------------------------


class Runtime:
    def __init__(self, engine: str, name: str, volume: str, identity: dict, proxy: dict | None):
        self.engine, self.name, self.volume = engine, name, volume
        self.image, self.platform = IMAGES[engine]
        self.identity, self.proxy = identity, proxy
        self.token = secrets.token_urlsafe(24)
        self.lines: list[str] = []
        self.events: queue.Queue = queue.Queue()
        self.proc: subprocess.Popen | None = None
        self.started_at = 0.0

    def screen(self) -> str:
        ident = Identity.from_canonical(self.identity)
        if ident.engine == "fingerprint_chromium":
            s = ident.payload["screen"]
            return f"{s['width']}x{s['height']}"
        c = ident.payload["camou_config"]
        return f"{max(int(c.get('screen.width', 1920)), 1280)}x{max(int(c.get('screen.height', 1080)), 720)}"

    def start(self, timeout: float = 300) -> dict[str, Any]:
        sh(["docker", "rm", "-f", self.name], check=False)
        spec = {
            "identity": self.identity,
            "proxy": self.proxy,
            "control_token": self.token,
            "page_control": True,
            "restore_tabs": True,
            "control_port": 9300,
            "runtime_id": self.name,
            "mode": "unmanaged_spike",  # S1-ENG runs without a coordinator: no grant, no deadman
        }
        self.started_at = time.time()
        self.proc = subprocess.Popen(
            ["docker", "run", "-i", "--name", self.name, "--platform", self.platform, "--network", NET_INT,
             "--read-only", "--tmpfs", "/run/ph:uid=10001,gid=10001,mode=0700", "--tmpfs", "/tmp:mode=1777",
             "-v", f"{self.volume}:/run/ph/profile", "-e", f"PH_SCREEN={self.screen()}", "-e", "PH_DEPLOYMENT=dev",
             "--shm-size", "1g",
             "--security-opt", "no-new-privileges", "--security-opt", f"seccomp={SECCOMP}",
             "--memory", "3g", self.image],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
        )
        self.proc.stdin.write(json.dumps(spec) + "\n")
        self.proc.stdin.flush()
        self.proc.stdin.close()
        threading.Thread(target=self._pump, daemon=True).start()
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                tag, payload = self.events.get(timeout=1)
            except queue.Empty:
                if self.proc.poll() is not None:
                    return {"ok": False, "event": "EXITED", "exit_code": self.proc.returncode}
                continue
            if tag == "READY":
                return {"ok": True, "event": tag, "payload": payload, "seconds": round(time.time() - self.started_at, 1)}
            if tag in ("LAUNCH_FAILED",):
                self.proc.wait(timeout=60)
                return {"ok": False, "event": tag, "payload": payload, "exit_code": self.proc.returncode}
        return {"ok": False, "event": "TIMEOUT"}

    def _pump(self) -> None:
        assert self.proc and self.proc.stdout
        for line in self.proc.stdout:
            line = line.rstrip("\n")
            self.lines.append(redact(line))
            if line.startswith("PH:"):
                tag, _, rest = line[3:].partition(" ")
                try:
                    payload = json.loads(rest) if rest else None
                except ValueError:
                    payload = rest
                self.events.put((tag, payload))

    def ctl(self, method: str, path: str, body: dict | None = None, timeout: float = 180) -> dict:
        req = {"token": self.token, "method": method, "path": path, "body": body or {}, "timeout": timeout}
        out = sh(["docker", "exec", "-i", self.name, "python", "-m", "profilehub.runtime.ctl"],
                 input=json.dumps(req), check=False, timeout=timeout + 30)
        try:
            return json.loads(out.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            return {"status": 0, "body": {"error": (out.stdout + out.stderr)[-500:]}}

    def page(self, action: str, **params: Any) -> dict:
        return self.ctl("POST", "/ph/page", {"action": action, "params": params})

    def wait_title(self, wanted: tuple[str, ...], seconds: int = 60) -> str:
        script = (
            f"async () => {{ for (let i = 0; i < {seconds * 4}; i++) {{ const t = document.title;"
            f" if ({json.dumps(list(wanted))}.includes(t)) return t;"
            " await new Promise(r => setTimeout(r, 250)); } return document.title; }"
        )
        r = self.page("evaluate", script=script)
        return (r.get("body") or {}).get("result", {}).get("result") if r.get("status") == 200 else f"error:{r}"

    def memory(self) -> str | None:
        out = sh(["docker", "stats", "--no-stream", "--format", "{{.MemUsage}}", self.name], check=False)
        return out.stdout.strip() or None

    def wait_exit(self, timeout: float = 120) -> int | None:
        if self.proc is None:
            return None
        try:
            self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return None
        return self.proc.returncode

    def finish(self, label: str) -> None:
        log_path(label).write_text("\n".join(self.lines) + "\n", encoding="utf-8")
        sh(["docker", "rm", "-f", self.name], check=False)


# --- snapshots (MOCK store: local files) ---------------------------------------


def pack(engine: str, volume: str) -> tuple[bytes | None, str]:
    image, plat = IMAGES[engine]
    proc = sh(["docker", "run", "--rm", "--platform", plat, "--network", "none", "-e", "PH_NO_DISPLAY=1",
               "--read-only", "--tmpfs", "/run/ph:uid=10001,gid=10001,mode=0700", "--tmpfs", "/tmp",
               "-v", f"{volume}:/run/ph/profile", image, "python", "-m", "profilehub.runtime.snapshot",
               "pack", engine, "/run/ph/profile"], check=False, binary=True)
    err = proc.stderr.decode("utf-8", "replace").strip()
    return (proc.stdout if proc.returncode == 0 else None), err


def unpack(engine: str, volume: str, data: bytes, image_engine: str | None = None) -> tuple[bool, str]:
    image, plat = IMAGES[image_engine or engine]
    proc = sh(["docker", "run", "-i", "--rm", "--platform", plat, "--network", "none", "-e", "PH_NO_DISPLAY=1",
               "--read-only", "--tmpfs", "/run/ph:uid=10001,gid=10001,mode=0700", "--tmpfs", "/tmp",
               "-v", f"{volume}:/run/ph/profile", image, "python", "-m", "profilehub.runtime.snapshot",
               "unpack", image_engine or engine, "/run/ph/profile"], input=data, check=False, binary=True)
    return proc.returncode == 0, proc.stderr.decode("utf-8", "replace").strip()


def seal(profile_id: str, identity_version: int, tar: bytes) -> dict[str, Any]:
    snapshot_id = str(uuid.uuid4())
    aad = f"{WS_ID}|{profile_id}|{snapshot_id}|{identity_version}".encode()
    env = envelope.seal(MASTER_KEY, 1, tar, aad)
    store = OUT / "store" / profile_id
    store.mkdir(parents=True, exist_ok=True)
    (store / f"{snapshot_id}.enc").write_bytes(env.ciphertext)
    meta = {
        "snapshot_id": snapshot_id, "profile_id": profile_id, "identity_version": identity_version,
        "envelope_version": env.version, "key_version": env.key_version,
        "wrapped_dek": env.wrapped_dek.hex(), "dek_nonce": env.dek_nonce.hex(), "nonce": env.nonce.hex(),
        "plaintext_bytes": len(tar), "ciphertext_sha256": hashlib.sha256(env.ciphertext).hexdigest(),
    }
    (store / f"{snapshot_id}.json").write_text(json.dumps(meta, indent=2))
    return meta


def open_sealed(meta: dict[str, Any]) -> bytes:
    store = OUT / "store" / meta["profile_id"]
    ct = (store / f"{meta['snapshot_id']}.enc").read_bytes()
    assert hashlib.sha256(ct).hexdigest() == meta["ciphertext_sha256"], "ciphertext checksum mismatch"
    env = envelope.Envelope(meta["envelope_version"], meta["key_version"], bytes.fromhex(meta["wrapped_dek"]),
                            bytes.fromhex(meta["dek_nonce"]), bytes.fromhex(meta["nonce"]), ct)
    aad = f"{WS_ID}|{meta['profile_id']}|{meta['snapshot_id']}|{meta['identity_version']}".encode()
    return envelope.open_(MASTER_KEY, env, aad)


def volume(name: str) -> str:
    sh(["docker", "volume", "rm", "-f", name], check=False)
    sh(["docker", "volume", "create", name])
    return name


# --- one engine ----------------------------------------------------------------


def gen_identity(engine: str, target_os: str) -> dict[str, Any]:
    image, plat = IMAGES[engine]
    out = sh(["docker", "run", "--rm", "--platform", plat, "--network", "none", "-e", "PH_NO_DISPLAY=1",
              "--read-only", "--tmpfs", "/run/ph:uid=10001,gid=10001,mode=0700", "--tmpfs", "/tmp", image,
              "python", "-m", "profilehub.runtime.gen_identity", engine, target_os, "en-US", "America/New_York",
              f"--lat={GEO['lat']}", f"--lon={GEO['lon']}"])
    data = json.loads(out.stdout)
    data.pop("checksum")
    return data


COMMITTED = ("ua", "platform", "oscpu", "hardwareConcurrency", "language", "languages", "timezone", "tzOffsetJan",
             "tzOffsetJul", "screen", "devicePixelRatio", "webdriver", "maxTouchPoints", "fonts", "webgl1",
             "webgl2", "audioSum", "audioSampleRate", "httpHeaders", "geolocation", "rtcPeerConnection")


def compare_expected(expected: dict, observed: dict) -> list[dict]:
    o = observed
    actual = {
        "ua": o.get("ua"), "platform": o.get("platform"), "oscpu": o.get("oscpu"),
        "hardwareConcurrency": o.get("hardwareConcurrency"), "timezone": o.get("timezone"),
        "language": o.get("language"),
        "screen.width": int(str(o.get("screen", "0x0")).split("x")[0] or 0),
        "screen.height": int(str(o.get("screen", "0x0")).split("x")[1] or 0),
        "webgl.vendor": (o.get("webgl1") or {}).get("vendor"), "webgl.renderer": (o.get("webgl1") or {}).get("renderer"),
    }
    geo = o.get("geolocation") or {}
    rows = []
    for key, want in expected.items():
        if key == "geolocation":
            got = {"latitude": geo.get("latitude"), "longitude": geo.get("longitude")}
            ok = geo.get("outcome") == "position" and abs(geo["latitude"] - want["latitude"]) <= 1e-4 \
                and abs(geo["longitude"] - want["longitude"]) <= 1e-4
            rows.append({"field": key, "expected": want, "actual": got | {"outcome": geo.get("outcome")}, "match": ok})
            continue
        got = actual.get(key)
        rows.append({"field": key, "expected": want, "actual": got, "match": got == want})
    ua_http = (o.get("httpHeaders") or {}).get("ua")
    rows.append({"field": "ua(http)=ua(navigator)", "expected": o.get("ua"), "actual": ua_http, "match": ua_http == o.get("ua")})
    return rows


def run_engine(engine: str, target_os: str, ips: dict) -> dict[str, Any]:
    tag = f"{engine}-{target_os}"
    res: dict[str, Any] = {"engine": engine, "target_os": target_os, "image": IMAGES[engine][0],
                           "platform": IMAGES[engine][1], "steps": {}, "negative": {}}
    image_id = sh(["docker", "image", "inspect", IMAGES[engine][0], "--format", "{{.Id}}"]).stdout.strip()
    res["image_id"] = image_id
    identity = gen_identity(engine, target_os)
    ident = Identity.from_canonical(identity)
    (OUT / "identities").mkdir(parents=True, exist_ok=True)
    (OUT / "identities" / f"{tag}.json").write_text(json.dumps(identity, indent=2, sort_keys=True))
    res["identity_checksum"] = ident.checksum
    profile_id = str(uuid.uuid4())
    token = secrets.token_hex(8)  # TEST-SITE value written into the profile

    # 1) open behind the HTTP proxy, observe, write, overlay, clean close
    vol1 = volume(f"phslice-{engine}-v1")
    rt = Runtime(engine, f"phslice-{engine}-rt1", vol1, identity, proxy_spec("http"))
    ready = rt.start()
    res["steps"]["open1"] = ready
    if not ready["ok"]:
        rt.finish(f"{tag}-run1")
        res["error"] = "first launch failed"
        return res
    obs1 = rt.ctl("POST", "/ph/observe")
    res["steps"]["observe1"] = {"status": obs1["status"]}
    observed1 = (obs1.get("body") or {}).get("observed", {})
    res["observed1"] = observed1
    res["expected_vs_actual"] = compare_expected((obs1.get("body") or {}).get("expected", {}), observed1)
    before = len(site_log())
    nav = rt.page("navigate", url=f"http://{SITE}:8000/write?v={token}")
    title = rt.wait_title(("written", "write-error"))
    res["steps"]["write"] = {"navigate_status": nav["status"], "title": title}
    hits = site_log()[before:]
    res["steps"]["write"]["site_hits"] = [{"peer": h["peer"], "path": h["path"]} for h in hits]
    res["steps"]["write"]["via_proxy_only"] = bool(hits) and all(
        h["peer"] in ips[PROXY].values() for h in hits)
    overlay = rt.ctl("POST", "/ph/overlay")
    state = (overlay.get("body") or {}).get("state") or {}
    res["steps"]["overlay"] = {
        "status": overlay["status"],
        "cookie_names": sorted(c["name"] for c in state.get("cookies", [])),
        "origins": [o.get("origin") for o in state.get("origins", [])],
        "has_indexeddb": any(o.get("indexedDB") for o in state.get("origins", [])),
    }
    res["memory_run1"] = rt.memory()
    close = rt.ctl("POST", "/ph/close")
    res["steps"]["close1"] = {"status": close["status"], "result": close.get("body"), "exit_code": rt.wait_exit()}
    rt.finish(f"{tag}-run1")

    # 2) pack + seal the stopped profile
    tar, err = pack(engine, vol1)
    res["steps"]["pack"] = {"ok": tar is not None, "manifest": _json_tail(err)}
    if tar is None:
        res["error"] = "pack failed"
        return res
    meta = seal(profile_id, 1, tar)
    res["steps"]["seal"] = {k: meta[k] for k in ("snapshot_id", "plaintext_bytes", "ciphertext_sha256")}

    # 3) restore into a fresh volume and reopen behind the SOCKS5 proxy
    vol2 = volume(f"phslice-{engine}-v2")
    ok, err = unpack(engine, vol2, open_sealed(meta))
    res["steps"]["restore"] = {"ok": ok, "manifest": _json_tail(err)}
    rt2 = Runtime(engine, f"phslice-{engine}-rt2", vol2, identity, proxy_spec("socks5"))
    ready2 = rt2.start()
    res["steps"]["open2"] = ready2
    if ready2["ok"]:
        obs2 = rt2.ctl("POST", "/ph/observe")
        observed2 = (obs2.get("body") or {}).get("observed", {})
        res["observed2"] = observed2
        res["stable_fields"] = {k: observed1.get(k) == observed2.get(k) for k in COMMITTED if k in observed1}
        res["canvas_same"] = observed1.get("canvasHash") == observed2.get("canvasHash")
        before = len(site_log())
        rt2.page("navigate", url=f"http://{SITE}:8000/read")
        rt2.wait_title(("read-done",))
        got = rt2.page("evaluate", script="() => document.getElementById('result').textContent")
        try:
            data = json.loads(((got.get("body") or {}).get("result") or {}).get("result") or "{}")
        except ValueError:
            data = {"raw": got}
        hits = site_log()[before:]
        res["steps"]["read"] = {
            "persistent_cookie": data.get("cookies", {}).get("ph_persist") == token,
            "session_cookie_present": "ph_sess" in data.get("cookies", {}),
            "localStorage": data.get("localStorage") == token,
            "indexedDB": data.get("indexedDB") == token,
            "via_proxy_only": bool(hits) and all(h["peer"] in ips[PROXY].values() for h in hits),
            "site_hits": [{"peer": h["peer"], "path": h["path"], "cookie_names": h["cookie_names"]} for h in hits],
        }
        res["memory_run2"] = rt2.memory()
        close2 = rt2.ctl("POST", "/ph/close")
        res["steps"]["close2"] = {"status": close2["status"], "result": close2.get("body"), "exit_code": rt2.wait_exit()}
    rt2.finish(f"{tag}-run2")

    # --- negative cases ---
    scratch = volume(f"phslice-{engine}-scratch")
    # wrong proxy password: the launch works, no request reaches the site
    rt3 = Runtime(engine, f"phslice-{engine}-rt3", scratch, identity, proxy_spec("http", password="wrong-" + secrets.token_hex(4)))
    r3 = rt3.start()
    observations = [observed1, res.get("observed2") or {}]
    if r3["ok"]:
        observations.append((rt3.ctl("POST", "/ph/observe").get("body") or {}).get("observed", {}))
    before, rejected_before = len(site_log()), proxy_log()["http_rejected"]
    nav3 = rt3.page("navigate", url=f"http://{SITE}:8000/write?v=wrongpass") if r3["ok"] else {"status": None}
    res["negative"]["wrong_proxy_password"] = {
        "launch": r3["event"], "navigate_status": nav3.get("status"),
        "navigate_error": ((nav3.get("body") or {}).get("error") or "")[:160],
        "site_hits": len(site_log()) - before,
        "proxy_rejections": proxy_log()["http_rejected"] - rejected_before,
    }
    if r3["ok"]:
        rt3.ctl("POST", "/ph/close")
        rt3.wait_exit()
    rt3.finish(f"{tag}-wrong-proxy-password")

    # hard kill: no clean close, so pack must refuse (no `full` snapshot)
    vol_kill = volume(f"phslice-{engine}-kill")
    rt4 = Runtime(engine, f"phslice-{engine}-rt4", vol_kill, identity, proxy_spec("http"))
    r4 = rt4.start()
    if r4["ok"]:
        observations.append((rt4.ctl("POST", "/ph/observe").get("body") or {}).get("observed", {}))
        sh(["docker", "kill", "--signal", "KILL", rt4.name], check=False)
        rt4.wait_exit()
    tar_k, err_k = pack(engine, vol_kill)
    res["negative"]["hard_kill_then_pack"] = {"launch": r4["event"], "pack_refused": tar_k is None,
                                              "reason": _json_tail(err_k)}
    rt4.finish(f"{tag}-hard-kill")

    # the browser dies under a live runner (crash/OOM): no clean close, no full snapshot
    vol_crash = volume(f"phslice-{engine}-crash")
    rt7 = Runtime(engine, f"phslice-{engine}-rt7", vol_crash, identity, proxy_spec("http"))
    r7 = rt7.start()
    crash: dict[str, Any] = {"launch": r7["event"]}
    if r7["ok"]:
        binary = "/opt/camoufox/camoufox-bin" if engine == "camoufox" else "/opt/fpchromium/"
        sh(["docker", "exec", rt7.name, "pkill", "-KILL", "-f", binary], check=False)
        crash["runner_exit_code"] = rt7.wait_exit()
        closed = [ln for ln in rt7.lines if ln.startswith("PH:CLOSED")]
        crash["runner_reported"] = json.loads(closed[-1].split(" ", 1)[1]) if closed else None
    tar_c, err_c = pack(engine, vol_crash)
    crash["pack_refused"] = tar_c is None
    crash["reason"] = _json_tail(err_c)
    res["negative"]["browser_crash_then_pack"] = crash
    rt7.finish(f"{tag}-browser-crash")

    # damaged identity
    broken = json.loads(json.dumps(identity))
    if engine == "camoufox":
        broken["payload"]["camou_config"].pop("navigator.userAgent")
    else:
        broken["payload"]["persona"]["seed"] = -5
    rt5 = Runtime(engine, f"phslice-{engine}-rt5", volume(f"phslice-{engine}-bad"), broken, proxy_spec("http"))
    r5 = rt5.start(timeout=120)
    res["negative"]["damaged_identity"] = {"event": r5["event"], "code": (r5.get("payload") or {}).get("code"),
                                           "exit_code": r5.get("exit_code")}
    rt5.finish(f"{tag}-damaged-identity")

    if engine == "camoufox":
        drift = json.loads(json.dumps(identity))
        drift["payload"]["camou_config"].pop("fonts", None)
        rt6 = Runtime(engine, f"phslice-{engine}-rt6", volume(f"phslice-{engine}-drift"), drift, proxy_spec("http"))
        r6 = rt6.start(timeout=120)
        res["negative"]["identity_drift"] = {"event": r6["event"], "code": (r6.get("payload") or {}).get("code"),
                                             "message": (r6.get("payload") or {}).get("message", "")[:200]}
        rt6.finish(f"{tag}-identity-drift")

    observations = [o for o in observations if o]
    res["observations"] = len(observations)
    res["unstable_committed"] = sorted(
        k for k in COMMITTED if len({json.dumps(o.get(k), sort_keys=True) for o in observations}) > 1)
    res["canvas_distinct_values"] = len({o.get("canvasHash") for o in observations})
    res["fonts_detected"] = (observed1.get("fonts") or {}).get("present")
    res["_snapshot_meta"] = meta
    return res


def dead_proxy_check(engine: str, identity: dict) -> dict[str, Any]:
    sh(["docker", "stop", PROXY], check=False)
    try:
        rt = Runtime(engine, f"phslice-{engine}-dead", volume(f"phslice-{engine}-dead"), identity, proxy_spec("http"))
        r = rt.start()
        before = len(site_log())
        nav = rt.page("navigate", url=f"http://{SITE}:8000/write?v=deadproxy") if r["ok"] else {"status": None}
        result = {"launch": r["event"], "navigate_status": nav.get("status"),
                  "navigate_error": ((nav.get("body") or {}).get("error") or "")[:160],
                  "site_hits": len(site_log()) - before}
        if r["ok"]:
            rt.ctl("POST", "/ph/close")
            rt.wait_exit()
        rt.finish(f"{engine}-dead-proxy")
        return result
    finally:
        sh(["docker", "start", PROXY], check=False)
        time.sleep(2)


def cross_engine_restore(results: dict[str, Any]) -> dict[str, Any]:
    metas = {e: r.get("_snapshot_meta") for e, r in results.items() if r.get("_snapshot_meta")}
    if len(metas) < 2:
        return {"skipped": "needs both engines"}
    a, b = "camoufox", "fingerprint_chromium"
    data = open_sealed(metas[a])
    ok, err = unpack(a, volume("phslice-cross"), data, image_engine=b)
    return {"camoufox_snapshot_into_fingerprint_chromium_refused": not ok, "reason": _json_tail(err)}


def _json_tail(text: str) -> Any:
    for line in reversed((text or "").splitlines()):
        try:
            return json.loads(line)
        except ValueError:
            continue
    return text[-300:] if text else None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--engines", default="camoufox,fingerprint_chromium")
    parser.add_argument("--target-os", default="windows")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    started = time.time()
    ips = setup_network()
    results: dict[str, Any] = {}
    dead: dict[str, Any] = {}
    for engine in args.engines.split(","):
        print(f"== {engine}", flush=True)
        try:
            results[engine] = run_engine(engine, args.target_os, ips)
        except Exception as e:  # keep evidence for the other engine
            results[engine] = {"engine": engine, "error": f"{type(e).__name__}: {redact(str(e))[:500]}"}
        ident_file = OUT / "identities" / f"{engine}-{args.target_os}.json"
        if ident_file.exists():
            dead[engine] = dead_proxy_check(engine, json.loads(ident_file.read_text()))
    report = {
        "label": "DEV · TEST-SITE · MOCK coordinator/store · not production",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "duration_s": round(time.time() - started, 1),
        "host": {"platform": platform.platform(), "machine": platform.machine(),
                 "docker": sh(["docker", "version", "--format", "{{.Server.Version}} {{.Server.Arch}}"]).stdout.strip()},
        "network": {"runtime": f"{NET_INT} (--internal)", "site": f"{SITE} on {NET_EXT} only", "proxy": ips.get(PROXY)},
        "runtime_container": {"user": "10001", "read_only_rootfs": True, "tmpfs": ["/run/ph (0700)", "/tmp"],
                              "security_opt": ["no-new-privileges", "seccomp=runtime/seccomp/browser-userns.json"],
                              "memory_limit": "3g", "published_ports": []},
        "engines": {e: {k: v for k, v in r.items() if not k.startswith("_")} for e, r in results.items()},
        "dead_proxy": dead,
        "cross_engine_restore": cross_engine_restore(results),
        "builds": {e: get_provider(e).build.id for e in results},
    }
    path = OUT / "report.json"
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str))
    (OUT / "report.json.sha256").write_text(hashlib.sha256(path.read_bytes()).hexdigest() + "  report.json\n")
    print(json.dumps({e: r.get("error") or "ok" for e, r in results.items()}))
    return 0


if __name__ == "__main__":
    os.umask(0o077)
    sys.exit(main())
