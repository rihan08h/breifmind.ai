from contextlib import contextmanager
from pathlib import Path
import os
import sqlite3
import threading
from typing import Any, Iterable, Sequence
from urllib.parse import quote
from dotenv import load_dotenv

BACKEND_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(BACKEND_ROOT / '.env', override=False)

DEFAULT_DB_PATH = BACKEND_ROOT / 'briefmind.db'
DB_PATH = os.getenv('SQLITE_DB_PATH', str(DEFAULT_DB_PATH))


def get_db_path() -> str:
    configured_sqlite_path = os.getenv('SQLITE_DB_PATH', str(DEFAULT_DB_PATH))
    if str(DB_PATH) != configured_sqlite_path:
        return str(DB_PATH)
    return (
        os.getenv('BRIEFMIND_DB_PATH')
        or configured_sqlite_path
        or str(DB_PATH)
    )


def get_database_url() -> str:
    """Return configured PostgreSQL / Supabase DATABASE_URL when valid and not overridden by a test DB_PATH."""
    # BRIEFMIND_DB_PATH is an explicit SQLite override used for isolated tests and local tooling.
    if os.getenv('BRIEFMIND_DB_PATH'):
        return ''
    # If unit tests explicitly override DB_PATH away from the default file, stay on SQLite for test isolation.
    if str(DB_PATH) != str(os.getenv('SQLITE_DB_PATH', str(DEFAULT_DB_PATH))):
        return ''
    url = (os.getenv('DATABASE_URL') or '').strip()
    if not url or not url.startswith(('postgresql://', 'postgres://')):
        return ''
    if '[YOUR-DATABASE-PASSWORD]' in url or '[YOUR-PASSWORD]' in url:
        return ''
    if 'sslmode=' not in url and 'supabase.com' in url:
        sep = '&' if '?' in url else '?'
        url = f'{url}{sep}sslmode=require'
    return url


def _convert_qmark_to_pyformat(sql: str) -> str:
    """Convert SQLite `?` bind placeholders to PostgreSQL `%s` without touching string literals."""
    out: list[str] = []
    in_single = False
    in_double = False
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'" and not in_double:
            in_single = not in_single
            out.append(ch)
        elif ch == '"' and not in_single:
            in_double = not in_double
            out.append(ch)
        elif ch == '?' and not in_single and not in_double:
            out.append('%s')
        elif ch == '%' and not in_single and not in_double:
            out.append('%%')
        else:
            out.append(ch)
        i += 1
    return ''.join(out)


class _HybridRow(dict):
    """Row supporting both dict-style `row['col']` and tuple-style `row[0]` access like sqlite3.Row."""

    def __init__(self, columns: Sequence[str], values: Sequence[Any]):
        super().__init__(zip(columns, values))
        self._values = tuple(values)

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, int):
            return self._values[key]
        return super().__getitem__(key)


class _PostgresCursorAdapter:
    def __init__(self, cur: Any):
        self._cur = cur

    @property
    def rowcount(self) -> int:
        return int(getattr(self._cur, 'rowcount', 0) or 0)

    def _wrap(self, row: Any) -> Any:
        if row is None:
            return None
        if isinstance(row, dict):
            return _HybridRow(list(row.keys()), list(row.values()))
        cols = [d[0] for d in (self._cur.description or [])]
        return _HybridRow(cols, row)

    def fetchone(self) -> Any:
        return self._wrap(self._cur.fetchone())

    def fetchall(self) -> list[Any]:
        return [self._wrap(r) for r in self._cur.fetchall()]


def _normalize_postgres_url(url: str) -> str:
    """Safely percent-encode special characters (like `@`, `#`, `/`) in the password portion of DATABASE_URL."""
    if '://' not in url:
        return url
    scheme, rest = url.split('://', 1)
    if '@' not in rest:
        return url
    # Split on the LAST `@` before any `/` path so passwords containing `@` parse cleanly
    slash_idx = rest.find('/')
    authority = rest[:slash_idx] if slash_idx != -1 else rest
    tail = rest[slash_idx:] if slash_idx != -1 else ''
    if '@' not in authority:
        return url
    userinfo, hostpart = authority.rsplit('@', 1)
    if ':' in userinfo:
        user, password = userinfo.split(':', 1)
        if '%' not in password:
            password = quote(password, safe='')
        userinfo = f'{user}:{password}'
    return f'{scheme}://{userinfo}@{hostpart}{tail}'


_PG_POOL: Any = None
_PG_POOL_URL: str = ''
_PG_POOL_LOCK = threading.Lock()
_SCHEMA_INIT_LOCK = threading.Lock()
_INITIALIZED_DATABASES: set[str] = set()


class PostgresConnectionAdapter:
    """Drop-in sqlite3.Connection-compatible wrapper backed by Supabase / PostgreSQL."""

    def __init__(self, raw_conn: Any, pool: Any = None):
        self._conn = raw_conn
        self._pool = pool

    def execute(self, sql: str, params: Iterable[Any] | None = None) -> _PostgresCursorAdapter:
        pg_sql = _convert_qmark_to_pyformat(sql)
        cur = self._conn.cursor()
        if params is None:
            cur.execute(pg_sql)
        else:
            cur.execute(pg_sql, tuple(params))
        return _PostgresCursorAdapter(cur)

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        if self._pool is not None:
            try:
                if getattr(self._conn, 'closed', 0) == 0:
                    self._conn.rollback()
                    self._pool.putconn(self._conn)
                    return
            except Exception:
                pass
        try:
            self._conn.close()
        except Exception:
            pass


