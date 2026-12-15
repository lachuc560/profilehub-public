"""The managed launch's proxy preflight contract (REVIEW_V6 §5, V4-04), no browser needed."""

from __future__ import annotations

import json

import pytest

from profilehub.runtime import preflight as PF

EXIT, DIRECT = "203.0.113.7", "198.51.100.1"


def parse(value, deployment="production"):
    return PF.parse(value, deployment_name=deployment)


@pytest.mark.parametrize("value,deployment,code", [
    (None, "production", "preflight_required"),
    ({}, "production", "preflight_required"),
    ({"url": "http://probe.test/ip", "expect": {"egress_ip_in": [EXIT]}}, "production", "preflight_not_https"),
    ({"url": "ftp://probe.test/ip", "scope": "dev_fixture", "expect": {"egress_ip_in": [EXIT]}}, "dev", "preflight_not_https"),
    ({"url": "https:///ip", "expect": {"egress_ip_in": [EXIT]}}, "production", "preflight_not_https"),
    ({"url": "https://u:p@probe.test/ip", "expect": {"egress_ip_in": [EXIT]}}, "production", "preflight_bad_url"),
    ({"url": "https://probe.test/ip"}, "production", "preflight_no_expectation"),
    ({"url": "https://probe.test/ip", "expect": {"egress_ip_in": []}}, "production", "preflight_no_expectation"),
    ({"url": "https://probe.test/ip", "expect": {"egress_ip_in": ["proxy-1"]}}, "production", "preflight_bad_expectation"),
    ({"url": "https://probe.test/ip", "expect": {"egress_ip_not_in": DIRECT}}, "production", "preflight_bad_expectation"),
    ({"url": "https://probe.test/ip", "scope": "staging", "expect": {"egress_ip_in": [EXIT]}}, "production", "preflight_bad_scope"),
    ({"url": "http://site:8000/_egress", "scope": "dev_fixture", "expect": {"egress_ip_in": [EXIT]}}, "production",
     "preflight_dev_fixture_outside_dev"),
    ({"url": "https://probe.test/ip", "expect": {"egress_ip_in": [EXIT]}, "timeout_ms": 500}, "production", "preflight_bad_timeout"),
])
def test_a_bad_probe_configuration_is_refused(value, deployment, code):
    with pytest.raises(PF.PreflightConfigError) as e:
        parse(value, deployment)
    assert e.value.code == code


def test_valid_configurations():
    pf = parse({"url": "https://probe.test/ip", "expect": {"egress_ip_not_in": [DIRECT]}})
    assert pf.scope == "production" and pf.egress_not_in == {DIRECT} and pf.timeout_ms == 20_000
    dev = parse({"url": "http://site:8000/_egress", "scope": "dev_fixture", "expect": {"egress_ip_in": [EXIT]}}, "dev")
    assert dev.describe() == {"probe": "http://site:8000/_egress", "scope": "dev_fixture", "egress_in": [EXIT],
                              "egress_not_in": []}


def test_an_unset_deployment_is_production(monkeypatch):
    monkeypatch.delenv("PH_DEPLOYMENT", raising=False)
    assert PF.deployment() == "production"


def _ip(ip):
    return json.dumps({"ip": ip}).encode()


@pytest.mark.parametrize("status,body,reason", [
    (None, None, "probe_status"),
    (302, _ip(EXIT), "probe_status"),  # a redirect is not an answer from the probe
    (407, b"", "probe_status"),
    (503, _ip(EXIT), "probe_status"),
    (200, b"<html>login</html>", "probe_body"),  # a captive portal or a proxy error page
    (200, b'{"addr": "203.0.113.7"}', "probe_body"),
    (200, _ip("198.51.100.200"), "egress_unexpected"),
    (200, _ip(DIRECT), "egress_direct"),
])
def test_the_probe_answer_fails_closed(status, body, reason):
    pf = parse({"url": "https://probe.test/ip", "expect": {"egress_ip_in": [EXIT, DIRECT], "egress_ip_not_in": [DIRECT]}})
    if reason == "egress_unexpected":
        pf = parse({"url": "https://probe.test/ip", "expect": {"egress_ip_in": [EXIT]}})
    ok, detail = PF.judge(pf, status, body)
    assert not ok and detail["reason"] == reason


