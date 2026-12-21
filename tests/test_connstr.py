"""Connection-string parsing for SQL Server, Azure SQL, PostgreSQL and Oracle."""

import pytest

from talk2sql.connectors import ConnectionFailed, parse_connection_string as parse
from talk2sql.connectors.connstr import detect_engine, split_kv, split_libpq
from talk2sql.connectors.oracle import build_connect_params
from talk2sql.connectors.postgres import build_conninfo
from talk2sql.connectors.sqlserver import build_connection_string

DRV = "ODBC Driver 18 for SQL Server"

# ------------------------------------------------------------------ splitting
def test_split_kv_quoting():
    d = split_kv("Server=h;Pwd={a;b}}c};User ID=\"x;y\";Password='it''s';Empty=;Initial Catalog = db ;")
    assert d == {"server": "h", "pwd": "a;b}c", "userid": "x;y", "password": "it's", "empty": "",
                 "initialcatalog": "db"}


def test_split_libpq_keeps_windows_paths():
    d = split_libpq(r"sslcert='C:\certs\client.crt' sslkey=C:\certs\client.key password='a\\b'")
    assert d == {"sslcert": r"C:\certs\client.crt", "sslkey": r"C:\certs\client.key", "password": "a\\b"}


def test_split_libpq_quoting():
    assert split_libpq("host=h password='a b\\'c' dbname = x") == {"host": "h", "password": "a b'c",
                                                                    "dbname": "x"}


# ------------------------------------------------------------------ SQL Server / Azure SQL
AZURE_PORTAL = ("Data Source=tcp:sql-dp800-dinesh.database.windows.net,1433;Initial Catalog=ShopKartLab;"
                "Persist Security Info=False;Pooling=False;MultipleActiveResultSets=False;Connect Timeout=30;"
                "Encrypt=True;TrustServerCertificate=False;Authentication=ActiveDirectoryDefault;"
                "Command Timeout=0")


def test_azure_portal_string_with_active_directory_default():
    c = parse(AZURE_PORTAL)
    assert (c.engine, c.auth, c.host, c.port, c.database) == \
        ("azuresql", "entra_default", "sql-dp800-dinesh.database.windows.net", 1433, "ShopKartLab")
    assert c.encrypt == "yes" and not c.trust_server_certificate and c.connect_timeout == 30
    cs = build_connection_string(c, DRV)
    assert "Server=tcp:sql-dp800-dinesh.database.windows.net,1433;" in cs and "Database={ShopKartLab}" in cs


@pytest.mark.parametrize("value,auth", [
    ("SqlPassword", "sql"), ("Active Directory Password", "entra_password"),
    ("ActiveDirectoryPassword", "entra_password"), ("ActiveDirectoryInteractive", "entra_interactive"),
    ("Active Directory Integrated", "entra_integrated"),
    ("ActiveDirectoryServicePrincipal", "entra_sp"), ("Active Directory Managed Identity", "entra_msi"),
    ("ActiveDirectoryMSI", "entra_msi"), ("ActiveDirectoryDefault", "entra_default"),
    ("Active Directory Workload Identity", "entra_default"),
])
def test_every_authentication_keyword(value, auth):
    c = parse(f"Server=tcp:s.database.windows.net,1433;Database=d;User ID=u;Password=p;Authentication={value}")
    assert c.engine == "azuresql" and c.auth == auth
    build_connection_string(c, DRV) if auth not in ("entra_default",) else None


def test_service_principal_and_managed_identity_ids():
    c = parse("Server=s.database.windows.net;Database=d;Authentication=ActiveDirectoryServicePrincipal;"
              "User Id=app-id;Password=sec")
    assert (c.client_id, c.client_secret, c.username, c.password) == ("app-id", "sec", "", "")
    c = parse("Server=s.database.windows.net;Database=d;Authentication=Active Directory Managed Identity;"
              "User Id=mi-id")
    assert c.client_id == "mi-id" and not c.username


def test_device_code_is_explained():
    with pytest.raises(ConnectionFailed, match="DeviceCodeFlow"):
        parse("Server=s.database.windows.net;Authentication=ActiveDirectoryDeviceCodeFlow")


def test_unknown_authentication():
    with pytest.raises(ConnectionFailed, match="isn't recognised"):
        parse("Server=h;Authentication=Magic")


