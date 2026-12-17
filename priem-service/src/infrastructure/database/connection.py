from __future__ import annotations

import asyncio
import json
import logging
import os
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Iterable, Iterator

from domain.models import DailySnapshot, DirectionSource, HistoricalBaseline

logger = logging.getLogger(__name__)


SCHEMA = os.getenv("STATS_DB_SCHEMA", "stats")
_SCHEMA_BOOTSTRAP_LOCK = threading.Lock()
_SCHEMA_BOOTSTRAPPED: set[tuple[str, str]] = set()
_POSTGRES_RUNTIME_LOCK = threading.Lock()
_POSTGRES_RUNTIMES: dict[str, "_PostgresRuntime"] = {}


def _database_path() -> Path:
    url = os.getenv("DATABASE_URL", "sqlite:///./priem-iptip.db")
    if url.startswith("sqlite:///"):
        return Path(url.removeprefix("sqlite:///"))
    if url.startswith("sqlite:"):
        return Path("./priem-iptip.db")
    return Path("./priem-iptip.db")


DATABASE_PATH = _database_path()


def _database_url() -> str:
    return os.getenv("DATABASE_URL", "sqlite:///./priem-iptip.db")


def _is_postgres_url(url: str | None = None) -> bool:
    value = url or _database_url()
    return value.startswith(("postgresql://", "postgresql+", "postgres://"))


def _asyncpg_dsn(url: str) -> str:
    if url.startswith("postgresql+") and "://" in url:
        return "postgresql://" + url.split("://", 1)[1]
    return url


def _connect() -> sqlite3.Connection:
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DATABASE_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _create_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS direction_sources (
            id TEXT PRIMARY KEY,
            payload_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            direction_source_id TEXT NOT NULL,
            snapshot_date TEXT NOT NULL,
            captured_at TEXT NOT NULL,
            payload_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS paid_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            direction_source_id TEXT NOT NULL,
            snapshot_date TEXT NOT NULL,
            captured_at TEXT NOT NULL,
            payload_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS historical_baselines (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            year INTEGER,
            snapshot_date TEXT,
            admission_type TEXT,
            direction_name TEXT,
            direction_source_id TEXT,
            metric_key TEXT,
            metric_value REAL,
            payload_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS action_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            payload_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS exports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            payload_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS site_updates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            detected_at TEXT NOT NULL,
            state_key TEXT,
            payload_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS bot_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            payload_json TEXT NOT NULL
        );
        """
    )
    columns = {
        str(row["name"]) for row in conn.execute("PRAGMA table_info(site_updates)")
    }
    if "state_key" not in columns:
        conn.execute("ALTER TABLE site_updates ADD COLUMN state_key TEXT")
    historical_columns = {
        str(row["name"])
        for row in conn.execute("PRAGMA table_info(historical_baselines)")
    }
    for name, sql_type in (
        ("year", "INTEGER"),
        ("snapshot_date", "TEXT"),
        ("admission_type", "TEXT"),
        ("direction_name", "TEXT"),
        ("direction_source_id", "TEXT"),
        ("metric_key", "TEXT"),
        ("metric_value", "REAL"),
    ):
        if name not in historical_columns:
            conn.execute(
                f"ALTER TABLE historical_baselines ADD COLUMN {name} {sql_type}"
            )
    conn.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS ux_site_updates_state_key
            ON site_updates(state_key)
            WHERE state_key IS NOT NULL
        """
    )
    conn.commit()


def _postgres_schema_statements() -> list[str]:
    return [
        """
        CREATE TABLE IF NOT EXISTS direction_sources (
            id TEXT PRIMARY KEY,
            payload_json TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS snapshots (
            id SERIAL PRIMARY KEY,
            direction_source_id TEXT NOT NULL,
            snapshot_date DATE NOT NULL,
            captured_at TIMESTAMPTZ NOT NULL,
            payload_json TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS paid_snapshots (
            id SERIAL PRIMARY KEY,
            direction_source_id TEXT NOT NULL,
            snapshot_date DATE NOT NULL,
            captured_at TIMESTAMPTZ NOT NULL,
            payload_json TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS historical_baselines (
            id SERIAL PRIMARY KEY,
            year INTEGER,
            snapshot_date DATE,
            admission_type TEXT,
            direction_name TEXT,
            direction_source_id TEXT,
            metric_key TEXT,
            metric_value DOUBLE PRECISION,
            payload_json TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS action_logs (
            id SERIAL PRIMARY KEY,
            payload_json TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS exports (
            id SERIAL PRIMARY KEY,
            payload_json TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS site_updates (
            id SERIAL PRIMARY KEY,
            detected_at TEXT NOT NULL,
            state_key TEXT,
            payload_json TEXT NOT NULL
        )
        """,
        """
        ALTER TABLE site_updates ADD COLUMN IF NOT EXISTS state_key TEXT
        """,
        """
        CREATE UNIQUE INDEX IF NOT EXISTS ux_site_updates_state_key
            ON site_updates(state_key)
            WHERE state_key IS NOT NULL
        """,
        """
        CREATE TABLE IF NOT EXISTS bot_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            payload_json TEXT NOT NULL
        )
        """,
    ]


