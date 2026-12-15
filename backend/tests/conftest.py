"""Test fixtures against a real Postgres (PROFILEHUB_TEST_DATABASE_URL).

Each test module starts from an empty schema with migrations applied, one
workspace, both engine builds, an admin (MFA enrolled through the API) and a
staff account. Passwords are generated per run and never printed.
"""

from __future__ import annotations

import base64
import os
import secrets
from pathlib import Path

import psycopg
import pyotp
import pytest
from fastapi.testclient import TestClient
from psycopg.rows import dict_row

from profilehub import db
from profilehub.cli import ensure_workspace, sync_engine_builds
from profilehub.config import Settings
from profilehub.services import auth as auth_service
from profilehub.services import operators
from profilehub.services.common import set_master_key


def _load_dev_env() -> None:
    env = Path(__file__).resolve().parents[2] / ".dev" / "profilehub.env"
    if env.exists() and "PROFILEHUB_TEST_DATABASE_URL" not in os.environ:
        for line in env.read_text().splitlines():
            if line.startswith("PROFILEHUB_TEST_DATABASE_URL="):
                os.environ["PROFILEHUB_TEST_DATABASE_URL"] = line.split("=", 1)[1]


_load_dev_env()
DB_URL = os.environ.get("PROFILEHUB_TEST_DATABASE_URL")


@pytest.fixture(scope="module")
def database():
    if not DB_URL:
        # CI sets PROFILEHUB_REQUIRE_INFRA=1: a missing database is then a failure, not a
        # green run with everything skipped (review 20/11, item 7).
        if os.environ.get("PROFILEHUB_REQUIRE_INFRA") == "1":
            pytest.fail("PROFILEHUB_TEST_DATABASE_URL is not set and PROFILEHUB_REQUIRE_INFRA=1")
        pytest.skip("PROFILEHUB_TEST_DATABASE_URL not set")
    with psycopg.connect(DB_URL, autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    db.migrate(DB_URL)
    key = secrets.token_bytes(32)
    set_master_key(key)
    with psycopg.connect(DB_URL, row_factory=dict_row) as conn:
        ws = ensure_workspace(conn, "Test workspace")
        sync_engine_builds(conn, paused={})  # tests exercise both engines
    auth_service.limiter._hits.clear()
    auth_service.mfa_limiter._hits.clear()
    return {"url": DB_URL, "workspace_id": ws["id"], "key": key}


@pytest.fixture(scope="module")
def settings(database, tmp_path_factory):
    key_file = tmp_path_factory.mktemp("keys") / "master.key"
    key_file.write_text(base64.b64encode(database["key"]).decode())
    key_file.chmod(0o600)
    return Settings(database_url=database["url"], master_key_file=key_file, environment="test",
                    cookie_secure=True, allowed_origins=("https://testserver",))


@pytest.fixture(scope="module")
def app(settings):
    from profilehub.api.app import create_app

    return create_app(settings)


class Client:
    """A logged-in browser: keeps cookies and sends the CSRF header."""

    def __init__(self, app, email: str, password: str, totp_seed: str | None = None):
        self.http = TestClient(app, base_url="https://testserver")
        self.http.__enter__()
        self.email, self.password, self.totp_seed = email, password, totp_seed

    def login(self, mfa: bool = True):
        r = self.http.post("/api/v1/auth/login", json={"email": self.email, "password": self.password})
        assert r.status_code == 200, r.text
        if mfa and self.totp_seed:
            self.post("/api/v1/auth/mfa/verify", json={"code": pyotp.TOTP(self.totp_seed).now()}, ok=True)
        return r

    @property
    def csrf(self) -> str:
        return self.http.cookies.get("ph_csrf") or ""

    def get(self, url, **kw):
        return self.http.get(url, **kw)

    def _send(self, method, url, ok=False, **kw):
        headers = kw.pop("headers", {})
        headers.setdefault("x-csrf-token", self.csrf)
        r = self.http.request(method, url, headers=headers, **kw)
        if ok:
            assert r.status_code < 300, r.text
        return r

    def post(self, url, ok=False, **kw):
        return self._send("POST", url, ok, **kw)

    def patch(self, url, ok=False, **kw):
        return self._send("PATCH", url, ok, **kw)

    def put(self, url, ok=False, **kw):
        return self._send("PUT", url, ok, **kw)

    def delete(self, url, ok=False, **kw):
        return self._send("DELETE", url, ok, **kw)


def _make_operator(database, email, role):
    password = secrets.token_urlsafe(18)
    with psycopg.connect(database["url"], row_factory=dict_row) as conn:
        op = operators.create_operator(conn, None, database["workspace_id"], email, email.split("@")[0], role, password)
    return op, password


@pytest.fixture(scope="module")
def admin(app, database):
    op, password = _make_operator(database, "admin@example.test", "admin")
    client = Client(app, op["email"], password)
    client.login(mfa=False)
    enroll = client.post("/api/v1/auth/mfa/enroll", ok=True).json()
    seed = enroll["seed"]
    client.post("/api/v1/auth/mfa/confirm", json={"code": pyotp.TOTP(seed).now()}, ok=True)
    client.totp_seed = seed
    client.id = op["id"]
    return client


@pytest.fixture(scope="module")
def staff(app, database):
    op, password = _make_operator(database, "staff@example.test", "staff")
    client = Client(app, op["email"], password)
    client.login()
    client.id = op["id"]
    return client
