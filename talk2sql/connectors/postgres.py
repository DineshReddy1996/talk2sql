"""PostgreSQL via psycopg 3 (libpq). Works with Azure Database for PostgreSQL, RDS/Aurora,
Cloud SQL, Supabase, Neon …

Authentication:
  password      SCRAM-SHA-256 / MD5 password
  passwordless  libpq finds it: ~/.pgpass (%APPDATA%\\postgresql\\pgpass.conf), PGPASSWORD,
                trust or peer
  client_cert   SSL client certificate (sslcert / sslkey [/ sslpassword])
  entra_token   Microsoft Entra ID token as the password (Azure Database for PostgreSQL)
  aws_iam       RDS IAM auth token as the password (boto3)
  kerberos      GSSAPI / SSPI with krbsrvname
"""

from __future__ import annotations

from ..db import Column, Table
from .base import ConnectionFailed, ServerDatabase, sample_rows_sql

AZURE_PG_SCOPE = "https://ossrdbms-aad.database.windows.net/.default"
_STRONG_SSL = ("require", "verify-ca", "verify-full")


def build_conninfo(cfg, *, token_provider=None) -> dict:
    """Keyword arguments for psycopg.connect(). token_provider(cfg) -> str is used for
    Entra ID / IAM so tests can inject a fake."""
    if not (cfg.host or "").strip():
        raise ConnectionFailed("Enter the host name.")
    kw = {"host": cfg.host.strip(), "port": int(cfg.port or 5432), "dbname": cfg.database or None,
          "user": cfg.username or None, "connect_timeout": int(cfg.connect_timeout or 15),
          "application_name": "talk2sql", "sslmode": cfg.sslmode or "prefer"}
    if cfg.sslrootcert:
        kw["sslrootcert"] = cfg.sslrootcert
    a = cfg.auth
    if a == "password":
        if not cfg.password:
            raise ConnectionFailed("Enter the password.")
        kw["password"] = cfg.password
    elif a == "passwordless":
        pass
    elif a == "client_cert":
        if not (cfg.sslcert and cfg.sslkey):
            raise ConnectionFailed("Choose the client certificate and key files.")
        kw.update(sslcert=cfg.sslcert, sslkey=cfg.sslkey)
        if cfg.sslpassword:
            kw["sslpassword"] = cfg.sslpassword
        if kw["sslmode"] not in _STRONG_SSL:
            kw["sslmode"] = "verify-full" if cfg.sslrootcert else "require"
    elif a == "entra_token":
        if not cfg.username:
            raise ConnectionFailed("Enter the Entra user, group or application name as username.")
        kw["password"] = (token_provider or entra_token)(cfg)
        if kw["sslmode"] not in _STRONG_SSL:
            kw["sslmode"] = "require"
    elif a == "aws_iam":
        if not (cfg.username and cfg.aws_region):
            raise ConnectionFailed("Enter the database username and AWS region.")
        kw["password"] = (token_provider or aws_iam_token)(cfg)
        if kw["sslmode"] not in _STRONG_SSL:
            kw["sslmode"] = "require"
    elif a == "kerberos":
        kw["krbsrvname"] = cfg.krbsrvname or "postgres"
        kw["gssencmode"] = "prefer"
    else:
        raise ConnectionFailed(f"Unsupported authentication method: {a}")
    return {k: v for k, v in kw.items() if v not in (None, "")}


def entra_token(cfg) -> str:
    from .sqlserver import get_entra_token
    return get_entra_token(cfg, AZURE_PG_SCOPE)


def aws_iam_token(cfg) -> str:
    try:
        import boto3
    except ImportError as e:
        raise ConnectionFailed("AWS IAM sign-in needs boto3: pip install boto3") from e
    try:
        rds = boto3.client("rds", region_name=cfg.aws_region)
        return rds.generate_db_auth_token(DBHostname=cfg.host, Port=int(cfg.port or 5432),
                                          DBUsername=cfg.username, Region=cfg.aws_region)
    except Exception as e:  # noqa: BLE001
        raise ConnectionFailed(f"Couldn't create an AWS IAM token (check your AWS credentials): {e}") from e