def test_the_expected_egress_passes():
    pf = parse({"url": "https://probe.test/ip", "expect": {"egress_ip_in": [EXIT], "egress_ip_not_in": [DIRECT]}})
    assert PF.judge(pf, 200, _ip(EXIT)) == (True, {"status": 200, "egress_ip": EXIT})
    only_not = parse({"url": "https://probe.test/ip", "expect": {"egress_ip_not_in": [DIRECT]}})
    assert PF.judge(only_not, 200, _ip("192.0.2.44"))[0]  # rotating exit: anything but the worker's own address


# --- REVIEW_V7 V7-01: the probe answers directly; a redirect never passes ------------------

PROBE = "https://probe.test/ip"


def fetched(**over):
    """What runner.PROBE_FETCH_JS returns, plus the requests/responses the page saw."""
    r = {"status": 200, "type": "cors", "url": PROBE, "redirected": False, "body": json.dumps({"ip": EXIT}),
         "requests": [PROBE], "responses": [[PROBE, 200]]}
    return {**r, **over}


def https_probe():
    return parse({"url": PROBE, "expect": {"egress_ip_in": [EXIT]}})


def test_a_direct_https_answer_passes():
    assert PF.judge_fetch(https_probe(), fetched()) == (True, {"status": 200, "egress_ip": EXIT})
    # the same URL written differently is the same endpoint
    assert PF.judge_fetch(https_probe(), fetched(url="https://PROBE.test:443/ip"))[0]


@pytest.mark.parametrize("case,result", [
    # fetch(redirect: "manual") does not follow: the browser stops at the 302
    ("https_302_to_https_same_host", fetched(type="opaqueredirect", status=0, body=None, responses=[[PROBE, 302]])),
    ("https_302_to_http", fetched(type="opaqueredirect", status=0, body=None, responses=[[PROBE, 301]])),
    # a 302 without CORS headers ends in a network error, still a redirect
    ("https_302_without_cors", {"error": "TypeError: Failed to fetch", "requests": [PROBE], "responses": [[PROBE, 302]]}),
    # had anything followed: final answer from elsewhere, even if it is HTTPS again
    ("https_http_https_chain", fetched(redirected=True, url="https://probe.test/ip?x=1",
                                       requests=[PROBE, "http://probe.test/hop", "https://probe.test/ip?x=1"],
                                       responses=[[PROBE, 302], ["http://probe.test/hop", 302], ["https://probe.test/ip?x=1", 200]])),
])
def test_a_redirect_is_never_accepted(case, result):
    ok, detail = PF.judge_fetch(https_probe(), result)
    assert not ok and detail["reason"] == "probe_redirect", case


def test_the_answer_must_come_from_the_configured_endpoint():
    ok, detail = PF.judge_fetch(https_probe(), fetched(url="http://probe.test/ip"))
    assert not ok and detail == {"reason": "probe_url_mismatch", "url": "http://probe.test/ip"}
    ok, detail = PF.judge_fetch(https_probe(), fetched(url="https://other.test/ip?token=abc"))
    assert not ok and detail["url"] == "https://other.test/ip"  # logged without the query


def test_the_probe_may_cause_no_other_request():
    ok, detail = PF.judge_fetch(https_probe(), fetched(requests=[PROBE, "http://tracker.test/p?id=1"]))
    assert not ok and detail == {"reason": "probe_extra_request", "requests": ["http://tracker.test/p"]}


def test_a_fetch_error_fails_closed():
    ok, detail = PF.judge_fetch(https_probe(), {"error": "NetworkError when attempting to fetch resource.",
                                                "requests": [PROBE], "responses": []})
    assert not ok and detail["reason"] == "probe_error"


@pytest.mark.parametrize("a,b", [
    ("https://Probe.Test/ip", "https://probe.test:443/ip"),
    ("http://site:8000/_egress", "http://SITE:8000/_egress#x"),
    ("https://probe.test", "https://probe.test/"),
])
def test_url_normalization(a, b):
    assert PF.normalize_url(a) == PF.normalize_url(b)
