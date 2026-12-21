"""Oracle Database via python-oracledb (pure-Python "thin" mode by default; no Oracle client needed).

Authentication:
  password  username / password over Easy Connect, SID or TNS alias
  wallet    mTLS wallet (Autonomous Database): config_dir + wallet_location [+ wallet_password]
  token     OAuth2 / OCI IAM database access token (TLS connections)
  external  OS / Kerberos / wallet-stored credentials — needs Oracle Instant Client (thick mode)
"""

from __future__ import annotations

import time

from ..db import Column, Table
from .base import ConnectionFailed, ServerDatabase, sample_rows_sql

_thick_initialised = False


def build_dsn(cfg) -> str:
    if cfg.dsn.strip():
        return cfg.dsn.strip()
    if not cfg.host.strip():
        raise ConnectionFailed("Enter a host (with service name or SID) or a DSN / TNS alias.")
    port = int(cfg.port or 1521)
    if cfg.service_name:
        return f"{cfg.host.strip()}:{port}/{cfg.service_name.strip()}"
    if cfg.sid:
        return (f"(DESCRIPTION=(ADDRESS=(PROTOCOL=TCP)(HOST={cfg.host.strip()})(PORT={port}))"
                f"(CONNECT_DATA=(SID={cfg.sid.strip()})))")
    raise ConnectionFailed("Enter the service name (or SID) of the database.")


def build_connect_params(cfg) -> dict:
    kw: dict = {"dsn": build_dsn(cfg), "tcp_connect_timeout": float(cfg.connect_timeout or 15)}
    if cfg.config_dir:
        kw["config_dir"] = cfg.config_dir
    a = cfg.auth
    if a == "password":
        if not (cfg.username and cfg.password):
            raise ConnectionFailed("Enter the username and password.")
        kw.update(user=cfg.username, password=cfg.password)
    elif a == "wallet":
        if not (cfg.username and cfg.password):
            raise ConnectionFailed("Enter the database username and password.")
        if not (cfg.config_dir or cfg.wallet_location):
            raise ConnectionFailed("Choose the unzipped wallet folder.")
        kw.update(user=cfg.username, password=cfg.password,
                  config_dir=cfg.config_dir or cfg.wallet_location,
                  wallet_location=cfg.wallet_location or cfg.config_dir)
        if cfg.wallet_password:
            kw["wallet_password"] = cfg.wallet_password
    elif a == "token":
        if not cfg.access_token.strip():
            raise ConnectionFailed("Paste the OAuth2 / IAM database access token.")
        kw["access_token"] = cfg.access_token.strip()
        kw["externalauth"] = True
    elif a == "external":
        kw["externalauth"] = True
    else:
        raise ConnectionFailed(f"Unsupported authentication method: {a}")
    return kw


def _ensure_thick(lib_dir: str) -> None:
    global _thick_initialised
    import oracledb
    if _thick_initialised or not oracledb.is_thin_mode():
        _thick_initialised = True
        return
    try:
        oracledb.init_oracle_client(lib_dir=lib_dir or None)
        _thick_initialised = True
    except Exception as e:  # noqa: BLE001
        raise ConnectionFailed(
            "External authentication needs Oracle Instant Client. Install it and set its folder "
            f"(restart the app if another Oracle connection was already made). Details: {e}") from e


