"""PostgreSQL + Psycopg 3 JSONB persistence layer and SQLite -> Postgres migrator."""
from __future__ import annotations

import os
import sqlite3
from typing import Any

PG_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    domain TEXT NOT NULL,
    stage TEXT NOT NULL,
    payload_json JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_conversations (
    project_id TEXT PRIMARY KEY,
    messages_json JSONB NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_builds (
    id TEXT PRIMARY KEY,
    linked_project_id TEXT,
    title TEXT NOT NULL,
    payload_json JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    role TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS project_members (
    project_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    role TEXT NOT NULL,
    added_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (project_id, user_id)
);

CREATE TABLE IF NOT EXISTS requirement_reviews (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    requirement_id TEXT NOT NULL,
    decision TEXT NOT NULL,
    reviewer TEXT NOT NULL,
    note TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS brief_versions (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    version_number INTEGER NOT NULL,
    clarity_score INTEGER NOT NULL,
    created_by TEXT NOT NULL,
    note TEXT NOT NULL,
    sections_json JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL
);
"""


def get_postgres_url() -> str:
    return (os.getenv('DATABASE_URL') or '').strip()


def connect_postgres():
    url = get_postgres_url()
    if not url:
        raise RuntimeError('DATABASE_URL is not configured.')
    try:
        import psycopg
        from psycopg.rows import dict_row
    except ImportError as exc:
        raise RuntimeError('psycopg (v3) is not installed. Run: pip install "psycopg[binary]"') from exc
    return psycopg.connect(url, row_factory=dict_row)


def init_postgres_schema() -> None:
    with connect_postgres() as conn:
        with conn.cursor() as cur:
            cur.execute(PG_SCHEMA_SQL)
        conn.commit()


def migrate_sqlite_to_postgres(sqlite_path: str) -> dict[str, int]:
    """One-time idempotent migration of SQLite rows into PostgreSQL JSONB tables."""
    init_postgres_schema()
    src = sqlite3.connect(sqlite_path)
    src.row_factory = sqlite3.Row
    migrated: dict[str, int] = {}
    tables = (
        ('projects', ('id', 'title', 'domain', 'stage', 'payload_json', 'created_at', 'updated_at')),
        ('agent_conversations', ('project_id', 'messages_json', 'updated_at')),
        ('agent_builds', ('id', 'linked_project_id', 'title', 'payload_json', 'created_at', 'updated_at')),
        ('users', ('id', 'email', 'name', 'role', 'password_hash', 'created_at')),
        ('project_members', ('project_id', 'user_id', 'role', 'added_at')),
        ('requirement_reviews', ('id', 'project_id', 'requirement_id', 'decision', 'reviewer', 'note', 'created_at')),
        ('brief_versions', ('id', 'project_id', 'version_number', 'clarity_score', 'created_by', 'note', 'sections_json', 'created_at')),
    )
    try:
        with connect_postgres() as pg:
            with pg.cursor() as cur:
                for table, cols in tables:
                    try:
                        rows = src.execute(f'SELECT {", ".join(cols)} FROM {table}').fetchall()
                    except sqlite3.OperationalError:
                        migrated[table] = 0
                        continue
                    placeholders = ', '.join(['%s'] * len(cols))
                    col_list = ', '.join(cols)
                    sql = f'INSERT INTO {table} ({col_list}) VALUES ({placeholders}) ON CONFLICT DO NOTHING'
                    for row in rows:
                        cur.execute(sql, tuple(row[c] for c in cols))
                    migrated[table] = len(rows)
            pg.commit()
    finally:
        src.close()
    return migrated