def _rewrite_sql_for_postgres(sql: str) -> str:
    rewritten = sql.replace("INSERT OR REPLACE INTO", "INSERT INTO")
    if "INSERT INTO direction_sources" in rewritten and "ON CONFLICT" not in rewritten:
        rewritten += (
            " ON CONFLICT(id) DO UPDATE SET payload_json = EXCLUDED.payload_json"
        )
    return rewritten


def _translate_placeholders(sql: str) -> str:
    result: list[str] = []
    index = 1
    in_single_quote = False
    iterator = iter(range(len(sql)))
    for position in iterator:
        char = sql[position]
        if char == "'":
            result.append(char)
            if position + 1 < len(sql) and sql[position + 1] == "'":
                result.append(sql[position + 1])
                next(iterator, None)
            else:
                in_single_quote = not in_single_quote
            continue
        if char == "?" and not in_single_quote:
            result.append(f"${index}")
            index += 1
            continue
        result.append(char)
    return "".join(result)


class _PostgresCursor:
    def __init__(self, rows: Iterable[Any] | None = None, rowcount: int = -1) -> None:
        self._rows = list(rows or [])
        self.rowcount = rowcount

    def fetchall(self) -> list[Any]:
        return self._rows

    def fetchone(self) -> Any | None:
        return self._rows[0] if self._rows else None


class _PostgresRuntime:
    def __init__(self, url: str) -> None:
        try:
            import asyncpg
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError(
                "asyncpg is required when DATABASE_URL uses PostgreSQL"
            ) from exc

        self._asyncpg = asyncpg
        self._loop = asyncio.new_event_loop()
        self._loop_ready = threading.Event()
        self._thread = threading.Thread(
            target=self._run_loop, name="priem-iptip-postgres-loop", daemon=True
        )
        self._thread.start()
        self._loop_ready.wait()
        self._pool = self.run(self._create_pool(_asyncpg_dsn(url)))

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop_ready.set()
        self._loop.run_forever()

    async def _create_pool(self, dsn: str):
        bootstrap_conn = await self._asyncpg.connect(dsn)
        try:
            await bootstrap_conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{SCHEMA}"')
        finally:
            await bootstrap_conn.close()

        async def setup_connection(connection) -> None:
            await connection.execute(f'SET search_path TO "{SCHEMA}"')

        return await self._asyncpg.create_pool(
            dsn,
            min_size=int(os.getenv("DB_POOL_MIN_SIZE", "1")),
            max_size=int(os.getenv("DB_POOL_SIZE", "5")),
            max_inactive_connection_lifetime=float(
                os.getenv("DB_POOL_RECYCLE", "1800")
            ),
            setup=setup_connection,
        )

    async def _await_result(self, awaitable: Awaitable[Any]) -> Any:
        return await awaitable

    def run(self, awaitable: Awaitable[Any]):
        return asyncio.run_coroutine_threadsafe(
            self._await_result(awaitable), self._loop
        ).result()

    def acquire(self):
        return self.run(self._pool.acquire())

    def release(self, conn) -> None:
        self.run(self._pool.release(conn))


def _postgres_runtime(url: str) -> _PostgresRuntime:
    dsn = _asyncpg_dsn(url)
    with _POSTGRES_RUNTIME_LOCK:
        runtime = _POSTGRES_RUNTIMES.get(dsn)
        if runtime is None:
            runtime = _PostgresRuntime(url)
            _POSTGRES_RUNTIMES[dsn] = runtime
        return runtime


class _PostgresConnection:
    def __init__(self, url: str) -> None:
        self._runtime = _postgres_runtime(url)
        self._conn = self._runtime.acquire()
        self._transaction = self._conn.transaction()
        self._run(self._transaction.start())
        self._released = False

    def _run(self, coro):
        return self._runtime.run(coro)

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> _PostgresCursor:
        rewritten = _translate_placeholders(_rewrite_sql_for_postgres(sql.strip()))
        if rewritten.upper().startswith("SELECT"):
            rows = self._run(self._conn.fetch(rewritten, *params))
            return _PostgresCursor(rows)
        status = self._run(self._conn.execute(rewritten, *params))
        rowcount = _rowcount_from_status(status)
        return _PostgresCursor(rowcount=rowcount)

    def executescript(self, script: str) -> None:
        for statement in script.split(";"):
            sql = statement.strip()
            if not sql or "sqlite_sequence" in sql:
                continue
            self.execute(sql)

    def commit(self) -> None:
        """Фиксирует изменения транзакции."""
        self._run(self._transaction.commit())

    def rollback(self) -> None:
        """Откатывает изменения транзакции."""
        self._run(self._transaction.rollback())

    def close(self) -> None:
        if not self._released:
            self._runtime.release(self._conn)
            self._released = True


