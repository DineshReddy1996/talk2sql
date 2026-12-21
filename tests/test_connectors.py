"""Connector tests that need no database server: guard, auth → connection parameters, values."""

import datetime as dt
import struct
from decimal import Decimal

import pytest

from talk2sql.agent import NL2SQLAgent, system_prompt
from talk2sql.connectors import ENGINES, FIELDS, ConnectionConfig, ConnectionFailed, create
from talk2sql.connectors.base import Database, normalize_value
from talk2sql.connectors.oracle import build_connect_params, build_dsn
from talk2sql.connectors.postgres import build_conninfo
from talk2sql.connectors.sqlserver import (build_connection_string, pick_driver, token_struct,
                                           _clean_odbc_error)
from talk2sql.db import Column, QueryResult, Table, UnsafeQueryError, schema_prompt
from talk2sql.sqlguard import guard_sql

DRV = "ODBC Driver 18 for SQL Server"

# ------------------------------------------------------------------ read-only guard
SAFE = {
    "sqlserver": ["SELECT TOP (5) name FROM dbo.patients ORDER BY name",
                  "WITH x AS (SELECT 1 AS a) SELECT a FROM x",
                  "SELECT a FROM t UNION ALL SELECT b FROM u",
                  "SELECT CONVERT(char(7), d, 126) AS m, COUNT(*) AS n FROM t GROUP BY CONVERT(char(7), d, 126)",
                  "SELECT 'please DELETE FROM x; exec sp_who' AS note"],     # keywords inside a string
    "postgres": ["SELECT date_trunc('month', d)::date AS m, count(*) FROM public.t GROUP BY 1",
                 "SELECT name FROM t WHERE name ILIKE '%drop table%' LIMIT 5"],
    "oracle": ["SELECT name FROM hr.patients FETCH FIRST 5 ROWS ONLY",
               "SELECT TO_CHAR(d, 'YYYY-MM') m, COUNT(*) n FROM t GROUP BY TO_CHAR(d, 'YYYY-MM')"],
}
UNSAFE = {
    "sqlserver": ["DELETE FROM dbo.t", "UPDATE t SET a = 1", "SELECT * INTO new_t FROM t",
                  "SELECT 1; DROP TABLE t", "EXEC xp_cmdshell 'dir'", "EXEC sp_configure",
                  "SELECT * FROM OPENROWSET('SQLNCLI', 'x', 'select 1')", "WAITFOR DELAY '00:00:05'",
                  "TRUNCATE TABLE t", "MERGE INTO t USING u ON t.id = u.id WHEN MATCHED THEN DELETE;",
                  "CREATE TABLE x (a INT)", "GRANT SELECT ON t TO public"],
    "postgres": ["WITH d AS (DELETE FROM t RETURNING *) SELECT * FROM d", "SELECT * FROM t FOR UPDATE",
                 "SELECT pg_sleep(100)", "COPY t TO '/tmp/x'", "SELECT pg_read_file('/etc/passwd')",
                 "SELECT set_config('default_transaction_read_only', 'off', false)",
                 "SELECT * FROM dblink('host=x', 'select 1') AS t(a int)", "SET ROLE postgres"],
    "oracle": ["BEGIN DELETE FROM t; END;", "SELECT * FROM t FOR UPDATE",
               "SELECT dbms_random.value FROM dual", "SELECT utl_http.request('http://x') FROM dual",
               "INSERT INTO t VALUES (1)", "ALTER SESSION SET current_schema = sys"],
}


@pytest.mark.parametrize("engine,sql", [(e, s) for e, xs in SAFE.items() for s in xs])
def test_guard_allows_reads(engine, sql):
    guard_sql(sql, engine)


@pytest.mark.parametrize("engine,sql", [(e, s) for e, xs in UNSAFE.items() for s in xs])
def test_guard_blocks_writes(engine, sql):
    with pytest.raises(UnsafeQueryError):
        guard_sql(sql, engine)


# ------------------------------------------------------------------ catalogue
def test_every_engine_and_auth_field_is_defined():
    for eng in ENGINES.values():
        assert eng.auth_methods
        for k in eng.connection_fields + eng.advanced_fields:
            assert k in FIELDS, k
        for a in eng.auth_methods:
            for k in a.fields:
                assert k in FIELDS, (eng.key, a.key, k)


