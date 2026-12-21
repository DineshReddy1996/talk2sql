"""Safe, read-only access to a SQLite database.

Three independent layers keep AI-written SQL from changing anything:
  1. The file is opened with ``mode=ro`` (SQLite itself refuses writes).
  2. ``PRAGMA query_only`` is switched on.
  3. An authorizer callback allows only read operations (SELECT/READ/FUNCTION/RECURSIVE),
     so even ATTACH, PRAGMA or a DDL statement is rejected before it runs.
On top of that, results are capped at ``max_rows`` and queries are killed after ``timeout_s``.
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path

_ALLOWED_ACTIONS = {
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_FUNCTION,
    getattr(sqlite3, "SQLITE_RECURSIVE", 33),  # WITH RECURSIVE; constant missing in some builds
}
_BLOCKED_FUNCTIONS = {"load_extension", "readfile", "writefile", "edit", "fts3_tokenizer"}


class UnsafeQueryError(Exception):
    """The query tried to do something other than read data."""


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[tuple]
    truncated: bool = False
    elapsed_ms: float = 0.0


@dataclass
class Column:
    name: str
    type: str
    pk: bool = False
    notnull: bool = False


@dataclass
class Table:
    name: str
    columns: list[Column]
    row_count: int | None                   # None = unknown (e.g. a view, or no statistics)
    foreign_keys: list[tuple[str, str, str]] = field(default_factory=list)  # (col, ref_table, ref_col)
    sample_rows: list[tuple] = field(default_factory=list)
    schema: str = ""                        # dbo / public / HR … (blank for SQLite)
    kind: str = "table"                     # table | view

    @property
    def qualified(self) -> str:
        return f"{self.schema}.{self.name}" if self.schema else self.name


def _connect_ro(db_path: Path | str) -> sqlite3.Connection:
    path = Path(db_path).resolve()
    if not path.exists():
        raise FileNotFoundError(f"Database not found: {path}")
    con = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, check_same_thread=False)
    con.execute("PRAGMA query_only = ON")
    return con


def _authorizer(action, arg1, arg2, _db, _trigger):
    if action not in _ALLOWED_ACTIONS:
        return sqlite3.SQLITE_DENY
    # For SQLITE_FUNCTION, arg2 is the function name.
    if action == sqlite3.SQLITE_FUNCTION and (arg2 or "").lower() in _BLOCKED_FUNCTIONS:
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def clean_sql(sql: str) -> str:
    """Strip markdown fences and trailing semicolons the model sometimes adds."""
    s = sql.strip()
    if s.startswith("```"):
        s = s.split("\n", 1)[1] if "\n" in s else ""
        s = s.rsplit("```", 1)[0]
    return s.strip().rstrip(";").strip()


def run_query(db_path: Path | str, sql: str, *, max_rows: int = 1000,
              timeout_s: float = 10.0) -> QueryResult:
    """Run one read-only statement and return at most max_rows rows."""
    sql = clean_sql(sql)
    if not sql:
        raise UnsafeQueryError("Empty query.")

    con = _connect_ro(db_path)
    try:
        con.set_authorizer(_authorizer)
        deadline = time.monotonic() + timeout_s
        con.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10_000)
        t0 = time.perf_counter()
        try:
            cur = con.execute(sql)  # sqlite3 refuses multiple statements in one execute()
        except sqlite3.ProgrammingError as e:  # subclass of DatabaseError: must come first
            if "one statement" in str(e):
                raise UnsafeQueryError("Blocked: only a single SQL statement is allowed.") from e
            raise
        except sqlite3.DatabaseError as e:
            msg = str(e)
            if "not authorized" in msg or "readonly" in msg or "query_only" in msg:
                raise UnsafeQueryError(
                    "Blocked: only read-only SELECT queries are allowed.") from e
            if "interrupted" in msg:
                raise TimeoutError(f"Query took longer than {timeout_s:.0f}s and was stopped.") from e
            raise
        if cur.description is None:
            raise UnsafeQueryError("Blocked: the statement does not return rows.")
        columns = [d[0] for d in cur.description]
        try:
            rows = cur.fetchmany(max_rows + 1)
        except sqlite3.OperationalError as e:
            if "interrupted" in str(e):
                raise TimeoutError(f"Query took longer than {timeout_s:.0f}s and was stopped.") from e
            raise
        elapsed = (time.perf_counter() - t0) * 1000
        return QueryResult(columns, rows[:max_rows], len(rows) > max_rows, elapsed)
    finally:
        con.close()


def introspect(db_path: Path | str, *, sample_rows: int = 3) -> list[Table]:
    """Read tables, columns, foreign keys, row counts and a few sample rows."""
    con = _connect_ro(db_path)
    try:
        names = [r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
            "ORDER BY name")]
        tables = []
        for name in names:
            q = '"' + name.replace('"', '""') + '"'
            cols = [Column(r[1], r[2] or "ANY", bool(r[5]), bool(r[3]))
                    for r in con.execute(f"PRAGMA table_info({q})")]
            fks = [(r[3], r[2], r[4]) for r in con.execute(f"PRAGMA foreign_key_list({q})")]
            count = con.execute(f"SELECT COUNT(*) FROM {q}").fetchone()[0]
            samples = con.execute(f"SELECT * FROM {q} LIMIT {int(sample_rows)}").fetchall()
            tables.append(Table(name, cols, count, fks, samples))
        return tables
    finally:
        con.close()


def schema_prompt(tables: list[Table]) -> str:
    """Compact text description of the schema for the LLM prompt."""
    parts = []
    for t in tables:
        size = f"~{t.row_count:,} rows" if t.row_count is not None else "row count unknown"
        lines = [f"{t.kind.upper()} {t.qualified}  ({size})"]
        fk_map = {c: f"{rt}.{rc}" for c, rt, rc in t.foreign_keys}
        for c in t.columns:
            extra = []
            if c.pk:
                extra.append("PRIMARY KEY")
            if c.name in fk_map:
                extra.append(f"-> {fk_map[c.name]}")
            lines.append(f"  - {c.name} {c.type} {' '.join(extra)}".rstrip())
        if t.sample_rows:
            lines.append("  sample rows:")
            from .connectors.base import normalize_value  # local import: avoids a cycle
            for row in t.sample_rows:
                vals = tuple(_clip(normalize_value(v)) for v in row)
                lines.append("    " + repr(vals))
        parts.append("\n".join(lines))
    return "\n\n".join(parts)


def _clip(v, n: int = 60):
    return v[:n] + "…" if isinstance(v, str) and len(v) > n else v