@pytest.mark.parametrize("text", [
    r"Server=(localdb)\MSSQLLocalDB;Database=demo;Integrated Security=True",
    r"Data Source=.\SQLEXPRESS;Initial Catalog=demo;Integrated Security=SSPI",
    "Driver={ODBC Driver 17 for SQL Server};Server=host;Database=demo;Trusted_Connection=yes",
    "jdbc:sqlserver://host:1433;databaseName=demo;integratedSecurity=true",
    "mssql+pyodbc://host/demo?driver=ODBC+Driver+18+for+SQL+Server",
])
def test_windows_auth_forms(text):
    c = parse(text)
    assert c.engine == "sqlserver" and c.auth == "windows" and c.database == "demo"


def test_integrated_on_azure_means_entra_integrated():
    assert parse("Server=s.database.windows.net;Database=d;Integrated Security=true").auth == "entra_integrated"


def test_sql_login_on_prem_with_options():
    c = parse("Server=192.168.10.119,1444;Database=Sales;User Id=reader;Password=p;Encrypt=Mandatory;"
              "TrustServerCertificate=True;ApplicationIntent=ReadOnly;Connection Timeout=20", "sqlserver")
    assert (c.engine, c.auth, c.host, c.port, c.username, c.password) == \
        ("sqlserver", "sql", "192.168.10.119", 1444, "reader", "p")
    assert c.encrypt == "yes" and c.trust_server_certificate and c.read_only_intent and c.connect_timeout == 20


def test_named_instance_and_strict_encrypt():
    c = parse(r"Server=tcp:SRV01\PROD;Database=d;UID=u;PWD=p;Encrypt=Strict")
    assert c.host == r"SRV01\PROD" and c.encrypt == "strict"


def test_odbc_string_with_driver_and_braced_password():
    c = parse("Driver={ODBC Driver 17 for SQL Server};Server=h;Database=d;Uid=u;Pwd={p;}}w};Encrypt=no")
    assert c.odbc_driver == "ODBC Driver 17 for SQL Server" and c.password == "p;}w" and c.encrypt == "no"


def test_jdbc_sqlserver():
    c = parse("jdbc:sqlserver://srv.database.windows.net:1433;database=db;user=u@x.com;password=p;"
              "encrypt=true;trustServerCertificate=false;authentication=ActiveDirectoryPassword;loginTimeout=25")
    assert (c.engine, c.auth, c.host, c.port, c.database, c.username, c.connect_timeout) == \
        ("azuresql", "entra_password", "srv.database.windows.net", 1433, "db", "u@x.com", 25)
    c = parse("jdbc:sqlserver://host;instanceName=PROD;databaseName=d;user=u;password=p")
    assert c.host == r"host\PROD"


def test_sqlalchemy_mssql_url_and_odbc_connect():
    c = parse("mssql+pyodbc://u:p%40ss@host:1433/db?driver=ODBC+Driver+18+for+SQL+Server&TrustServerCertificate=yes")
    assert (c.username, c.password, c.port, c.database, c.odbc_driver) == \
        ("u", "p@ss", 1433, "db", DRV) and c.trust_server_certificate
    c = parse("mssql+pyodbc:///?odbc_connect=Driver%3D%7BODBC+Driver+18+for+SQL+Server%7D%3BServer%3Dh%3B"
              "Database%3Dd%3BUID%3Du%3BPWD%3Dp")
    assert (c.host, c.database, c.username, c.password) == ("h", "d", "u", "p")


def test_quoted_whole_string_and_missing_server():
    assert parse('"Server=h;Database=d;Integrated Security=true"').host == "h"
    with pytest.raises(ConnectionFailed, match="no Server"):
        parse("Database=d;User ID=u;Password=p", "sqlserver")


# ------------------------------------------------------------------ PostgreSQL
@pytest.mark.parametrize("text", [
    "postgresql://reader:p%40ss@db.example.com:5433/sales?sslmode=verify-full&sslrootcert=/ca.pem",
    "postgres://reader:p%40ss@db.example.com:5433/sales?sslmode=verify-full&sslrootcert=/ca.pem",
    "postgresql+psycopg://reader:p%40ss@db.example.com:5433/sales?sslmode=verify-full&sslrootcert=/ca.pem",
    "host=db.example.com port=5433 dbname=sales user=reader password=p@ss sslmode=verify-full sslrootcert=/ca.pem",
    "Host=db.example.com;Port=5433;Database=sales;Username=reader;Password=p@ss;SSL Mode=VerifyFull;"
    "Root Certificate=/ca.pem",
    "jdbc:postgresql://db.example.com:5433/sales?user=reader&password=p%40ss&sslmode=verify-full&sslrootcert=/ca.pem",
])
def test_postgres_formats(text):
    c = parse(text)
    assert (c.engine, c.auth, c.host, c.port, c.database, c.username, c.password, c.sslmode, c.sslrootcert) == \
        ("postgres", "password", "db.example.com", 5433, "sales", "reader", "p@ss", "verify-full", "/ca.pem")
    assert build_conninfo(c)["password"] == "p@ss"


