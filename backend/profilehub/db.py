"""Postgres access: a connection pool, transactions, and numbered SQL migrations."""

from __future__ import annotations

import contextlib
import re
from collections.abc import Iterator
from importlib import resources

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

_pool: ConnectionPool | None = None


def init_pool(url: str, min_size: int = 1, max_size: int = 25) -> ConnectionPool:
    global _pool
    if _pool is not None:
        _pool.close()
    _pool = ConnectionPool(
        url,
        min_size=min_size,
        max_size=max_size,
        kwargs={"row_factory": dict_row, "autocommit": False},
        open=True,
    )
    return _pool


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


@contextlib.contextmanager
def tx() -> Iterator[psycopg.Connection]:
    """One transaction: commit on success, roll back on any exception."""
    if _pool is None:
        raise RuntimeError("database pool is not initialised")
    with _pool.connection() as conn, conn.transaction():
        yield conn


MIGRATION_NAME = re.compile(r"^(?P<number>\d{4})_[a-z0-9_]+\.sql$")


def migration_name_ok(name: str) -> int:
    """The number of a well-formed migration file, or a loud failure.

    A copy named `0010_x 2.sql` used to be applied after `0010_x.sql` and aborted a fresh
    schema with DuplicateTable (16 such files were found on 20/11)."""
    match = MIGRATION_NAME.match(name)
    if match is None:
        raise RuntimeError(f"migration file name {name!r} is not NNNN_snake_case.sql")
    return int(match.group("number"))


def migrate(url: str, until: str | None = None) -> list[str]:
    """Apply pending migrations in order, each in its own transaction.

    `until` stops after that file (upgrade tests build an older schema first)."""
    applied: list[str] = []
    files = sorted(
        (f for f in resources.files("profilehub.migrations").iterdir()
         if f.name.endswith(".sql") and (until is None or f.name <= until)),
        key=lambda f: f.name,
    )
    numbers: dict[int, str] = {}
    for f in files:
        number = migration_name_ok(f.name)
        if number in numbers:
            raise RuntimeError(f"two migrations share {number:04d}: {numbers[number]!r} and {f.name!r}")
        numbers[number] = f.name
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations (name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        done = {r[0] for r in conn.execute("SELECT name FROM schema_migrations").fetchall()}
        for f in files:
            if f.name in done:
                continue
            with conn.transaction():
                conn.execute(f.read_text(encoding="utf-8"))
                conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (f.name,))
            applied.append(f.name)
    return applied
