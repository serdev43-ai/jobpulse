"""Minimal forward-only SQL migrations for the `core` schema.

Why not Alembic: we have no ORM models and only a handful of hand-written SQL files. Each file
in `migrations/` runs once, in name order, inside a transaction; applied versions and their
checksums are recorded in `core.schema_migrations`. Editing an applied file is an error (write
a new migration instead).

    python -m jobpulse.migrate
"""

from __future__ import annotations

import hashlib
from importlib import resources

import psycopg
from psycopg import sql

from jobpulse.config import get_settings
from jobpulse.logging import configure_logging, get_logger

log = get_logger(__name__)


def _migrations() -> list[tuple[str, str]]:
    files = resources.files("jobpulse.migrations")
    return sorted(
        (f.name, f.read_text(encoding="utf-8")) for f in files.iterdir() if f.name.endswith(".sql")
    )


def migrate(database_url: str | None = None) -> list[str]:
    url = database_url or get_settings().database_url
    applied_now: list[str] = []
    with psycopg.connect(url) as conn:
        conn.execute("CREATE SCHEMA IF NOT EXISTS core")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS core.schema_migrations (
                   version text PRIMARY KEY,
                   checksum text NOT NULL,
                   applied_at timestamptz NOT NULL DEFAULT now())"""
        )
        # Serialise concurrent migrators (two containers starting at once).
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('jobpulse_migrate'))")
        done: dict[str, str] = dict(
            conn.execute("SELECT version, checksum FROM core.schema_migrations").fetchall()
        )
        for name, script in _migrations():
            checksum = hashlib.sha256(script.encode()).hexdigest()
            if name in done:
                if done[name] != checksum:
                    raise RuntimeError(f"migration {name} changed after being applied")
                continue
            conn.execute(script.encode())
            conn.execute(
                "INSERT INTO core.schema_migrations (version, checksum) VALUES (%s, %s)",
                (name, checksum),
            )
            applied_now.append(name)
            log.info("migration_applied", version=name)
        ensure_api_login(conn)
    return applied_now


def ensure_api_login(conn: psycopg.Connection[object], role: str = "jobpulse_api") -> bool:
    """Create/refresh the API's login role (member of jobpulse_reader) from API_DB_PASSWORD."""
    secret = get_settings().api_db_password
    if secret is None:
        return False
    exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone()
    verb = sql.SQL("ALTER ROLE") if exists else sql.SQL("CREATE ROLE")
    conn.execute(
        sql.SQL("{} {} LOGIN PASSWORD {}").format(
            verb, sql.Identifier(role), sql.Literal(secret.get_secret_value())
        )
    )
    conn.execute(sql.SQL("GRANT jobpulse_reader TO {}").format(sql.Identifier(role)))
    log.info("api_login_role_ready", role=role)
    return True


def main() -> None:
    s = get_settings()
    configure_logging(s.log_level, json=s.log_json)
    applied = migrate()
    log.info("migrations_done", applied=applied)


if __name__ == "__main__":
    main()
