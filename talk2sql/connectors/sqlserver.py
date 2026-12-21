"""SQL Server, SQL Server Express/LocalDB and Azure SQL via pyodbc + Microsoft ODBC Driver 17/18.

Authentication:
  windows            Trusted_Connection=yes (current Windows user; LocalDB works too)
  sql                UID / PWD
  entra_password     Authentication=ActiveDirectoryPassword
  entra_interactive  Authentication=ActiveDirectoryInteractive (browser / MFA)
  entra_integrated   Authentication=ActiveDirectoryIntegrated
  entra_sp           Authentication=ActiveDirectoryServicePrincipal (client id + secret)
  entra_msi          Authentication=ActiveDirectoryMsi (system / user-assigned managed identity)
  entra_default      access token from azure-identity DefaultAzureCredential (az login, env vars,
                     VS Code, workload identity …) or a pasted token, passed as
                     SQL_COPT_SS_ACCESS_TOKEN
"""

from __future__ import annotations

import re
import struct
import time

from ..db import Column, Table
from .base import ConnectionFailed, ServerDatabase, sample_rows_sql

SQL_COPT_SS_ACCESS_TOKEN = 1256
AZURE_SQL_SCOPE = "https://database.windows.net/.default"
PREFERRED_DRIVERS = ("ODBC Driver 18 for SQL Server", "ODBC Driver 17 for SQL Server")
DRIVER_URL = "https://learn.microsoft.com/sql/connect/odbc/download-odbc-driver-for-sql-server"


def pick_driver(preferred: str = "", available: list[str] | None = None) -> str:
    if available is None:
        import pyodbc
        available = pyodbc.drivers()
    if preferred:
        if preferred in available:
            return preferred
        raise ConnectionFailed(f"ODBC driver '{preferred}' is not installed. "
                               f"Installed: {', '.join(available) or 'none'}.")
    for name in PREFERRED_DRIVERS:
        if name in available:
            return name
    raise ConnectionFailed("Microsoft ODBC Driver 17 or 18 for SQL Server is not installed. "
                           f"Download it from {DRIVER_URL}")


def _odbc_value(v) -> str:
    """Brace-quote a value so ; { } and spaces in passwords are safe."""
    s = str(v)
    return "{" + s.replace("}", "}}") + "}"


def build_connection_string(cfg, driver: str) -> str:
    server = cfg.host.strip()
    if not server:
        raise ConnectionFailed("Enter the server name.")
    if cfg.port:
        server = f"{server},{int(cfg.port)}"
    if cfg.engine == "azuresql" and not server.lower().startswith(("tcp:", "np:", "lpc:")):
        server = f"tcp:{server}"
    encrypt = "yes" if cfg.engine == "azuresql" and cfg.encrypt == "no" else cfg.encrypt
    if encrypt == "strict" and "18" not in driver:
        encrypt = "yes"                                   # strict needs ODBC Driver 18+

    parts: list[tuple[str, str]] = [
        ("Driver", "{" + driver + "}"),
        ("Server", server),
        ("Encrypt", encrypt),
        ("TrustServerCertificate", "yes" if cfg.trust_server_certificate else "no"),
        ("APP", "talk2sql"),
    ]
    if cfg.database:
        parts.append(("Database", _odbc_value(cfg.database)))
    if cfg.read_only_intent:
        parts.append(("ApplicationIntent", "ReadOnly"))

    a = cfg.auth
    if a == "windows":
        parts.append(("Trusted_Connection", "yes"))
    elif a == "sql":
        _need(cfg.username, "username"); _need(cfg.password, "password")
        parts += [("UID", _odbc_value(cfg.username)), ("PWD", _odbc_value(cfg.password))]
    elif a == "entra_password":
        _need(cfg.username, "username"); _need(cfg.password, "password")
        parts += [("Authentication", "ActiveDirectoryPassword"),
                  ("UID", _odbc_value(cfg.username)), ("PWD", _odbc_value(cfg.password))]
    elif a == "entra_interactive":
        parts.append(("Authentication", "ActiveDirectoryInteractive"))
        if cfg.username:
            parts.append(("UID", _odbc_value(cfg.username)))
    elif a == "entra_integrated":
        parts.append(("Authentication", "ActiveDirectoryIntegrated"))
    elif a == "entra_sp":
        _need(cfg.client_id, "client ID"); _need(cfg.client_secret, "client secret")
        parts += [("Authentication", "ActiveDirectoryServicePrincipal"),
                  ("UID", _odbc_value(cfg.client_id)), ("PWD", _odbc_value(cfg.client_secret))]
    elif a == "entra_msi":
        parts.append(("Authentication", "ActiveDirectoryMsi"))
        if cfg.client_id:
            parts.append(("UID", _odbc_value(cfg.client_id)))
    elif a == "entra_default":
        pass                                              # token goes in attrs_before
    else:
        raise ConnectionFailed(f"Unsupported authentication method: {a}")
    return ";".join(f"{k}={v}" for k, v in parts) + ";"