def _connect_postgres(url: str) -> PostgresConnectionAdapter:
    global _PG_POOL, _PG_POOL_URL
    clean_url = _normalize_postgres_url(url)
    try:
        import psycopg  # type: ignore[import-not-found]
        return PostgresConnectionAdapter(psycopg.connect(clean_url, connect_timeout=8))
    except ImportError:
        pass
    try:
        import psycopg2  # type: ignore[import-not-found]
        from psycopg2 import pool as pg_pool  # type: ignore[import-not-found]

        with _PG_POOL_LOCK:
            if _PG_POOL is None or _PG_POOL_URL != clean_url:
                _PG_POOL = pg_pool.ThreadedConnectionPool(
                    minconn=1,
                    maxconn=10,
                    dsn=clean_url,
                    connect_timeout=8,
                )
                _PG_POOL_URL = clean_url
            raw_conn = _PG_POOL.getconn()
            # Discard stale idle connections closed by Supabase pooler and reconnect cleanly
            try:
                if getattr(raw_conn, 'closed', 0) != 0:
                    raise RuntimeError('closed')
                with raw_conn.cursor() as probe_cur:
                    probe_cur.execute('SELECT 1')
            except Exception:
                try:
                    _PG_POOL.putconn(raw_conn, close=True)
                except Exception:
                    pass
                raw_conn = _PG_POOL.getconn()
        return PostgresConnectionAdapter(raw_conn, pool=_PG_POOL)
    except ImportError as exc:
        raise RuntimeError(
            'PostgreSQL driver not installed. Run: pip install "psycopg[binary]"'
        ) from exc


def get_active_db_backend() -> str:
    return 'postgresql' if get_database_url() else 'sqlite'


def get_connection() -> Any:
    pg_url = get_database_url()
    if pg_url:
        return _connect_postgres(pg_url)
    conn = sqlite3.connect(get_db_path(), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


@contextmanager
def db_session():
    conn = get_connection()
    try:
        yield conn
    finally:
        conn.close()


def init_db() -> None:
    with db_session() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                domain TEXT NOT NULL,
                stage TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS agent_conversations (
                project_id TEXT PRIMARY KEY,
                messages_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS agent_builds (
                id TEXT PRIMARY KEY,
                linked_project_id TEXT,
                title TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                email TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                role TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS auth_sessions (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                refresh_token_hash TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                revoked_at TEXT,
                rotated_at TEXT
            )
            """
        )
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_auth_sessions_user_id ON auth_sessions(user_id)'
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS terminal_tickets (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                build_id TEXT NOT NULL,
                session_id TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                used_at TEXT,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS project_members (
                project_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                role TEXT NOT NULL,
                added_at TEXT NOT NULL,
                PRIMARY KEY (project_id, user_id)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS requirement_reviews (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                requirement_id TEXT NOT NULL,
                decision TEXT NOT NULL,
                reviewer TEXT NOT NULL,
                note TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS brief_versions (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                version_number INTEGER NOT NULL,
                clarity_score INTEGER NOT NULL,
                created_by TEXT NOT NULL,
                note TEXT NOT NULL,
                sections_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS agent_tasks (
                id TEXT PRIMARY KEY,
                project_id TEXT,
                build_id TEXT,
                title TEXT NOT NULL,
                mode TEXT NOT NULL,
                model_preference TEXT NOT NULL,
                status TEXT NOT NULL,
                plan_artifact_id TEXT,
                idempotency_key TEXT,
                payload_json TEXT NOT NULL,
                created_by TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        try:
            conn.execute('ALTER TABLE agent_tasks ADD COLUMN idempotency_key TEXT')
            conn.commit()
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
        conn.execute(
            'CREATE UNIQUE INDEX IF NOT EXISTS idx_agent_tasks_idempotency_key '
            'ON agent_tasks(idempotency_key) WHERE idempotency_key IS NOT NULL'
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS artifacts (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                task_id TEXT,
                kind TEXT NOT NULL,
                title TEXT NOT NULL,
                version INTEGER NOT NULL,
                content_json TEXT NOT NULL,
                created_by TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS workspace_snapshots (
                id TEXT PRIMARY KEY,
                build_id TEXT NOT NULL,
                label TEXT NOT NULL,
                files_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS workspace_files (
                build_id TEXT NOT NULL,
                file_path TEXT NOT NULL,
                content_base64 TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (build_id, file_path)
            )
            """
        )
        conn.commit()
    _INITIALIZED_DATABASES.add(get_database_url() or get_db_path())


def ensure_db_initialized() -> None:
    target = get_database_url() or get_db_path()
    if target in _INITIALIZED_DATABASES:
        return
    with _SCHEMA_INIT_LOCK:
        if target not in _INITIALIZED_DATABASES:
            init_db()