def test_postgres_client_cert_kerberos_and_passwordless():
    c = parse("host=h dbname=d user=certuser sslcert=/c.crt sslkey=/c.key sslmode=verify-full")
    assert c.auth == "client_cert" and c.sslcert == "/c.crt"
    assert parse("Host=h;Database=d;Username=u;Integrated Security=true").auth == "kerberos"
    assert parse("postgresql://u@h/d?krbsrvname=pg").auth == "kerberos"
    c = parse("postgresql://u@h/d")
    assert c.auth == "passwordless" and "password" not in build_conninfo(c)


def test_postgres_jdbc_ssl_true_and_multi_host():
    assert parse("jdbc:postgresql://h/d?user=u&password=p&ssl=true").sslmode == "require"
    c = parse("postgresql://u:p@h1:5432,h2:5433/d")
    assert (c.host, c.port) == ("h1", 5432)


def test_postgres_azure_host_is_not_azure_sql():
    c = parse("postgresql://admin:p@myserver.postgres.database.azure.com:5432/postgres?sslmode=require")
    assert c.engine == "postgres"


# ------------------------------------------------------------------ Oracle
@pytest.mark.parametrize("text,dsn", [
    ("demo/pw@localhost:1521/FREEPDB1", "localhost:1521/FREEPDB1"),
    ("demo/pw@//localhost:1521/FREEPDB1", "localhost:1521/FREEPDB1"),
    ("jdbc:oracle:thin:demo/pw@//localhost:1521/FREEPDB1", "localhost:1521/FREEPDB1"),
    ("Data Source=localhost:1521/FREEPDB1;User Id=demo;Password=pw;", "localhost:1521/FREEPDB1"),
    ("demo/pw@tcps://adb.ap-mumbai-1.oraclecloud.com:1522/x_high.adb.oraclecloud.com",
     "tcps://adb.ap-mumbai-1.oraclecloud.com:1522/x_high.adb.oraclecloud.com"),
])
def test_oracle_password_forms(text, dsn):
    c = parse(text)
    assert (c.engine, c.auth, c.username, c.password, c.dsn) == ("oracle", "password", "demo", "pw", dsn)
    assert build_connect_params(c)["dsn"] == dsn


def test_oracle_jdbc_sid_and_no_user():
    c = parse("jdbc:oracle:thin:@db.example.com:1521:ORCL")
    assert (c.host, c.port, c.sid, c.username, c.auth) == ("db.example.com", 1521, "ORCL", "", "password")


def test_oracle_external_and_wallet():
    assert parse("/@mydb_high").auth == "external"
    assert parse("Data Source=mydb_high;User Id=/;", "oracle").auth == "external"
    c = parse("Data Source=mydb_high;User Id=admin;Password=p;TNS_ADMIN=C:\\wallet;Wallet_Location=C:\\wallet", "oracle")
    assert c.auth == "wallet" and c.config_dir == "C:\\wallet" and c.wallet_location == "C:\\wallet"


def test_oracle_descriptor_and_url():
    c = parse("(DESCRIPTION=(ADDRESS=(PROTOCOL=TCP)(HOST=h)(PORT=1521))(CONNECT_DATA=(SERVICE_NAME=S)))")
    assert c.engine == "oracle" and c.dsn.startswith("(DESCRIPTION")
    c = parse("oracle+oracledb://demo:pw@h:1521/?service_name=FREEPDB1")
    assert (c.host, c.port, c.service_name, c.username) == ("h", 1521, "FREEPDB1", "demo")


# ------------------------------------------------------------------ detection
@pytest.mark.parametrize("text,hint,engine", [
    (AZURE_PORTAL, "postgres", "azuresql"),                                      # obvious wins over tab
    ("Data Source=h:1521/S;User Id=u;Password=p", None, "oracle"),               # '/' in Data Source
    ("Data Source=SRV01;User Id=u;Password=p", "sqlserver", "sqlserver"),        # ambiguous -> tab
    ("Data Source=ALIAS;User Id=u;Password=p", "oracle", "oracle"),
    ("Host=h;Database=d;Username=u", "sqlserver", "postgres"),
    ("host=h dbname=d", None, "postgres"),
    ("Server=h;Database=d;Trusted_Connection=yes", "azuresql", "azuresql"),
])
def test_detect_engine(text, hint, engine):
    assert detect_engine(text, hint) == engine


def test_empty_and_garbage():
    with pytest.raises(ConnectionFailed):
        parse("   ")
    with pytest.raises(ConnectionFailed):
        parse("Server=h;justtext", "sqlserver")