def test_expected_auth_methods():
    keys = lambda e: {a.key for a in ENGINES[e].auth_methods}  # noqa: E731
    assert {"windows", "sql", "entra_password", "entra_interactive", "entra_integrated",
            "entra_sp", "entra_msi", "entra_default"} <= keys("sqlserver")
    assert {"sql", "entra_password", "entra_interactive", "entra_integrated", "entra_sp",
            "entra_msi", "entra_default"} == keys("azuresql")
    assert {"password", "passwordless", "client_cert", "entra_token", "aws_iam", "kerberos"} == keys("postgres")
    assert {"password", "wallet", "token", "external"} == keys("oracle")


def test_secrets_not_in_repr_or_description():
    cfg = ConnectionConfig(engine="sqlserver", auth="sql", host="h", username="u",
                           password="S3cret!", client_secret="CS3cret", access_token="tok3n",
                           wallet_password="Wp", sslpassword="Kp")
    text = repr(cfg) + cfg.describe()
    for secret in ("S3cret!", "CS3cret", "tok3n", "Wp", "Kp"):
        assert secret not in text


# ------------------------------------------------------------------ SQL Server / Azure SQL
def mssql(auth, engine="sqlserver", **kw):
    base = dict(host="db.example.com", database="hospital")
    return build_connection_string(ConnectionConfig(engine=engine, auth=auth, **{**base, **kw}), DRV)


def test_windows_auth():
    cs = mssql("windows", host=r"(localdb)\MSSQLLocalDB")
    assert "Trusted_Connection=yes" in cs and r"Server=(localdb)\MSSQLLocalDB;" in cs
    assert "UID" not in cs and "PWD" not in cs


def test_sql_auth_quotes_special_characters():
    cs = mssql("sql", username="reader", password="pa;ss}w{rd=")
    assert "UID={reader}" in cs and "PWD={pa;ss}}w{rd=}" in cs


@pytest.mark.parametrize("auth,kw,expect", [
    ("entra_password", dict(username="a@b.com", password="p"), "Authentication=ActiveDirectoryPassword"),
    ("entra_interactive", dict(username="a@b.com"), "Authentication=ActiveDirectoryInteractive"),
    ("entra_integrated", {}, "Authentication=ActiveDirectoryIntegrated"),
    ("entra_sp", dict(client_id="app", client_secret="sec"), "Authentication=ActiveDirectoryServicePrincipal"),
    ("entra_msi", {}, "Authentication=ActiveDirectoryMsi"),
])
def test_entra_methods(auth, kw, expect):
    cs = mssql(auth, engine="azuresql", host="srv.database.windows.net", **kw)
    assert expect in cs
    assert "Server=tcp:srv.database.windows.net;" in cs
    assert "Trusted_Connection" not in cs


def test_entra_sp_and_msi_ids():
    assert "UID={app};PWD={sec}" in mssql("entra_sp", client_id="app", client_secret="sec")
    assert "UID={mi-client}" in mssql("entra_msi", client_id="mi-client")
    assert "UID" not in mssql("entra_msi")


def test_entra_default_uses_token_not_string():
    cs = mssql("entra_default", engine="azuresql")
    assert "Authentication" not in cs and "PWD" not in cs and "Trusted" not in cs


def test_token_struct_layout():
    raw = token_struct("abc")
    (n,) = struct.unpack("<I", raw[:4])
    assert n == 6 and raw[4:] == "abc".encode("utf-16-le")


def test_azure_forces_encryption_and_port_and_intent():
    cs = mssql("sql", engine="azuresql", username="u", password="p", encrypt="no", port=1444,
               read_only_intent=True)
    assert "Encrypt=yes" in cs and "Server=tcp:db.example.com,1444" in cs
    assert "ApplicationIntent=ReadOnly" in cs


def test_strict_encrypt_falls_back_on_driver_17():
    cfg = ConnectionConfig(engine="sqlserver", auth="windows", host="h", encrypt="strict")
    assert "Encrypt=yes" in build_connection_string(cfg, "ODBC Driver 17 for SQL Server")
    assert "Encrypt=strict" in build_connection_string(cfg, DRV)


