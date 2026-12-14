import atexit
from contextlib import contextmanager
from pathlib import Path
import os
from time import perf_counter
from .latency import increment, record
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


def is_production_env() -> bool:
    return os.getenv('ENVIRONMENT', '').strip().lower() == 'production'


def _is_explicit_test_sqlite_override() -> bool:
    """True only when an isolated test explicitly pins a SQLite path via BRIEFMIND_DB_PATH or DB_PATH."""
    if os.getenv('BRIEFMIND_DB_PATH'):
        return True
    return str(DB_PATH) != str(os.getenv('SQLITE_DB_PATH', str(DEFAULT_DB_PATH)))


def get_database_url() -> str:
    """Return configured PostgreSQL / Supabase DATABASE_URL when valid and not overridden by a test DB_PATH."""
    # Explicit SQLite override used for isolated tests and local tooling.
    if _is_explicit_test_sqlite_override():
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
    return _prefer_supabase_transaction_pooler(f'{scheme}://{userinfo}@{hostpart}{tail}')


def _prefer_supabase_transaction_pooler(url: str) -> str:
    """Use Supabase's transaction pooler (6543) instead of the session pooler (5432).

    Session mode pins one Postgres client per open connection and is capped at the
    pooler's pool_size (15 on small plans). A Render deploy overlap (old + new
    instance), a local dev server and the worker can exhaust it, which crashes
    startup with EMAXCONNSESSION and makes sign-in wait on pool timeouts.
    BriefMind keeps no session state (no advisory locks, LISTEN or SET) and
    disables prepared statements, so transaction mode is safe.
    Opt out with BRIEFMIND_SUPABASE_SESSION_POOLER=1.
    """
    if os.getenv('BRIEFMIND_SUPABASE_SESSION_POOLER', '').strip().lower() in ('1', 'true', 'yes'):
        return url
    if '://' not in url:
        return url
    scheme, rest = url.split('://', 1)
    slash_idx = rest.find('/')
    authority = rest[:slash_idx] if slash_idx != -1 else rest
    tail = rest[slash_idx:] if slash_idx != -1 else ''
    userinfo, sep, hostport = authority.rpartition('@')
    host, _, port = hostport.partition(':')
    if host.endswith('.pooler.supabase.com') and port == '5432':
        return f'{scheme}://{userinfo}{sep}{host}:6543{tail}'
    return url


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
        self._closed = False

    def execute(self, sql: str, params: Iterable[Any] | None = None) -> _PostgresCursorAdapter:
        if self._closed:
            raise RuntimeError('Connection is closed')
        if self._conn is None:
            started = perf_counter()
            self._conn = self._pool.getconn()
            record('db_checkout', started)
        started = perf_counter()
        pg_sql = _convert_qmark_to_pyformat(sql)
        cur = self._conn.cursor()
        if params is None:
            cur.execute(pg_sql)
        else:
            cur.execute(pg_sql, tuple(params))
        record('db_execute', started)
        increment('db_queries')
        return _PostgresCursorAdapter(cur)

    def commit(self) -> None:
        if self._conn is not None:
            self._conn.commit()

    def rollback(self) -> None:
        if self._conn is not None:
            self._conn.rollback()

    def release_read(self):
        if self._pool is not None and self._conn is not None:
            conn, self._conn = self._conn, None
            try:
                if not conn.closed:
                    conn.rollback()
            except Exception:
                conn.close()
            finally:
                self._pool.putconn(conn)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._pool is not None:
            self.release_read()
            return
        try:
            self._conn.close()
        except Exception:
            pass


def _pool_bounds() -> tuple[int, int]:
    max_size = max(1, int(os.getenv('BRIEFMIND_DB_POOL_MAX', '5')))
    min_size = max(0, min(max_size, int(os.getenv('BRIEFMIND_DB_POOL_MIN', '1'))))
    return min_size, max_size


def _create_pg_pool(pg_pool_mod: Any, clean_url: str) -> Any:
    min_size, max_size = _pool_bounds()
    return pg_pool_mod.ThreadedConnectionPool(
        minconn=min_size,
        maxconn=max_size,
        dsn=clean_url,
        connect_timeout=10,
        keepalives=1,
        keepalives_idle=30,
        keepalives_interval=10,
        keepalives_count=5,
    )


def release_read(db):
    # Only at explicit read boundaries or immediately after a commit.
    if isinstance(db, PostgresConnectionAdapter):
        db.release_read()


