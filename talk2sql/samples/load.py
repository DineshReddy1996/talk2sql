"""Copy a sample SQLite database (shop / hospital) into SQL Server, Azure SQL, PostgreSQL or Oracle.

    python -m talk2sql.samples.load hospital --engine sqlserver --host "(localdb)\\MSSQLLocalDB" \
        --database talk2sql_demo --auth windows
    python -m talk2sql.samples.load hospital --engine postgres --host localhost --database demo \
        --user postgres            # password prompted (or PGPASSWORD)
    python -m talk2sql.samples.load shop --engine oracle --host localhost --service-name FREEPDB1 \
        --user demo

This writes to the target, so it uses its own connection (not talk2sql's read-only connector).
Run it with an account that can create tables, then give talk2sql a read-only account.
"""

from __future__ import annotations

import argparse
import datetime as dt
import getpass
import os
import re
import sqlite3
from pathlib import Path

from ..connectors.config import ConnectionConfig

DATA = Path(__file__).resolve().parents[2] / "data"

_TYPES = {
    "sqlserver": {"INTEGER": "BIGINT", "REAL": "DECIMAL(18,2)", "TEXT": "NVARCHAR(200)", "DATE": "DATE"},
    "postgres": {"INTEGER": "BIGINT", "REAL": "NUMERIC(18,2)", "TEXT": "VARCHAR(200)", "DATE": "DATE"},
    "oracle": {"INTEGER": "NUMBER(19)", "REAL": "NUMBER(18,2)", "TEXT": "VARCHAR2(200 CHAR)", "DATE": "DATE"},
}
_TYPES["azuresql"] = _TYPES["sqlserver"]