class PostgresDatabase(ServerDatabase):
    def _connect(self):
        try:
            import psycopg
        except ImportError as e:
            hint = (" On Windows this happens when the project folder path is very long — move it "
                    "to a shorter path such as C:\\code\\talk2sql.") if "too long" in str(e) else ""
            raise ConnectionFailed("The PostgreSQL driver could not be loaded — "
                                   f"pip install \"psycopg[binary]\" ({e}).{hint}") from e
        try:
            conn = psycopg.connect(**build_conninfo(self.cfg), autocommit=False)
        except psycopg.Error as e:
            raise ConnectionFailed(str(e).strip()) from e
        conn.read_only = True            # every transaction starts as BEGIN READ ONLY
        return conn

    def _begin_read_only(self, conn, cur, timeout_s: float) -> None:
        conn.read_only = True
        cur.execute(f"SET LOCAL statement_timeout = {int(timeout_s * 1000)}")

    def _version_sql(self) -> str:
        return "SELECT split_part(version(), ',', 1), current_user, current_database()"

    def _introspect(self, conn, sample_rows: int) -> list[Table]:
        cur = conn.cursor()
        schemas = self.cfg.schema_list()
        flt = " AND c.table_schema = ANY(%s)" if schemas else ""
        cur.execute(f"""
            SELECT c.table_schema, c.table_name, t.table_type, c.column_name,
                   CASE WHEN c.data_type = 'USER-DEFINED' THEN c.udt_name ELSE c.data_type END,
                   c.is_nullable
            FROM information_schema.columns c
            JOIN information_schema.tables t
              ON t.table_schema = c.table_schema AND t.table_name = c.table_name
            WHERE c.table_schema NOT IN ('pg_catalog', 'information_schema')
              AND c.table_schema NOT LIKE 'pg_toast%%' AND c.table_schema NOT LIKE 'pg_temp%%'{flt}
            ORDER BY c.table_schema, c.table_name, c.ordinal_position""",
                    [schemas] if schemas else None)
        tables: dict[tuple[str, str], Table] = {}
        for sch, name, ttype, col, ctype, nullable in cur.fetchall():
            t = tables.setdefault((sch, name), Table(
                name, [], None, schema=sch, kind="view" if "VIEW" in ttype else "table"))
            t.columns.append(Column(col, ctype.upper(), False, nullable == "NO"))
        cur.execute("""
            SELECT ns.nspname, cl.relname, a.attname
            FROM pg_constraint co
            JOIN pg_class cl ON cl.oid = co.conrelid
            JOIN pg_namespace ns ON ns.oid = cl.relnamespace
            JOIN pg_attribute a ON a.attrelid = co.conrelid AND a.attnum = ANY(co.conkey)
            WHERE co.contype = 'p'""")
        for sch, name, col in cur.fetchall():
            for c in tables.get((sch, name), Table("", [], None)).columns:
                if c.name == col:
                    c.pk = True
        cur.execute("""
            SELECT ns.nspname, cl.relname, a.attname, fns.nspname, fcl.relname, fa.attname
            FROM pg_constraint co
            JOIN pg_class cl ON cl.oid = co.conrelid
            JOIN pg_namespace ns ON ns.oid = cl.relnamespace
            JOIN pg_class fcl ON fcl.oid = co.confrelid
            JOIN pg_namespace fns ON fns.oid = fcl.relnamespace
            CROSS JOIN LATERAL unnest(co.conkey, co.confkey) AS k(col, fcol)
            JOIN pg_attribute a ON a.attrelid = co.conrelid AND a.attnum = k.col
            JOIN pg_attribute fa ON fa.attrelid = co.confrelid AND fa.attnum = k.fcol
            WHERE co.contype = 'f'""")
        for sch, name, col, fsch, fname, fcol in cur.fetchall():
            if (sch, name) in tables:
                tables[(sch, name)].foreign_keys.append((col, f"{fsch}.{fname}", fcol))
        cur.execute("""
            SELECT n.nspname, c.relname, c.reltuples::bigint
            FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE c.relkind IN ('r', 'p', 'm')""")
        for sch, name, est in cur.fetchall():
            if (sch, name) in tables and est is not None and est >= 0:
                tables[(sch, name)].row_count = int(est)
        result = list(tables.values())[:200]
        # Tables never ANALYZEd report -1: count small numbers of them exactly (bounded time).
        unknown = [t for t in result if t.kind == "table" and t.row_count is None][:40]
        for t in unknown:
            try:
                cur.execute("SET LOCAL statement_timeout = 2000")
                cur.execute(f'SELECT COUNT(*) FROM "{t.schema}"."{t.name}"')
                t.row_count = int(cur.fetchone()[0])
            except Exception:  # noqa: BLE001
                conn.rollback()
        if sample_rows:
            for t in result[:60]:
                try:
                    cur.execute(sample_rows_sql("postgres", f'"{t.schema}"."{t.name}"', sample_rows))
                    t.sample_rows = [tuple(r) for r in cur.fetchall()]
                except Exception:  # noqa: BLE001
                    conn.rollback()
        cur.close()
        return result