def token_struct(token: str) -> bytes:
    """Encode an Entra access token the way the ODBC driver expects (UTF-16-LE, length-prefixed)."""
    raw = token.encode("utf-16-le")
    return struct.pack(f"<I{len(raw)}s", len(raw), raw)


def get_entra_token(cfg, scope: str = AZURE_SQL_SCOPE) -> str:
    if cfg.access_token.strip():
        return cfg.access_token.strip()
    try:
        from azure.identity import DefaultAzureCredential
    except ImportError as e:
        raise ConnectionFailed("This sign-in method needs the azure-identity package: "
                               "pip install azure-identity") from e
    kwargs = {}
    if cfg.client_id:
        kwargs["managed_identity_client_id"] = cfg.client_id
    try:
        cred = DefaultAzureCredential(**kwargs)
        return cred.get_token(scope, **({"tenant_id": cfg.tenant_id} if cfg.tenant_id else {})).token
    except Exception as e:  # noqa: BLE001
        raise ConnectionFailed("Couldn't get a Microsoft Entra token. Run 'az login' (or set "
                               f"AZURE_CLIENT_ID/AZURE_TENANT_ID/AZURE_CLIENT_SECRET). Details: {e}") from e


def _need(value: str, what: str) -> None:
    if not str(value or "").strip():
        raise ConnectionFailed(f"Enter the {what}.")