def _sqlite_tables(src: sqlite3.Connection):
    """[(table, [(col, type, notnull, pk)], [(col, ref_table, ref_col)])] in dependency order."""
    names = [r[0] for r in src.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY rowid")]
    out = []
    for n in names:
        cols = [(r[1], (r[2] or "TEXT").upper(), bool(r[3]), bool(r[5]))
                for r in src.execute(f'PRAGMA table_info("{n}")')]
        fks = [(r[3], r[2], r[4]) for r in src.execute(f'PRAGMA foreign_key_list("{n}")')]
        out.append((n, cols, fks))
    return out


def _ddl(engine: str, table: str, cols, fks, schema: str) -> str:
    t = _TYPES[engine]
    q = (lambda x: f"[{x}]") if engine in ("sqlserver", "azuresql") else (lambda x: x)
    full = f"{q(schema)}.{q(table)}" if schema else q(table)
    lines = []
    for name, typ, notnull, pk in cols:
        base = re.sub(r"\(.*", "", typ).strip() or "TEXT"
        lines.append(f"  {q(name)} {t.get(base, t['TEXT'])}{' NOT NULL' if notnull or pk else ''}"
                     f"{' PRIMARY KEY' if pk else ''}")
    for col, rt, rc in fks:
        ref = f"{q(schema)}.{q(rt)}" if schema else q(rt)
        lines.append(f"  FOREIGN KEY ({q(col)}) REFERENCES {ref}({q(rc)})")
    return f"CREATE TABLE {full} (\n" + ",\n".join(lines) + "\n)"


def _convert(rows, cols):
    date_idx = [i for i, c in enumerate(cols) if c[1].startswith("DATE")]
    if not date_idx:
        return rows
    out = []
    for r in rows:
        r = list(r)
        for i in date_idx:
            if isinstance(r[i], str):
                r[i] = dt.date.fromisoformat(r[i][:10])
        out.append(tuple(r))
    return out


def open_writer(cfg: ConnectionConfig):
    """A normal (writable) DB-API connection, using the same auth handling as the app."""
    if cfg.engine in ("sqlserver", "azuresql"):
        import pyodbc
        from ..connectors.sqlserver import (SQL_COPT_SS_ACCESS_TOKEN, build_connection_string,
                                            get_entra_token, pick_driver, token_struct)
        attrs = {SQL_COPT_SS_ACCESS_TOKEN: token_struct(get_entra_token(cfg))} \
            if cfg.auth == "entra_default" else None
        return pyodbc.connect(build_connection_string(cfg, pick_driver(cfg.odbc_driver)),
                              attrs_before=attrs, autocommit=False,
                              timeout=int(cfg.connect_timeout or 15))
    if cfg.engine == "postgres":
        import psycopg
        from ..connectors.postgres import build_conninfo
        return psycopg.connect(**build_conninfo(cfg), autocommit=False)
    import oracledb
    from ..connectors.oracle import build_connect_params
    params = build_connect_params(cfg)
    params.pop("externalauth", None)
    return oracledb.connect(**params)


def load(sqlite_path: Path, cfg: ConnectionConfig, *, schema: str = "", replace: bool = True,
         log=print) -> dict[str, int]:
    engine = cfg.engine
    src = sqlite3.connect(sqlite_path)
    tables = _sqlite_tables(src)
    conn = open_writer(cfg)
    cur = conn.cursor()
    ph = "?" if engine in ("sqlserver", "azuresql") else ("%s" if engine == "postgres" else None)
    if engine in ("sqlserver", "azuresql"):
        cur.fast_executemany = True
        if schema:
            cur.execute(f"IF SCHEMA_ID('{schema}') IS NULL EXEC('CREATE SCHEMA [{schema}]')")
    elif engine == "postgres" and schema:
        cur.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
    if replace:
        for name, _, _ in reversed(tables):
            full = f"{schema}.{name}" if schema else name
            try:
                if engine in ("sqlserver", "azuresql"):
                    cur.execute(f"DROP TABLE IF EXISTS {full}")
                elif engine == "postgres":
                    cur.execute(f"DROP TABLE IF EXISTS {full} CASCADE")
                else:
                    cur.execute(f"DROP TABLE {full} CASCADE CONSTRAINTS PURGE")
            except Exception:  # noqa: BLE001 - Oracle has no IF EXISTS before 23ai
                conn.rollback()
    counts = {}
    for name, cols, fks in tables:
        full = f"{schema}.{name}" if schema else name
        cur.execute(_ddl(engine, name, cols, fks, schema))
        col_names = [c[0] for c in cols]
        marks = ", ".join(f":{i + 1}" for i in range(len(cols))) if ph is None else \
            ", ".join([ph] * len(cols))
        insert = f"INSERT INTO {full} ({', '.join(col_names)}) VALUES ({marks})"
        rows = _convert(src.execute(f'SELECT * FROM "{name}"').fetchall(), cols)
        for i in range(0, len(rows), 2000):
            cur.executemany(insert, rows[i:i + 2000])
        counts[name] = len(rows)
        log(f"  {full}: {len(rows):,} rows")
    if engine in ("sqlserver", "azuresql"):
        try:  # SQL Express defaults to AUTO_CLOSE ON: every idle period means a slow cold start
            conn.commit()
            conn.autocommit = True
            cur.execute("IF DATABASEPROPERTYEX(DB_NAME(), 'IsAutoClose') = 1 "
                        "EXEC('ALTER DATABASE CURRENT SET AUTO_CLOSE OFF')")
            conn.autocommit = False
        except Exception:  # noqa: BLE001 - Azure SQL / no ALTER permission
            conn.autocommit = False
    elif engine == "postgres":
        cur.execute("ANALYZE")
    elif engine == "oracle":
        owner = (schema or cfg.username).upper()
        try:
            cur.callproc("DBMS_STATS.GATHER_SCHEMA_STATS", [owner])
        except Exception:  # noqa: BLE001
            pass
    conn.commit()
    conn.close()
    return counts


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("sample", choices=["shop", "hospital"])
    ap.add_argument("--engine", required=True, choices=["sqlserver", "azuresql", "postgres", "oracle"])
    ap.add_argument("--auth", default="")
    ap.add_argument("--host", default="")
    ap.add_argument("--port", type=int)
    ap.add_argument("--database", default="")
    ap.add_argument("--service-name", default="")
    ap.add_argument("--dsn", default="")
    ap.add_argument("--user", default="")
    ap.add_argument("--schema", default="")
    ap.add_argument("--trust-server-certificate", action="store_true")
    a = ap.parse_args(argv)
    auth = a.auth or {"sqlserver": "windows", "azuresql": "sql"}.get(a.engine, "password")
    password = os.getenv("TALK2SQL_LOAD_PASSWORD", "")
    if auth in ("sql", "password", "entra_password") and not password:
        password = getpass.getpass(f"Password for {a.user}: ")
    cfg = ConnectionConfig(engine=a.engine, auth=auth, host=a.host, port=a.port, database=a.database,
                           service_name=a.service_name, dsn=a.dsn, username=a.user, password=password,
                           trust_server_certificate=a.trust_server_certificate or "localdb" in a.host.lower())
    path = DATA / f"{a.sample}.db"
    if not path.exists():
        if a.sample == "hospital":
            from .hospital import build
            build(path)
        else:
            from ..seed import build as seed_build
            seed_build(path)
    print(f"Loading {path.name} into {cfg.describe()} …")
    counts = load(path, cfg, schema=a.schema)
    print(f"Done: {len(counts)} tables, {sum(counts.values()):,} rows.")


if __name__ == "__main__":
    main()