def close_pool():
    global _PG_POOL, _PG_POOL_URL
    with _PG_POOL_LOCK:
        pool, _PG_POOL, _PG_POOL_URL = _PG_POOL, None, ''
    if pool is not None:
        try:
            (pool.close if hasattr(pool, 'close') else pool.closeall)()
        except Exception:
            pass


atexit.register(close_pool)


def _connect_postgres(url: str) -> PostgresConnectionAdapter:
    global _PG_POOL, _PG_POOL_URL
    clean_url = _normalize_postgres_url(url)
    min_size, max_size = _pool_bounds()
    try:
        import psycopg  # type: ignore[import-not-found]
        try:
            from psycopg_pool import ConnectionPool
        except ImportError:
            return PostgresConnectionAdapter(
                psycopg.connect(
                    clean_url,
                    connect_timeout=10,
                    prepare_threshold=None,
                    keepalives=1,
                    keepalives_idle=30,
                    keepalives_interval=10,
                    keepalives_count=5,
                )
            )
        with _PG_POOL_LOCK:
            if _PG_POOL is None or _PG_POOL_URL != clean_url:
                previous = _PG_POOL
                _PG_POOL = ConnectionPool(
                    conninfo=clean_url,
                    min_size=min_size,
                    max_size=max_size,
                    kwargs={'connect_timeout': 10, 'prepare_threshold': None,
                            'keepalives': 1, 'keepalives_idle': 30, 'keepalives_interval': 10,
                            'keepalives_count': 5},
                    timeout=float(os.getenv('BRIEFMIND_DB_POOL_TIMEOUT', '15')),
                    # Return idle server connections quickly so deploy overlaps and
                    # other processes sharing the Supabase pooler are not starved.
                    max_idle=float(os.getenv('BRIEFMIND_DB_POOL_MAX_IDLE', '60')),
                    max_lifetime=1800,
                    check=ConnectionPool.check_connection,
                    open=True,
                )
                _PG_POOL_URL = clean_url
                if previous is not None:
                    previous.close()
            pool = _PG_POOL
        # Never block other borrowers while waiting for a free connection.
        return PostgresConnectionAdapter(None, pool=pool)
    except ImportError:
        pass
    try:
        import psycopg2  # type: ignore[import-not-found]
        from psycopg2 import pool as pg_pool  # type: ignore[import-not-found]

        with _PG_POOL_LOCK:
            if _PG_POOL is None or _PG_POOL_URL != clean_url:
                _PG_POOL = _create_pg_pool(pg_pool, clean_url)
                _PG_POOL_URL = clean_url

            last_exc: Exception | None = None
            for attempt in range(4):
                try:
                    raw_conn = _PG_POOL.getconn()
                except Exception as exc:
                    last_exc = exc
                    # Rebuild pool if exhausted or corrupted
                    try:
                        _PG_POOL.closeall()
                    except Exception:
                        pass
                    _PG_POOL = _create_pg_pool(pg_pool, clean_url)
                    _PG_POOL_URL = clean_url
                    continue

                # Discard stale idle connections closed by Supabase pooler and keep probing
                try:
                    if getattr(raw_conn, 'closed', 0) != 0:
                        raise RuntimeError('closed')
                    with raw_conn.cursor() as probe_cur:
                        probe_cur.execute('SELECT 1')
                    raw_conn.rollback()
                    return PostgresConnectionAdapter(raw_conn, pool=_PG_POOL)
                except Exception as exc:
                    last_exc = exc
                    try:
                        _PG_POOL.putconn(raw_conn, close=True)
                    except Exception:
                        try:
                            raw_conn.close()
                        except Exception:
                            pass
                    if attempt >= 2:
                        try:
                            _PG_POOL.closeall()
                        except Exception:
                            pass
                        _PG_POOL = _create_pg_pool(pg_pool, clean_url)
                        _PG_POOL_URL = clean_url

            # Final direct connection fallback if pool attempts failed
            try:
                direct_conn = psycopg2.connect(
                    dsn=clean_url,
                    connect_timeout=10,
                    keepalives=1,
                    keepalives_idle=30,
                    keepalives_interval=10,
                    keepalives_count=5,
                )
                return PostgresConnectionAdapter(direct_conn, pool=None)
            except Exception:
                if last_exc is not None:
                    raise last_exc
                raise
    except ImportError as exc:
        raise RuntimeError(
            'PostgreSQL driver not installed. Run: pip install "psycopg[binary]"'
        ) from exc


def get_active_db_backend() -> str:
    return 'postgresql' if get_database_url() else 'sqlite'