@pytest.mark.parametrize("auth,kw,msg", [
    ("sql", dict(username="u"), "password"), ("sql", dict(password="p"), "username"),
    ("entra_sp", dict(client_id="x"), "client secret"), ("windows", dict(host=""), "server"),
])
def test_missing_values(auth, kw, msg):
    with pytest.raises(ConnectionFailed, match=msg):
        mssql(auth, **kw)


def test_pick_driver():
    assert pick_driver("", ["SQL Server", "ODBC Driver 17 for SQL Server", DRV]) == DRV
    assert pick_driver("", ["ODBC Driver 17 for SQL Server"]) == "ODBC Driver 17 for SQL Server"
    with pytest.raises(ConnectionFailed, match="not installed"):
        pick_driver("", ["SQL Server"])
    with pytest.raises(ConnectionFailed, match="not installed"):
        pick_driver("ODBC Driver 99 for SQL Server", [DRV])


def test_odbc_error_cleanup():
    class E(Exception):
        pass
    e = E("28000", "[28000] [Microsoft][ODBC Driver 18 for SQL Server][SQL Server]Login failed for "
          "user 'x'. (18456) (SQLDriverConnect); [28000] [Microsoft][ODBC Driver 18 for SQL Server]"
          "Invalid connection string attribute (0)")
    msg = _clean_odbc_error(e)
    assert msg.startswith("Login failed for user 'x'.") and "Invalid connection" not in msg
    assert "check the username/password" in msg


# ------------------------------------------------------------------ PostgreSQL
def pg(auth, **kw):
    base = dict(host="pg.example.com", database="hospital", username="reader")
    return build_conninfo(ConnectionConfig(engine="postgres", auth=auth, **{**base, **kw}),
                          token_provider=lambda c: "TOKEN")


def test_pg_password():
    kw = pg("password", password="pw")
    assert kw["password"] == "pw" and kw["port"] == 5432 and kw["sslmode"] == "prefer"
    assert kw["dbname"] == "hospital" and kw["user"] == "reader"
    with pytest.raises(ConnectionFailed):
        pg("password")


def test_pg_passwordless_sends_no_password():
    assert "password" not in pg("passwordless")


def test_pg_client_cert_upgrades_sslmode():
    kw = pg("client_cert", sslcert="c.crt", sslkey="c.key")
    assert kw["sslcert"] == "c.crt" and kw["sslkey"] == "c.key" and kw["sslmode"] == "require"
    assert pg("client_cert", sslcert="c", sslkey="k", sslrootcert="ca", sslmode="prefer")["sslmode"] == "verify-full"
    with pytest.raises(ConnectionFailed):
        pg("client_cert", sslcert="c.crt")


@pytest.mark.parametrize("auth,extra", [("entra_token", {}), ("aws_iam", dict(aws_region="ap-south-1"))])
def test_pg_token_auth(auth, extra):
    kw = pg(auth, **extra)
    assert kw["password"] == "TOKEN" and kw["sslmode"] == "require"


def test_pg_kerberos():
    kw = pg("kerberos")
    assert kw["krbsrvname"] == "postgres" and "password" not in kw


def test_pg_entra_uses_pasted_token():
    from talk2sql.connectors.postgres import entra_token
    assert entra_token(ConnectionConfig(engine="postgres", auth="entra_token", access_token=" t ")) == "t"


# ------------------------------------------------------------------ Oracle
def ora(auth, **kw):
    base = dict(host="ora.example.com", service_name="FREEPDB1")
    return build_connect_params(ConnectionConfig(engine="oracle", auth=auth, **{**base, **kw}))


def test_oracle_dsn_forms():
    c = lambda **kw: ConnectionConfig(engine="oracle", auth="password", **kw)  # noqa: E731
    assert build_dsn(c(host="h", service_name="S")) == "h:1521/S"
    assert build_dsn(c(host="h", port=1600, service_name="S")) == "h:1600/S"
    assert "(SID=ORCL)" in build_dsn(c(host="h", sid="ORCL"))
    assert build_dsn(c(host="h", service_name="S", dsn="mydb_high")) == "mydb_high"
    with pytest.raises(ConnectionFailed):
        build_dsn(c(host="h"))