class SqlServerDatabase(ServerDatabase):
    def _connect(self):
        try:
            import pyodbc
        except ImportError as e:
            raise ConnectionFailed("Install the SQL Server driver package: pip install pyodbc") from e
        driver = pick_driver(self.cfg.odbc_driver)
        conn_str = build_connection_string(self.cfg, driver)
        attrs = {}
        if self.cfg.auth == "entra_default":
            attrs[SQL_COPT_SS_ACCESS_TOKEN] = token_struct(get_entra_token(self.cfg))
        for attempt in (1, 2):
            try:
                return pyodbc.connect(conn_str, attrs_before=attrs or None, autocommit=False,
                                      timeout=int(self.cfg.connect_timeout or 15))
            except pyodbc.Error as e:
                # One retry for network blips (slow DNS "No such host is known", 08001 / 11001).
                if attempt == 1 and re.search(r"11001|No such host|08001|10060", str(e)):
                    time.sleep(2)
                    continue
                raise ConnectionFailed(_clean_odbc_error(e)) from e

    def _begin_read_only(self, conn, cur, timeout_s: float) -> None:
        # T-SQL has no read-only session flag: the guard blocks writes, the transaction is
        # always rolled back, and NOLOCK-free READ COMMITTED reads are used.
        conn.timeout = max(1, int(timeout_s))
        cur.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED; SET NOCOUNT ON;")

    def _version_sql(self) -> str:
        return ("SELECT CAST(SERVERPROPERTY('ProductVersion') AS nvarchar(64)), "
                "CAST(SERVERPROPERTY('Edition') AS nvarchar(128)), SUSER_SNAME(), DB_NAME()")

    def _introspect(self, conn, sample_rows: int) -> list[Table]:
        cur = conn.cursor()
        schemas = self.cfg.schema_list()
        flt, params = "", []
        if schemas:
            flt = f" AND s.name IN ({','.join('?' * len(schemas))})"
            params = schemas
        cur.execute(f"""
            SELECT s.name, o.name, o.type, c.name, ty.name, c.column_id,
                   CASE WHEN pk.column_id IS NULL THEN 0 ELSE 1 END, c.is_nullable
            FROM sys.objects o
            JOIN sys.schemas s ON s.schema_id = o.schema_id
            JOIN sys.columns c ON c.object_id = o.object_id
            JOIN sys.types ty ON ty.user_type_id = c.user_type_id
            LEFT JOIN (SELECT ic.object_id, ic.column_id FROM sys.indexes i
                       JOIN sys.index_columns ic ON ic.object_id = i.object_id AND ic.index_id = i.index_id
                       WHERE i.is_primary_key = 1) pk
                   ON pk.object_id = o.object_id AND pk.column_id = c.column_id
            WHERE o.type IN ('U', 'V') AND o.is_ms_shipped = 0
              AND s.name NOT IN ('sys', 'INFORMATION_SCHEMA', 'guest'){flt}
            ORDER BY s.name, o.name, c.column_id""", params)
        tables: dict[tuple[str, str], Table] = {}
        for sch, name, typ, col, ctype, _, is_pk, nullable in cur.fetchall():
            t = tables.setdefault((sch, name), Table(name, [], None, schema=sch,
                                                     kind="view" if typ.strip() == "V" else "table"))
            t.columns.append(Column(col, ctype.upper(), bool(is_pk), not nullable))
        cur.execute("""
            SELECT s.name, t.name, SUM(p.rows) FROM sys.tables t
            JOIN sys.schemas s ON s.schema_id = t.schema_id
            JOIN sys.partitions p ON p.object_id = t.object_id AND p.index_id IN (0, 1)
            GROUP BY s.name, t.name""")
        for sch, name, rows in cur.fetchall():
            if (sch, name) in tables:
                tables[(sch, name)].row_count = int(rows)
        cur.execute("""
            SELECT ps.name, pt.name, pc.name, rs.name, rt.name, rc.name
            FROM sys.foreign_key_columns f
            JOIN sys.tables pt ON pt.object_id = f.parent_object_id
            JOIN sys.schemas ps ON ps.schema_id = pt.schema_id
            JOIN sys.columns pc ON pc.object_id = f.parent_object_id AND pc.column_id = f.parent_column_id
            JOIN sys.tables rt ON rt.object_id = f.referenced_object_id
            JOIN sys.schemas rs ON rs.schema_id = rt.schema_id
            JOIN sys.columns rc ON rc.object_id = f.referenced_object_id AND rc.column_id = f.referenced_column_id""")
        for ps, pt, pc, rs, rt, rc in cur.fetchall():
            if (ps, pt) in tables:
                tables[(ps, pt)].foreign_keys.append((pc, f"{rs}.{rt}", rc))
        result = list(tables.values())[:MAX_TABLES]
        if sample_rows:
            for t in result[:MAX_SAMPLED]:
                try:
                    cur.execute(sample_rows_sql(self.engine, f"[{t.schema}].[{t.name}]", sample_rows))
                    t.sample_rows = [tuple(r) for r in cur.fetchall()]
                except Exception:  # noqa: BLE001 - permissions on one table shouldn't break all
                    conn.rollback()
        cur.close()
        return result


MAX_TABLES = 200
MAX_SAMPLED = 60


_HINTS = {  # most specific first
    "certificate": "The server's TLS certificate isn't trusted. For a local/dev server tick "
                   "'Trust server certificate', or install the server's CA certificate.",
    "(4060)": "The database name is wrong, or this login has no access to it.",
    "(40615)": "Azure SQL firewall: add your client IP to the server's firewall rules.",
    "(18452)": "Windows authentication isn't available here — use SQL or Entra ID sign-in.",
    "(18456)": "Login failed — check the username/password and that this sign-in method is enabled.",
    "HYT00": "Timed out connecting — check the server name, port and firewall.",
    "08001": "Server not found or not reachable — check the server name, port, firewall and "
             "that TCP/IP is enabled.",
}


def _clean_odbc_error(e) -> str:
    """First meaningful driver message (no vendor prefixes or duplicate noise) + a hint."""
    raw = " ".join(str(a) for a in e.args[1:] if a) if len(e.args) > 1 else str(e)
    msgs = []
    for piece in raw.split(";"):
        m = re_prefix.sub("", piece).strip()
        m = m.replace("(SQLDriverConnect)", "").strip()
        if m and "Invalid connection string attribute" not in m and m not in msgs:
            msgs.append(m)
    msg = msgs[0] if msgs else raw
    hint = next((h for k, h in _HINTS.items() if k.lower() in raw.lower()), "")
    return f"{msg}{' — ' + hint if hint else ''}"


import re as _re  # noqa: E402

re_prefix = _re.compile(r"\[[^\]]*\]\s*")
