from __future__ import annotations

import asyncio
import json

from profilehub.runtime import preflight as PF
from profilehub.runtime.runner import Runner, overlay_differences


def _cookie(name: str, *, expires: float | None = None) -> dict[str, object]:
    c: dict[str, object] = {"name": name, "domain": ".example.com", "path": "/", "value": f"v-{name}"}
    if expires is not None:
        c["expires"] = expires
    return c


def test_expired_cookies_dropped_by_browser_do_not_fail_verification() -> None:
    now = 1_700_000_000.0
    wanted = {
        "cookies": [
            _cookie("session_cookie", expires=-1),
            _cookie("future_cookie", expires=now + 600),
            _cookie("expired_cookie", expires=now - 10),
        ],
        "origins": [],
    }
    actual = {
        "cookies": [
            _cookie("session_cookie", expires=-1),
            _cookie("future_cookie", expires=now + 600),
        ],
        "origins": [],
    }
    assert overlay_differences(wanted, actual, now=now) == []


def test_expired_cookie_still_present_in_actual_is_not_extra() -> None:
    now = 1_700_000_000.0
    expired = _cookie("expired_cookie", expires=now)
    wanted = {"cookies": [_cookie("session_cookie"), expired], "origins": []}
    actual = {"cookies": [_cookie("session_cookie"), expired], "origins": []}
    assert overlay_differences(wanted, actual, now=now) == []


def test_missing_live_or_session_cookie_still_fails_closed() -> None:
    now = 1_700_000_000.0
    for cookie in (_cookie("session_cookie", expires=-1), _cookie("omitted_expires"), _cookie("live", expires=now + 60)):
        wanted = {"cookies": [cookie], "origins": []}
        actual = {"cookies": [], "origins": []}
        assert overlay_differences(wanted, actual, now=now) == ["cookies differ: missing 1, extra 0"]


def test_unexpected_extra_cookie_still_fails_closed() -> None:
    now = 1_700_000_000.0
    wanted = {"cookies": [_cookie("session_cookie", expires=-1)], "origins": []}
    actual = {"cookies": [_cookie("session_cookie", expires=-1), _cookie("rogue", expires=now + 60)], "origins": []}
    assert overlay_differences(wanted, actual, now=now) == ["cookies differ: missing 0, extra 1"]


class _FakePage:
    def __init__(self, outcomes: list[dict[str, object]]) -> None:
        self._outcomes = list(outcomes)
        self._listeners: dict[str, list[object]] = {}
        self.calls: list[int] = []

    def on(self, event: str, fn: object) -> None:
        self._listeners.setdefault(event, []).append(fn)

    def remove_listener(self, event: str, fn: object) -> None:
        if event in self._listeners and fn in self._listeners[event]:
            self._listeners[event].remove(fn)

    async def evaluate(self, _script: str, arg: dict[str, object]) -> dict[str, object]:
        self.calls.append(int(arg["timeoutMs"]))
        item = self._outcomes.pop(0)
        if "_raise" in item:
            raise item["_raise"]  # type: ignore[misc]
        for url in item.get("_requests", []):  # type: ignore[attr-defined]
            for fn in self._listeners.get("request", []):
                fn(type("Req", (), {"url": url})())
        for url, status in item.get("_responses", []):  # type: ignore[attr-defined]
            for fn in self._listeners.get("response", []):
                fn(type("Resp", (), {"url": url, "status": status})())
        return {k: v for k, v in item.items() if not k.startswith("_")}

    async def close(self) -> None:
        return None


class _FakeContext:
    def __init__(self, page: _FakePage) -> None:
        self._page = page

    async def new_page(self) -> _FakePage:
        return self._page


def _runner_with_page(page: _FakePage, *, expect_in: list[str] | None = None, expect_not_in: list[str] | None = None) -> Runner:
    r = object.__new__(Runner)
    r.context = _FakeContext(page)
    r.preflight = PF.parse(
        {
            "url": "https://api.ipify.org?format=json",
            "scope": "production",
            "timeout_ms": 20_000,
            "expect": {
                **({"egress_ip_in": expect_in} if expect_in else {}),
                **({"egress_ip_not_in": expect_not_in} if expect_not_in else {}),
            },
        },
        deployment_name="production",
    )
    return r