def enforce_production_database_config() -> None:
    """Fail closed in production instead of silently falling back to ephemeral local SQLite."""
    if is_production_env() and not get_database_url() and not _is_explicit_test_sqlite_override():
        raise RuntimeError(
            'DATABASE_URL must be configured with a valid PostgreSQL connection string in production; '
            'SQLite fallback is disabled.'
        )


def get_connection() -> Any:
    pg_url = get_database_url()
    if pg_url:
        return _connect_postgres(pg_url)
    enforce_production_database_config()
    conn = sqlite3.connect(get_db_path(), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def check_database_readiness() -> dict[str, Any]:
    """Execute a lightweight SELECT 1 readiness check and return sanitized pool & latency telemetry."""
    enforce_production_database_config()
    pg_url = get_database_url()
    backend = 'postgresql' if pg_url else 'sqlite'
    min_size, max_size = _pool_bounds()
    normalized = _normalize_postgres_url(pg_url) if pg_url else ''
    started = perf_counter()
    with db_session() as conn:
        row = conn.execute('SELECT 1 AS ok').fetchone()
        if not row or int(row['ok']) != 1:
            raise RuntimeError('Database readiness query returned an unexpected result.')
    latency_ms = round((perf_counter() - started) * 1000, 1)
    return {
        'status': 'ok',
        'backend': backend,
        'latency_ms': latency_ms,
        'pool_min': min_size if backend == 'postgresql' else None,
        'pool_max': max_size if backend == 'postgresql' else None,
        'transaction_pooler': bool(':6543/' in normalized) if backend == 'postgresql' else False,
    }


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
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS terminal_sessions (
                session_id TEXT PRIMARY KEY,
                build_id TEXT NOT NULL,
                owner_id TEXT NOT NULL,
                runtime_kind TEXT NOT NULL,
                sandbox_id TEXT,
                pid INTEGER,
                cwd TEXT NOT NULL,
                status TEXT NOT NULL,
                revision_hash TEXT,
                lease_owner TEXT,
                lease_expires_at TEXT,
                detached_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                metadata_json TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS workspace_launch_prefs (
                build_id TEXT PRIMARY KEY,
                revision_hash TEXT NOT NULL,
                candidate_id TEXT NOT NULL,
                updated_by TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS requirement_traceability (
                project_id TEXT NOT NULL,
                build_id TEXT NOT NULL,
                requirement_id TEXT NOT NULL,
                requirement_code TEXT NOT NULL,
                topic_key TEXT,
                acceptance_criteria_json TEXT NOT NULL,
                linked_files_json TEXT NOT NULL,
                test_cases_json TEXT NOT NULL,
                verification_status TEXT NOT NULL,
                evidence_json TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (project_id, build_id, requirement_id)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS verification_runs (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                build_id TEXT,
                revision_hash TEXT,
                runtime_mode TEXT,
                sandbox_id TEXT,
                status TEXT NOT NULL,
                requirement_coverage_pct REAL NOT NULL,
                passed_count INTEGER NOT NULL,
                failed_count INTEGER NOT NULL,
                pending_count INTEGER NOT NULL,
                deferred_count INTEGER NOT NULL,
                report_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute('CREATE INDEX IF NOT EXISTS idx_reviews_project_time ON requirement_reviews(project_id, created_at DESC)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_traceability_project_build ON requirement_traceability(project_id, build_id)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_verification_runs_project_time ON verification_runs(project_id, created_at DESC)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_agent_builds_linked_project ON agent_builds(linked_project_id)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_agent_tasks_project_updated ON agent_tasks(project_id, updated_at DESC)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_agent_tasks_status_mode ON agent_tasks(status, mode)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_project_members_user_id ON project_members(user_id)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_artifacts_project_created ON artifacts(project_id, created_at DESC)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_snapshots_build_created ON workspace_snapshots(build_id, created_at DESC)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_brief_versions_project_num ON brief_versions(project_id, version_number DESC)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_terminal_sessions_build_owner ON terminal_sessions(build_id, owner_id)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_terminal_sessions_status ON terminal_sessions(status, detached_at)')
        conn.commit()
    _INITIALIZED_DATABASES.add(get_database_url() or get_db_path())


def ensure_db_initialized() -> None:
    target = get_database_url() or get_db_path()
    if target in _INITIALIZED_DATABASES:
        return
    with _SCHEMA_INIT_LOCK:
        if target not in _INITIALIZED_DATABASES:
            init_db()
