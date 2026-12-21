"""Common interface for every database talk2sql can query."""

from __future__ import annotations

import datetime as dt
import threading
import time
import uuid
from abc import ABC, abstractmethod
from decimal import Decimal
from pathlib import Path

from .. import db as sqlite_db
from ..db import QueryResult, Table, UnsafeQueryError, clean_sql
from ..sqlguard import guard_sql


class ConnectionFailed(Exception):
    """Could not connect or sign in. The message never contains secrets."""


class Database(ABC):
    engine: str = ""
    label: str = ""
    include_sample_rows: bool = False

    @property
    @abstractmethod
    def key(self) -> str:
        """Stable identity used for caching (no secrets)."""

    @abstractmethod
    def describe(self) -> str: ...

    @abstractmethod
    def introspect(self, *, sample_rows: int = 0, refresh: bool = False) -> list[Table]: ...

    @abstractmethod
    def run_query(self, sql: str, *, max_rows: int = 1000, timeout_s: float = 10.0) -> QueryResult: ...

    def server_info(self) -> str:
        return ""

    def close(self) -> None:
        pass


# ------------------------------------------------------------------ SQLite
class SQLiteDatabase(Database):
    engine, label = "sqlite", "SQLite"

    def __init__(self, path: Path | str, *, include_sample_rows: bool = True, name: str = ""):
        self.path = Path(path)
        self.include_sample_rows = include_sample_rows
        self.name = name or self.path.name
        self._cache: dict[int, list[Table]] = {}

    @property
    def key(self) -> str:
        return f"sqlite:{self.path.resolve()}:{self.path.stat().st_mtime if self.path.exists() else 0}"

    def describe(self) -> str:
        return self.name

    def introspect(self, *, sample_rows: int = 0, refresh: bool = False) -> list[Table]:
        if refresh or sample_rows not in self._cache:
            self._cache[sample_rows] = sqlite_db.introspect(self.path, sample_rows=sample_rows)
        return self._cache[sample_rows]

    def run_query(self, sql: str, *, max_rows: int = 1000, timeout_s: float = 10.0) -> QueryResult:
        return sqlite_db.run_query(self.path, sql, max_rows=max_rows, timeout_s=timeout_s)

    def server_info(self) -> str:
        import sqlite3
        return f"SQLite {sqlite3.sqlite_version}"


def as_database(source) -> Database:
    return source if isinstance(source, Database) else SQLiteDatabase(source)


# ------------------------------------------------------------------ value normalisation
def normalize_value(v):
    """Driver values -> plain Python types pandas/charts handle well."""
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, Decimal):
        if v == v.to_integral_value() and abs(v) < 2 ** 53:
            return int(v)
        return float(v)
    if isinstance(v, dt.datetime):
        if v.time() == dt.time(0) and v.tzinfo is None:
            return v.date().isoformat()                 # Oracle DATE columns arrive as datetimes
        return v.isoformat(sep=" ", timespec="seconds")
    if isinstance(v, (dt.date, dt.time)):
        return v.isoformat()
    if isinstance(v, dt.timedelta):
        return v.total_seconds() / 86400               # interval -> days
    if isinstance(v, (bytes, bytearray, memoryview)):
        return f"<{len(bytes(v))} bytes>"
    if isinstance(v, uuid.UUID):
        return str(v)
    if hasattr(v, "read"):                              # Oracle LOB
        try:
            data = v.read()
            return data if isinstance(data, str) else f"<{len(data)} bytes>"
        except Exception:  # noqa: BLE001
            return "<lob>"
    return str(v)