def _rowcount_from_status(status: str) -> int:
    try:
        return int(status.rsplit(" ", 1)[-1])
    except (ValueError, IndexError):
        return -1


def _connect_postgres() -> _PostgresConnection:
    return _PostgresConnection(_database_url())


def _create_postgres_schema(conn: _PostgresConnection) -> None:
    for statement in _postgres_schema_statements():
        conn.execute(statement)


def _schema_bootstrap_key(postgres: bool) -> tuple[str, str]:
    if postgres:
        return ("postgresql", _asyncpg_dsn(_database_url()))
    return ("sqlite", str(_database_path().resolve()))


def _schema_bootstrap_required(postgres: bool) -> bool:
    key = _schema_bootstrap_key(postgres)
    with _SCHEMA_BOOTSTRAP_LOCK:
        return key not in _SCHEMA_BOOTSTRAPPED


def _mark_schema_bootstrapped(postgres: bool) -> None:
    key = _schema_bootstrap_key(postgres)
    with _SCHEMA_BOOTSTRAP_LOCK:
        _SCHEMA_BOOTSTRAPPED.add(key)


def _clear_schema_bootstrap_cache() -> None:
    with _SCHEMA_BOOTSTRAP_LOCK:
        _SCHEMA_BOOTSTRAPPED.clear()


def _is_closed_connection_error(exc: Exception) -> bool:
    message = str(exc).lower()
    return (
        "connection was closed" in message
        or "underlying connection is closed" in message
    )


def _safe_rollback(conn: sqlite3.Connection | _PostgresConnection) -> None:
    try:
        conn.rollback()
    except Exception as exc:
        logger.warning("database rollback skipped: %s", exc)


def _safe_close(conn: sqlite3.Connection | _PostgresConnection) -> None:
    try:
        conn.close()
    except Exception as exc:
        logger.warning("database connection close skipped: %s", exc)


@contextmanager
def session_scope() -> Iterator[sqlite3.Connection | _PostgresConnection]:
    """Открывает транзакционную область базы данных."""
    postgres = _is_postgres_url()
    attempts = 2 if postgres else 1
    needs_schema_bootstrap = not postgres and _schema_bootstrap_required(postgres)
    for attempt in range(attempts):
        if postgres:
            conn = _connect_postgres()
            create_schema = _create_postgres_schema
        else:
            conn = _connect()
            create_schema = _create_schema
        try:
            if needs_schema_bootstrap:
                create_schema(conn)  # type: ignore[arg-type]
        except Exception as exc:
            _safe_rollback(conn)
            _safe_close(conn)
            if postgres and attempt + 1 < attempts and _is_closed_connection_error(exc):
                logger.warning(
                    "database connection closed while creating schema, retrying"
                )
                continue
            raise
        break
    else:  # pragma: no cover
        raise RuntimeError("database connection was not opened")

    try:
        yield conn
        conn.commit()
        if needs_schema_bootstrap:
            _mark_schema_bootstrapped(postgres)
    except Exception:
        _safe_rollback(conn)
        raise
    finally:
        _safe_close(conn)


@dataclass(slots=True)
class InMemoryDatabase:
    direction_sources: dict[str, DirectionSource] = field(default_factory=dict)
    snapshots: list[DailySnapshot] = field(default_factory=list)
    historical_baselines: list[HistoricalBaseline] = field(default_factory=list)
    action_logs: list[dict[str, Any]] = field(default_factory=list)
    exports: list[dict[str, Any]] = field(default_factory=list)
    bot_settings: dict[str, Any] = field(default_factory=dict)

    def clear(self) -> None:
        self.direction_sources.clear()
        self.snapshots.clear()
        self.historical_baselines.clear()
        self.action_logs.clear()
        self.exports.clear()
        self.bot_settings.clear()


DB = InMemoryDatabase()


def reset_database() -> None:
    sequence_reset = ""
    if not _is_postgres_url():
        sequence_reset = """
            DELETE FROM sqlite_sequence WHERE name IN (
                'snapshots', 'paid_snapshots', 'historical_baselines', 'action_logs', 'exports', 'site_updates', 'bot_settings'
            );
        """
    with session_scope() as conn:
        conn.executescript(
            f"""
            DELETE FROM direction_sources;
            DELETE FROM snapshots;
            DELETE FROM paid_snapshots;
            DELETE FROM historical_baselines;
            DELETE FROM action_logs;
            DELETE FROM exports;
            DELETE FROM site_updates;
            DELETE FROM bot_settings;
            {sequence_reset}
            """
        )
    DB.clear()


def database_kind() -> str:
    """Возвращает тип используемой базы данных."""
    return "postgresql" if _is_postgres_url() else "sqlite"


def _serialize(value: dict[str, Any] | list[Any] | None) -> str:
    return json.dumps(value, ensure_ascii=False)


def _deserialize(text: str | None) -> Any:
    return None if text is None else json.loads(text)
