"""Application database. The original ERP send-state files remain authoritative."""
from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any


SCHEMA = (
    """CREATE TABLE IF NOT EXISTS alegra_activations (
        activator TEXT PRIMARY KEY, locked_until BIGINT NOT NULL DEFAULT 0,
        attempt_token TEXT NOT NULL DEFAULT '')""",
    """CREATE TABLE IF NOT EXISTS app_users (
        id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL,
        active INTEGER NOT NULL DEFAULT 1, created_at BIGINT NOT NULL,
        role TEXT NOT NULL DEFAULT 'usuario', last_login_at BIGINT, name TEXT NOT NULL DEFAULT '')""",
    """CREATE TABLE IF NOT EXISTS app_sessions (
        token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES app_users(id),
        csrf_token TEXT NOT NULL, expires_at BIGINT NOT NULL, created_at BIGINT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS user_identities (
        issuer TEXT NOT NULL, subject TEXT NOT NULL, user_id TEXT NOT NULL REFERENCES app_users(id),
        created_at BIGINT NOT NULL, PRIMARY KEY(issuer, subject), UNIQUE(issuer, user_id))""",
    """CREATE TABLE IF NOT EXISTS oidc_logins (
        state_hash TEXT PRIMARY KEY, browser_hash TEXT NOT NULL, code_verifier TEXT NOT NULL,
        nonce TEXT NOT NULL, destination TEXT NOT NULL, expires_at BIGINT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS login_failures (
        account_key TEXT PRIMARY KEY, failures INTEGER NOT NULL, window_started BIGINT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS ledger_events (
        event_id TEXT PRIMARY KEY, activator TEXT NOT NULL, payment_key TEXT NOT NULL,
        status TEXT NOT NULL, occurred_at TEXT NOT NULL, source_path TEXT NOT NULL,
        evidence TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS ledger_receipts (
        id TEXT PRIMARY KEY, activator TEXT NOT NULL, payment_key TEXT NOT NULL,
        status TEXT NOT NULL, identity_number TEXT NOT NULL DEFAULT '',
        customer TEXT NOT NULL DEFAULT '', payment_date TEXT NOT NULL DEFAULT '',
        amount TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
        method TEXT NOT NULL DEFAULT '', receipt_number TEXT NOT NULL DEFAULT '',
        sent_at TEXT NOT NULL DEFAULT '', last_event_at TEXT NOT NULL DEFAULT '',
        possible_duplicate INTEGER NOT NULL DEFAULT 0, duplicate_of TEXT NOT NULL DEFAULT '',
        source_environment TEXT NOT NULL DEFAULT 'no_documentado',
        confirmation_source TEXT NOT NULL DEFAULT '',
        UNIQUE(activator, payment_key))""",
    """CREATE TABLE IF NOT EXISTS ledger_sources (
        source_path TEXT PRIMARY KEY, byte_offset BIGINT NOT NULL,
        prefix_hash TEXT NOT NULL, updated_at BIGINT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS ledger_import_errors (
        id TEXT PRIMARY KEY, source_path TEXT NOT NULL, error TEXT NOT NULL)""",
    # Módulo de pagos Alegra: catálogos, filas por subir, pagos registrados y trazabilidad.
    """CREATE TABLE IF NOT EXISTS alegra_catalogo (
        company TEXT NOT NULL, kind TEXT NOT NULL, external_id TEXT NOT NULL, name TEXT NOT NULL,
        source TEXT NOT NULL DEFAULT 'hoja', created_by TEXT NOT NULL DEFAULT '', created_at BIGINT NOT NULL,
        PRIMARY KEY(company, kind, external_id))""",
    """CREATE TABLE IF NOT EXISTS alegra_borradores (
        id TEXT PRIMARY KEY, company TEXT NOT NULL, position BIGINT NOT NULL, data TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'borrador', error TEXT NOT NULL DEFAULT '', attempt TEXT NOT NULL DEFAULT '',
        contact_id TEXT NOT NULL DEFAULT '', created_by TEXT NOT NULL, created_at BIGINT NOT NULL,
        updated_by TEXT NOT NULL, updated_at BIGINT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS alegra_registros (
        id TEXT PRIMARY KEY, company TEXT NOT NULL, draft_id TEXT NOT NULL UNIQUE,
        alegra_payment_id TEXT NOT NULL DEFAULT '', alegra_contact_id TEXT NOT NULL DEFAULT '',
        contact_created INTEGER NOT NULL DEFAULT 0, kind TEXT NOT NULL, amount TEXT NOT NULL,
        payment_date TEXT NOT NULL, data TEXT NOT NULL, request TEXT NOT NULL, response TEXT NOT NULL,
        simulated INTEGER NOT NULL DEFAULT 0, created_by TEXT NOT NULL, created_at BIGINT NOT NULL,
        sent_by TEXT NOT NULL, sent_at BIGINT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS alegra_auditoria (
        id TEXT PRIMARY KEY, company TEXT NOT NULL, occurred_at BIGINT NOT NULL, user_email TEXT NOT NULL,
        action TEXT NOT NULL, reference TEXT NOT NULL DEFAULT '', detail TEXT NOT NULL DEFAULT '')""",
    """CREATE TABLE IF NOT EXISTS alegra_envios (
        company TEXT PRIMARY KEY, token TEXT NOT NULL DEFAULT '', locked_until BIGINT NOT NULL DEFAULT 0)""",
    "CREATE INDEX IF NOT EXISTS alegra_borrador_idx ON alegra_borradores(company, position)",
    "CREATE INDEX IF NOT EXISTS alegra_registro_idx ON alegra_registros(company, payment_date)",
    "CREATE INDEX IF NOT EXISTS alegra_auditoria_idx ON alegra_auditoria(company, occurred_at)",
    "CREATE INDEX IF NOT EXISTS receipt_date_idx ON ledger_receipts(payment_date, id)",
    "CREATE INDEX IF NOT EXISTS receipt_key_idx ON ledger_events(activator, payment_key)",
    "CREATE INDEX IF NOT EXISTS receipt_match_idx ON ledger_receipts(identity_number, payment_date, amount)",
)