# ------------------------------------------------------------------ server databases
class ServerDatabase(Database):
    """Shared logic for SQL Server / PostgreSQL / Oracle connections.

    One connection per session (so interactive / MFA sign-in happens once), guarded by a
    lock, reconnected automatically if it drops. Every query: static guard -> read-only
    transaction -> timeout -> row cap -> rollback.
    """

    def __init__(self, cfg):
        from .config import ENGINES
        self.cfg = cfg
        self.engine = cfg.engine
        self.label = ENGINES[cfg.engine].label
        self.include_sample_rows = cfg.include_sample_rows
        self._conn = None
        self._lock = threading.RLock()
        self._cache: dict[int, list[Table]] = {}

    # -- subclass hooks
    @abstractmethod
    def _connect(self):
        """Open and return a DB-API connection (raise ConnectionFailed on auth/network errors)."""

    @abstractmethod
    def _begin_read_only(self, conn, cur, timeout_s: float) -> None:
        """Start a read-only transaction and apply the statement timeout."""

    @abstractmethod
    def _introspect(self, conn, sample_rows: int) -> list[Table]: ...

    def _version_sql(self) -> str:
        return "SELECT 1"

    def _column_name(self, name: str) -> str:
        return name

    def _is_timeout(self, e: Exception) -> bool:
        m = str(e).lower()
        return any(w in m for w in ("timeout", "timed out", "canceling statement", "cancelled",
                                    "dpi-1067", "dpy-4024", "ora-03156", "hyt00", "hyt01"))

    def _is_disconnect(self, e: Exception) -> bool:
        m = str(e).lower()
        return any(w in m for w in ("communication link", "connection is closed", "closed connection",
                                    "server closed", "connection not open", "08s01", "08003",
                                    "dpy-1001", "dpy-4011", "ora-03113", "ora-03114", "ora-03135",
                                    "terminating connection", "connection reset", "broken pipe"))

    # -- connection management
    @property
    def key(self) -> str:
        c = self.cfg
        return f"{c.engine}:{c.auth}:{c.username or c.client_id}@{c.dsn or c.host}:{c.port}/" \
               f"{c.database or c.service_name or c.sid}:{c.schemas}:{c.include_sample_rows}"

    def describe(self) -> str:
        return self.cfg.describe()

    def _get_conn(self):
        if self._conn is None:
            self._conn = self._connect()
        return self._conn

    def _reset(self) -> None:
        try:
            if self._conn is not None:
                self._conn.close()
        except Exception:  # noqa: BLE001
            pass
        self._conn = None

    def close(self) -> None:
        with self._lock:
            self._reset()

    def _run(self, fn):
        """Run fn(conn) with one automatic reconnect if the connection dropped."""
        with self._lock:
            for attempt in (1, 2):
                conn = self._get_conn()
                try:
                    return fn(conn)
                except Exception as e:  # noqa: BLE001
                    if attempt == 1 and self._is_disconnect(e):
                        self._reset()
                        continue
                    raise
                finally:
                    try:
                        if self._conn is not None:
                            self._conn.rollback()
                    except Exception:  # noqa: BLE001
                        self._reset()

    def server_info(self) -> str:
        def q(conn):
            cur = conn.cursor()
            try:
                cur.execute(self._version_sql())
                row = cur.fetchone()
                return " · ".join(str(v).splitlines()[0] for v in row if v is not None)
            finally:
                cur.close()
        return self._run(q)

    def introspect(self, *, sample_rows: int = 0, refresh: bool = False) -> list[Table]:
        if refresh or sample_rows not in self._cache:
            self._cache[sample_rows] = self._run(lambda conn: self._introspect(conn, sample_rows))
        return self._cache[sample_rows]

    def run_query(self, sql: str, *, max_rows: int = 1000, timeout_s: float = 10.0) -> QueryResult:
        sql = clean_sql(sql)
        if not sql:
            raise UnsafeQueryError("Empty query.")
        guard_sql(sql, self.engine)

        def q(conn):
            cur = conn.cursor()
            try:
                self._begin_read_only(conn, cur, timeout_s)
                t0 = time.perf_counter()
                cur.execute(sql)
                if cur.description is None:
                    raise UnsafeQueryError("Blocked: the statement does not return rows.")
                cols = [self._column_name(d[0]) for d in cur.description]
                rows = cur.fetchmany(max_rows + 1)
                elapsed = (time.perf_counter() - t0) * 1000
                data = [tuple(normalize_value(v) for v in r) for r in rows[:max_rows]]
                return QueryResult(cols, data, len(rows) > max_rows, elapsed)
            finally:
                try:
                    cur.close()
                except Exception:  # noqa: BLE001
                    pass

        try:
            return self._run(q)
        except UnsafeQueryError:
            raise
        except Exception as e:  # noqa: BLE001
            if self._is_timeout(e):
                raise TimeoutError(f"Query took longer than {timeout_s:.0f}s and was stopped.") from e
            if _is_read_only_violation(e):
                raise UnsafeQueryError("Blocked by the database: read-only transaction.") from e
            raise


def _is_read_only_violation(e: Exception) -> bool:
    m = str(e).lower()
    return any(w in m for w in ("read-only transaction", "read only transaction", "ora-01456",
                                "25006", "cannot execute"))


def sample_rows_sql(engine: str, qualified: str, n: int) -> str:
    if engine in ("sqlserver", "azuresql"):
        return f"SELECT TOP ({int(n)}) * FROM {qualified}"
    if engine == "oracle":
        return f"SELECT * FROM {qualified} FETCH FIRST {int(n)} ROWS ONLY"
    return f"SELECT * FROM {qualified} LIMIT {int(n)}"
