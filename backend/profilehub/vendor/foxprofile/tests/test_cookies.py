import json
import time

import pytest

from profilehub.vendor.foxprofile.browser import cookies


def _ext_cookie(**overrides):
    base = {
        "domain": ".example.com",
        "hostOnly": False,
        "httpOnly": True,
        "name": "sid",
        "path": "/",
        "sameSite": "lax",
        "secure": True,
        "session": False,
        "expirationDate": 2_000_000_000,
        "value": "abc",
    }
    base.update(overrides)
    return base


def test_parse_extension_json():
    [c] = cookies.parse_cookies(json.dumps([_ext_cookie()]))
    assert c == {
        "name": "sid",
        "value": "abc",
        "domain": ".example.com",
        "path": "/",
        "httpOnly": True,
        "secure": True,
        "sameSite": "Lax",
        "expires": 2_000_000_000.0,
    }


def test_parse_host_only_keeps_bare_domain():
    [c] = cookies.parse_cookies(json.dumps([_ext_cookie(domain="app.example.com", hostOnly=True)]))
    assert c["domain"] == "app.example.com"


def test_parse_non_host_only_adds_leading_dot():
    [c] = cookies.parse_cookies(json.dumps([_ext_cookie(domain="example.com", hostOnly=False)]))
    assert c["domain"] == ".example.com"


def test_same_site_none_without_secure_is_reported_not_rewritten():
    # ProfileHub: upstream forced Secure on; a cookie the site never set is not imported.
    result = cookies.parse_cookies_detailed(
        json.dumps([_ext_cookie(sameSite="no_restriction", secure=False)])
    )
    assert result.cookies == []
    assert [(e.position, e.code) for e in result.errors] == [(1, "same_site_none_requires_secure")]


def test_session_cookie_stays_a_session_cookie():
    # ProfileHub: upstream gave it a 365-day lifetime.
    result = cookies.parse_cookies_detailed(
        json.dumps([_ext_cookie(session=True, expirationDate=None)])
    )
    [c] = result.cookies
    assert c["expires"] == -1
    assert result.session_count == 1


def test_parse_playwright_layout():
    pw = {
        "name": "a",
        "value": "1",
        "domain": ".x.com",
        "path": "/",
        "expires": 2_000_000_000,
        "httpOnly": False,
        "secure": False,
        "sameSite": "Strict",
    }
    [c] = cookies.parse_cookies(json.dumps({"cookies": [pw]}))
    assert c["sameSite"] == "Strict"
    assert c["expires"] == 2_000_000_000.0


def test_entries_without_name_or_domain_are_reported():
    text = json.dumps([{"value": "x"}, _ext_cookie()])
    with pytest.raises(cookies.CookieError):
        cookies.parse_cookies(text)
    result = cookies.parse_cookies_detailed(text)
    assert [c["name"] for c in result.cookies] == ["sid"]
    assert [(e.position, e.code, e.detail) for e in result.errors] == [
        (1, "missing_field", "name,domain")
    ]
    assert [c["name"] for c in cookies.parse_cookies(text, allow_partial=True)] == ["sid"]


def test_parse_invalid_json_raises():
    with pytest.raises(cookies.CookieError):
        cookies.parse_cookies("[not json")


def test_parse_netscape_with_http_only_and_session():
    text = (
        "# Netscape HTTP Cookie File\n"
        "#HttpOnly_.shop.vn\tTRUE\t/\tTRUE\t2000000000\ttoken\tt0k\n"
        ".shop.vn\tTRUE\t/\tFALSE\t0\tvisitor\txyz\n"
        "# a comment\n"
        "malformed line\n"
    )
    result = cookies.parse_cookies_detailed(text)
    token, visitor = result.cookies
    assert token["httpOnly"] is True and token["secure"] is True
    assert token["expires"] == 2_000_000_000.0
    assert visitor["httpOnly"] is False
    assert visitor["expires"] == -1
    # The malformed line is line 5 and is reported, not dropped silently.
    assert [(e.position, e.code) for e in result.errors] == [(5, "wrong_field_count")]


def test_netscape_round_trip():
    source = [
        {
            "name": "a",
            "value": "1",
            "domain": ".x.com",
            "path": "/",
            "expires": 2_000_000_000,
            "httpOnly": True,
            "secure": True,
            "sameSite": "Lax",
        },
        {
            "name": "b",
            "value": "2",
            "domain": "y.com",
            "path": "/p",
            "expires": 2_000_000_000,
            "httpOnly": False,
            "secure": False,
            "sameSite": "Lax",
        },
    ]
    parsed = cookies.parse_cookies(cookies._to_netscape(source))
    assert [(c["name"], c["domain"], c["path"], c["httpOnly"]) for c in parsed] == [
        ("a", ".x.com", "/", True),
        ("b", "y.com", "/p", False),
    ]


def test_extension_json_round_trip():
    source = [
        {
            "name": "a",
            "value": "1",
            "domain": "y.com",
            "path": "/",
            "expires": -1,
            "httpOnly": False,
            "secure": True,
            "sameSite": "None",
        }
    ]
    [ext] = cookies._to_extension_json(source)
    assert ext["hostOnly"] is True and ext["session"] is True
    assert "expirationDate" not in ext
    assert ext["sameSite"] == "no_restriction"
    [back] = cookies.parse_cookies(json.dumps([ext]))
    assert back["domain"] == "y.com" and back["sameSite"] == "None"


def test_export_rejects_unknown_format():
    with pytest.raises(cookies.CookieError):
        cookies.export_text([], "xml")


def test_non_numeric_expiry_is_an_error():
    result = cookies.parse_cookies_detailed(json.dumps([_ext_cookie(expirationDate="soon")]))
    assert result.cookies == []
    assert [e.code for e in result.errors] == ["expiry_not_a_number"]


def test_expired_cookie_is_reported():
    result = cookies.parse_cookies_detailed(json.dumps([_ext_cookie(expirationDate=1_000)]))
    assert [e.code for e in result.errors] == ["already_expired"]


def test_unspecified_same_site_is_a_warning_not_an_error():
    result = cookies.parse_cookies_detailed(json.dumps([_ext_cookie(sameSite="unspecified")]))
    [c] = result.cookies
    assert c["sameSite"] == "Lax"
    assert result.errors == []
    assert [w.code for w in result.issues] == ["same_site_unspecified_as_lax"]


def test_summary_has_no_cookie_values():
    result = cookies.parse_cookies_detailed(json.dumps([_ext_cookie(value="SECRET-VALUE")]))
    assert "SECRET-VALUE" not in json.dumps(result.summary())