def test_preflight_retries_once_on_transient_probe_error_without_response() -> None:
    url = "https://api.ipify.org?format=json"
    page = _FakePage([
        {"error": "signal is aborted without reason", "_requests": [url], "_responses": []},
        {
            "status": 200,
            "type": "cors",
            "url": url,
            "redirected": False,
            "body": json.dumps({"ip": "92.112.131.168"}),
            "_requests": [url],
            "_responses": [[url, 200]],
        },
    ])
    runner = _runner_with_page(page, expect_not_in=["14.191.160.149"])
    ok, detail = asyncio.run(runner._preflight())
    assert ok is True
    assert detail["egress_ip"] == "92.112.131.168"
    assert page.calls == [20_000, 20_000]


def test_preflight_does_not_retry_on_redirect_or_direct_egress() -> None:
    url = "https://api.ipify.org?format=json"
    redirect_page = _FakePage([
        {"type": "opaqueredirect", "status": 0, "url": url, "redirected": False, "body": None,
         "_requests": [url], "_responses": [[url, 302]]},
    ])
    ok1, detail1 = asyncio.run(_runner_with_page(redirect_page, expect_not_in=["14.191.160.149"])._preflight())
    assert ok1 is False and detail1["reason"] == "probe_redirect"
    assert len(redirect_page.calls) == 1

    direct_page = _FakePage([
        {"status": 200, "type": "cors", "url": url, "redirected": False,
         "body": json.dumps({"ip": "14.191.160.149"}), "_requests": [url], "_responses": [[url, 200]]},
    ])
    ok2, detail2 = asyncio.run(_runner_with_page(direct_page, expect_not_in=["14.191.160.149"])._preflight())
    assert ok2 is False and detail2["reason"] == "egress_direct"
    assert len(direct_page.calls) == 1


def test_preflight_retries_on_evaluate_timeout_and_partial_response_abort() -> None:
    url = "https://api.ipify.org?format=json"
    ok_item = {
        "status": 200,
        "type": "cors",
        "url": url,
        "redirected": False,
        "body": json.dumps({"ip": "92.112.131.168"}),
        "_requests": [url],
        "_responses": [[url, 200]],
    }
    # 1. TimeoutError on attempt 0 + partial-response abort on attempt 1 -> succeeds on attempt 2
    page = _FakePage([
        {"_raise": asyncio.TimeoutError()},
        {"error": "signal is aborted without reason", "_requests": [url], "_responses": [[url, 200]]},
        ok_item,
    ])
    ok, detail = asyncio.run(_runner_with_page(page, expect_not_in=["14.191.160.149"])._preflight())
    assert ok is True
    assert detail["egress_ip"] == "92.112.131.168"
    assert page.calls == [20_000, 20_000, 20_000]

    # 2. All 3 attempts timeout -> non-empty error string
    all_timeout = _FakePage([{"_raise": asyncio.TimeoutError()} for _ in range(3)])
    ok_fail, detail_fail = asyncio.run(_runner_with_page(all_timeout, expect_not_in=["14.191.160.149"])._preflight())
    assert ok_fail is False
    assert detail_fail["reason"] == "probe_error"
    assert "timeout" in detail_fail["error"].lower()
    assert len(all_timeout.calls) == 3

    # 3. Non-2xx status still fails on attempt 0 without retrying
    bad_status = _FakePage([
        {"status": 502, "type": "cors", "url": url, "redirected": False, "body": "bad", "_requests": [url], "_responses": [[url, 502]]},
    ])
    ok_status, detail_status = asyncio.run(_runner_with_page(bad_status, expect_not_in=["14.191.160.149"])._preflight())
    assert ok_status is False and detail_status["reason"] == "probe_status"
    assert len(bad_status.calls) == 1
