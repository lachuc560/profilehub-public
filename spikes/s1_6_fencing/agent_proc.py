"""A worker agent as its own OS process, for S1.6 cases that need a real
SIGSTOP or SIGKILL of the agent (not the in-process fault shim).

Reads one JSON config line on stdin (it carries the test proxy password, so
nothing secret is on the command line or in the environment), acquires and
starts one runtime, then prints the agent's events as JSON lines until it is
stopped or killed.
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
import threading
import time
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import backend as B  # noqa: E402

from profilehub.agent import fencing as F  # noqa: E402
from profilehub.agent.journal import Journal  # noqa: E402
from profilehub.coordinator import core  # noqa: E402


_OUT_LOCK = threading.Lock()


def out(obj: dict) -> None:
    line = json.dumps(obj, default=str) + "\n"
    with _OUT_LOCK:  # several threads print: keep each JSON line whole
        sys.stdout.write(line)
        sys.stdout.flush()


def main() -> int:
    cfg = json.loads(sys.stdin.readline())
    B.S.PROXY_PASS = cfg.pop("proxy_pass")
    core.RUNTIME_TTL_S = cfg["ttl"]

    @contextlib.contextmanager
    def tx():
        with psycopg.connect(cfg["db_url"], row_factory=dict_row) as conn, conn.transaction():
            yield conn

    backend = B.SpikeBackend(cfg["engine"], cfg["identity"], cfg["worker"], tag=cfg["tag"],
                             profile_id=cfg["profile_id"], proxy=B.S.proxy_spec("http"))
    real_push, real_start = backend.push_grant, backend.start

    def push(h, grant):
        # Printed BEFORE the exec starts: a push in flight when this process is
        # stopped or killed may still reach the runner, so the harness bounds the
        # runner's deadline by the latest deadline ever sent, not the latest confirmed.
        out({"src": "push", "event": "push_started", "seq": grant["sequence"], "deadline": grant["deadline"]})
        return real_push(h, grant)

    def start(h, grant, **kw):
        out({"src": "push", "event": "spec_grant", "seq": grant["sequence"], "deadline": grant["deadline"]})
        return real_start(h, grant, **kw)

    backend.push_grant, backend.start = push, start
    agent = F.Agent(tx, cfg["worker"], cfg["boot"], backend=backend, journal=Journal(Path(cfg["journal"])),
                    clock=B.clock_map(), margin_s=cfg["margin"], renew_every_s=cfg["every"])
    agent.register("dev-arm64", "arm64")
    out({"event": "reconciled", "report": agent.reconcile(), "pid": os.getpid(), "instance": agent.instance})
    with tx() as c:
        g = core.acquire_runtime(c, cfg["profile_id"], cfg["worker"])
    h = agent.start(g)
    with tx() as c:
        core.activate(c, g.runtime_id, g.fencing_token)
    out({"event": "started", "runtime_id": str(g.runtime_id), "container": h.name,
         "clock_offset": agent.clock.offset, "clock_rtt": agent.clock.rtt})
    seen_a = seen_b = 0
    while True:  # report what the agent does, until SIGSTOP/SIGKILL
        for e in h.events[seen_a:]:
            out({"src": "agent", **e})
        for e in backend.log[seen_b:]:
            out({"src": "backend", **{k: v for k, v in e.items() if k != "body"}})
        seen_a, seen_b = len(h.events), len(backend.log)
        time.sleep(0.2)


if __name__ == "__main__":
    sys.exit(main())