# Columns added after the first release: CREATE TABLE IF NOT EXISTS does not add them
# to tables that already exist, so initialize() adds the missing ones.
ADDED_COLUMNS = (
    ("app_users", "role", "TEXT NOT NULL DEFAULT 'usuario'"),
    ("app_users", "last_login_at", "BIGINT"),
    ("app_users", "name", "TEXT NOT NULL DEFAULT ''"),
    ("app_users", "companies", "TEXT NOT NULL DEFAULT '*'"),
)

# Run after the columns exist. The former "usuario" role keeps every permission it had:
# it becomes "contabilidad" (enter and send payments in every company).
MIGRATIONS = (
    "UPDATE app_users SET role='contabilidad' WHERE role='usuario'",
)


class DatabaseUnavailable(RuntimeError):
    pass


class Connection:
    def __init__(self, raw: Any, postgres: bool):
        self.raw, self.postgres = raw, postgres

    def execute(self, sql: str, params=()):
        return self.raw.execute(sql.replace("?", "%s") if self.postgres else sql, params)


class Database:
    def __init__(self, url: str):
        if not url:
            raise ValueError("Configure SIESA_DATABASE_URL")
        self.url = url
        self.postgres = url.startswith(("postgres://", "postgresql://"))
        if not self.postgres and not url.startswith("sqlite:///"):
            raise ValueError("Base de datos no compatible")

    @classmethod
    def from_env(cls):
        url = os.getenv("SIESA_DATABASE_URL", "")
        if os.getenv("SIESA_ENV", "qa").lower() in {"prod", "production"} and url.startswith("sqlite:"):
            raise ValueError("Produccion requiere PostgreSQL")
        return cls(url)

    @contextmanager
    def transaction(self):
        try:
            if self.postgres:
                import psycopg
                from psycopg.rows import dict_row
                raw = psycopg.connect(self.url, connect_timeout=5, row_factory=dict_row)
            else:
                path = Path(self.url.removeprefix("sqlite:///"))
                path.parent.mkdir(parents=True, exist_ok=True)
                raw = sqlite3.connect(path, timeout=15)
                raw.row_factory = sqlite3.Row
                raw.execute("PRAGMA foreign_keys=ON")
        except Exception as error:
            raise DatabaseUnavailable("La base de datos no esta disponible") from error
        try:
            yield Connection(raw, self.postgres)
            raw.commit()
        except Exception as error:
            raw.rollback()
            raise DatabaseUnavailable("No se pudo completar la operacion de base de datos") from error
        except BaseException:
            raw.rollback()
            raise
        finally:
            raw.close()

    def initialize(self):
        with self.transaction() as conn:
            for sql in SCHEMA:
                conn.execute(sql)
            for table, column, definition in ADDED_COLUMNS:
                if self.postgres:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {definition}")
                elif column not in {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
            for sql in MIGRATIONS:
                conn.execute(sql)

    def ping(self):
        with self.transaction() as conn:
            return conn.execute("SELECT 1").fetchone() is not None