def test_oracle_password_and_wallet():
    kw = ora("password", username="hr", password="pw")
    assert kw["user"] == "hr" and kw["dsn"] == "ora.example.com:1521/FREEPDB1"
    kw = ora("wallet", username="admin", password="pw", dsn="mydb_high", config_dir="/w",
             wallet_password="wp")
    assert kw["wallet_location"] == "/w" and kw["config_dir"] == "/w" and kw["wallet_password"] == "wp"
    with pytest.raises(ConnectionFailed, match="wallet"):
        ora("wallet", username="a", password="b")


def test_oracle_token_and_external():
    kw = ora("token", access_token="abc")
    assert kw["access_token"] == "abc" and "password" not in kw
    kw = ora("external")
    assert kw["externalauth"] is True and "user" not in kw


# ------------------------------------------------------------------ values & prompts
def test_normalize_value():
    assert normalize_value(Decimal("12.00")) == 12 and isinstance(normalize_value(Decimal("1.5")), float)
    assert normalize_value(dt.datetime(2025, 3, 1)) == "2025-03-01"
    assert normalize_value(dt.datetime(2025, 3, 1, 9, 30)) == "2025-03-01 09:30:00"
    assert normalize_value(dt.date(2025, 3, 1)) == "2025-03-01"
    assert normalize_value(b"\x00\x01") == "<2 bytes>"
    assert normalize_value(None) is None and normalize_value("x") == "x"


@pytest.mark.parametrize("engine,needle", [("sqlite", "strftime"), ("sqlserver", "TOP (n)"),
                                           ("azuresql", "TOP (n)"), ("postgres", "date_trunc"),
                                           ("oracle", "FETCH FIRST")])
def test_dialect_prompts(engine, needle):
    assert needle in system_prompt(engine)


def test_schema_prompt_with_schemas_views_and_unknown_counts():
    t = Table("patients", [Column("id", "INT", True, True)], None, schema="dbo", kind="view")
    text = schema_prompt([t])
    assert "VIEW dbo.patients" in text and "row count unknown" in text


def test_create_rejects_unknown_auth():
    with pytest.raises(KeyError):
        create(ConnectionConfig(engine="postgres", auth="windows"))


# ------------------------------------------------------------------ agent on a server database
class FakeServerDB(Database):
    engine, label = "sqlserver", "SQL Server"

    def __init__(self):
        self.queries = []

    key = "fake"

    def describe(self):
        return "fake"

    def introspect(self, *, sample_rows=0, refresh=False):
        return [Table("bills", [Column("amount_inr", "DECIMAL", False, True)], 10, schema="dbo")]

    def run_query(self, sql, *, max_rows=1000, timeout_s=10.0):
        self.queries.append(sql)
        if "LIMIT" in sql:
            raise RuntimeError("Incorrect syntax near 'LIMIT'.")
        return QueryResult(["total"], [(42,)], False, 1.0)


def test_agent_uses_tsql_prompt_and_self_corrects():
    seen = []

    def gen(system, prompt):
        seen.append((system, prompt))
        sql = "SELECT SUM(amount_inr) AS total FROM dbo.bills LIMIT 1" if len(seen) == 1 \
            else "SELECT TOP (1) SUM(amount_inr) AS total FROM dbo.bills"
        return dict(answerable=True, sql=sql, explanation="", chart_type="none", chart_x="",
                    chart_y="", follow_ups=[])

    db = FakeServerDB()
    ans = NL2SQLAgent(db, gen).ask("total?")
    assert ans.ok and ans.result.rows == [(42,)] and len(ans.attempts) == 2
    assert "SQL Server" in seen[0][0] and "TOP (n)" in seen[0][0]
    assert "TABLE dbo.bills" in seen[0][1] and "Incorrect syntax near 'LIMIT'" in seen[1][1]


def test_agent_does_not_self_correct_lost_connection():
    class Down(FakeServerDB):
        def run_query(self, sql, **kw):
            raise ConnectionFailed("server went away")

    calls = []

    def gen(system, prompt):
        calls.append(1)
        return dict(answerable=True, sql="SELECT 1 AS x", explanation="", chart_type="none",
                    chart_x="", chart_y="", follow_ups=[])

    ans = NL2SQLAgent(Down(), gen).ask("q")
    assert ans.error.startswith("Database connection failed") and len(calls) == 1
