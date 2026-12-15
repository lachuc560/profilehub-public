"""Direct egress (ADR-007): still measured, never unverified (review 20/11, item 5).

The owner's rule: a profile without a proxy keeps the preflight — the browser must report
the exit address it used, and that address goes into the audit. What changes is the
expectation: there is no proxy exit to compare with, so the measured address is recorded
instead of being checked against a list.
"""
from __future__ import annotations

import json

import pytest

from profilehub.runtime import preflight as PF

URL = "https://probe.example/ip"


def test_a_direct_probe_needs_no_expected_egress():
    pf = PF.parse({"url": URL, "scope": "production", "mode": "direct"}, deployment_name="production", direct=True)
    assert pf.direct and not pf.egress_in and not pf.egress_not_in
    ok, detail = PF.judge(pf, 200, json.dumps({"ip": "203.0.113.9"}).encode())
    assert ok and detail["egress_ip"] == "203.0.113.9"


def test_a_direct_probe_still_refuses_bad_answers():
    pf = PF.parse({"url": URL, "mode": "direct"}, deployment_name="production", direct=True)
    assert PF.judge(pf, 500, b'{"ip":"203.0.113.9"}')[0] is False
    assert PF.judge(pf, 200, b"not json")[0] is False


def test_a_direct_probe_cannot_claim_an_expected_exit():
    """Someone configuring `egress_ip_in` for a no-proxy profile is confused: refuse it."""
    with pytest.raises(PF.PreflightConfigError) as exc:
        PF.parse({"url": URL, "mode": "direct", "expect": {"egress_ip_in": ["203.0.113.9"]}},
                 deployment_name="production", direct=True)
    assert exc.value.code == "preflight_direct_expectation"


def test_a_proxied_launch_still_requires_an_expectation():
    with pytest.raises(PF.PreflightConfigError):
        PF.parse({"url": URL}, deployment_name="production", direct=False)


def test_the_runner_spec_for_a_direct_launch_has_no_proxy_and_a_direct_probe(monkeypatch):
    from profilehub.agent import native_backend as nb

    recorded: dict = {}
    backend = object.__new__(nb.NativeRuntimeBackend)
    captures: dict = {}

    def fake_preflight(expected, own):
        captures.update({"expected": expected, "own": own})
        return {"url": URL, "scope": "production", "mode": "direct"}

    backend.cfg = type("Cfg", (), {"preflight_url": URL, "preflight_scope": "production",
                                   "worker_id": "w", "window": None, "deployment": "dev",
                                   "executables": {}, "preflight": staticmethod(fake_preflight)})()
    backend.live = {"rid": type("L", (), {"material": {"identity": {}, "proxy": None, "profile_id": "p",
                                                       "start_urls": []}, "token": "t", "overlay": None,
                                          "proc": None})()}
    backend.ports = {}
    backend.page_control = False
    backend.dev_control_dir = None
    backend.profile_dir = lambda name: "/tmp/x"
    backend._note = lambda *a, **kw: None
    written: dict = {}
    backend._write_record = lambda name, data: written.update(data)

    monkeypatch.setattr(nb.subprocess, "Popen", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("no spawn")))
    with pytest.raises(RuntimeError):
        backend.start(type("H", (), {"grant": type("G", (), {"runtime_id": "rid", "fencing_token": 1})(),
                                     "name": "n"})(), {})
    assert backend.direct_preflight() == {"url": URL, "scope": "production", "mode": "direct"}
    assert captures == {}, "a direct launch never builds a proxy expectation"