class OracleDatabase(ServerDatabase):
    def _connect(self):
        try:
            import oracledb
        except ImportError as e:
            raise ConnectionFailed("Install the Oracle driver: pip install oracledb") from e
        if self.cfg.auth == "external":
            _ensure_thick(self.cfg.oracle_client_dir)
        params = build_connect_params(self.cfg)
        if oracledb.is_thin_mode():
            params.pop("externalauth", None)           # thin mode infers it from access_token
            if self.cfg.auth == "external":
                raise ConnectionFailed("External authentication requires thick mode.")
        try:
            conn = oracledb.connect(**params)
        except oracledb.Error as e:
            raise ConnectionFailed(str(e).strip()) from e
        conn.autocommit = False
        return conn

    def _begin_read_only(self, conn, cur, timeout_s: float) -> None:
        conn.call_timeout = int(timeout_s * 1000)
        conn.rollback()                                 # SET TRANSACTION must start a transaction
        cur.execute("SET TRANSACTION READ ONLY")

    def run_query(self, sql: str, *, max_rows: int = 1000, timeout_s: float = 10.0):
        # ORA-01466: a READ ONLY transaction can't read a table whose definition changed after
        # the transaction's snapshot — happens for a few seconds after a table is (re)created.
        # Wait and retry instead of giving up the read-only transaction.
        for attempt in range(4):
            try:
                return super().run_query(sql, max_rows=max_rows, timeout_s=timeout_s)
            except Exception as e:  # noqa: BLE001
                if "ORA-01466" not in str(e) or attempt == 3:
                    raise
                time.sleep(1.5)

    def _column_name(self, name: str) -> str:
        # Unquoted Oracle identifiers come back upper case (TOTAL_REVENUE_INR); the model wrote
        # them in lower case and the UI keys formatting/charts on the alias, so lower-case them.
        return name.lower() if name.isupper() else name

    def _version_sql(self) -> str:
        return ("SELECT banner_full, SYS_CONTEXT('USERENV','SESSION_USER'), "
                "SYS_CONTEXT('USERENV','CON_NAME') FROM v$version WHERE ROWNUM = 1")

    def server_info(self) -> str:
        try:
            return super().server_info()
        except Exception:  # noqa: BLE001 - v$version may not be granted
            def q(conn):
                cur = conn.cursor()
                cur.execute("SELECT SYS_CONTEXT('USERENV','SESSION_USER') FROM dual")
                return f"Oracle {conn.version} · {cur.fetchone()[0]}"
            return self._run(q)

    def _introspect(self, conn, sample_rows: int) -> list[Table]:
        cur = conn.cursor()
        owners = [s.upper() for s in self.cfg.schema_list()]
        if not owners:
            cur.execute("SELECT SYS_CONTEXT('USERENV','CURRENT_SCHEMA') FROM dual")
            owners = [cur.fetchone()[0]]
        binds = {f"o{i}": o for i, o in enumerate(owners)}
        in_list = ",".join(f":o{i}" for i in range(len(owners)))
        cur.execute(f"""
            SELECT c.owner, c.table_name, c.column_name, c.data_type, c.nullable,
                   CASE WHEN v.view_name IS NULL THEN 'table' ELSE 'view' END
            FROM all_tab_columns c
            LEFT JOIN all_views v ON v.owner = c.owner AND v.view_name = c.table_name
            WHERE c.owner IN ({in_list}) AND c.table_name NOT LIKE 'BIN$%'
            ORDER BY c.owner, c.table_name, c.column_id""", binds)
        tables: dict[tuple[str, str], Table] = {}
        for owner, name, col, ctype, nullable, kind in cur.fetchall():
            t = tables.setdefault((owner, name), Table(name, [], None, schema=owner, kind=kind))
            t.columns.append(Column(col, ctype, False, nullable == "N"))
        cur.execute(f"""
            SELECT ac.owner, ac.table_name, acc.column_name, ac.constraint_type,
                   rc.owner, rc.table_name, rcc.column_name
            FROM all_constraints ac
            JOIN all_cons_columns acc ON acc.owner = ac.owner AND acc.constraint_name = ac.constraint_name
            LEFT JOIN all_constraints rc ON rc.owner = ac.r_owner AND rc.constraint_name = ac.r_constraint_name
            LEFT JOIN all_cons_columns rcc ON rcc.owner = rc.owner
                 AND rcc.constraint_name = rc.constraint_name AND rcc.position = acc.position
            WHERE ac.constraint_type IN ('P', 'R') AND ac.owner IN ({in_list})""", binds)
        for owner, name, col, ctype, rowner, rname, rcol in cur.fetchall():
            t = tables.get((owner, name))
            if not t:
                continue
            if ctype == "P":
                for c in t.columns:
                    if c.name == col:
                        c.pk = True
            elif rname:
                t.foreign_keys.append((col, f"{rowner}.{rname}", rcol))
        cur.execute(f"SELECT owner, table_name, num_rows FROM all_tables WHERE owner IN ({in_list})", binds)
        for owner, name, rows in cur.fetchall():
            if (owner, name) in tables and rows is not None:
                tables[(owner, name)].row_count = int(rows)
        result = list(tables.values())[:200]
        for t in [t for t in result if t.kind == "table" and t.row_count is None][:40]:
            try:
                conn.call_timeout = 2000
                cur.execute(f'SELECT COUNT(*) FROM "{t.schema}"."{t.name}"')
                t.row_count = int(cur.fetchone()[0])
            except Exception:  # noqa: BLE001
                pass
            finally:
                conn.call_timeout = 0
        if sample_rows:
            for t in result[:60]:
                try:
                    cur.execute(sample_rows_sql("oracle", f'"{t.schema}"."{t.name}"', sample_rows))
                    t.sample_rows = [tuple(r) for r in cur.fetchall()]
                except Exception:  # noqa: BLE001
                    pass
        cur.close()
        return result
