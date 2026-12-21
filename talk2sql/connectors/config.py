"""Connection settings and the catalogue of engines + authentication methods.

The UI builds its forms from ENGINES, so adding an auth method here is enough to show it.
Secrets are excluded from repr() so they never end up in logs or error messages.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class ConnectionConfig:
    engine: str                     # sqlserver | azuresql | postgres | oracle
    auth: str                       # key of an AuthMethod for that engine
    host: str = ""
    port: int | None = None
    database: str = ""
    username: str = ""
    password: str = field(default="", repr=False)

    # SQL Server / Azure SQL
    odbc_driver: str = ""           # blank = newest installed "ODBC Driver xx for SQL Server"
    encrypt: str = "yes"            # yes | no | strict (strict needs ODBC Driver 18)
    trust_server_certificate: bool = False
    read_only_intent: bool = False  # ApplicationIntent=ReadOnly (routes to readable secondaries)
    client_id: str = ""             # service principal / user-assigned managed identity
    client_secret: str = field(default="", repr=False)
    tenant_id: str = ""

    # PostgreSQL
    sslmode: str = "prefer"
    sslrootcert: str = ""
    sslcert: str = ""
    sslkey: str = ""
    sslpassword: str = field(default="", repr=False)
    aws_region: str = ""
    krbsrvname: str = ""

    # Oracle
    service_name: str = ""
    sid: str = ""
    dsn: str = ""                   # full DSN / TNS alias / Easy Connect string (overrides host)
    config_dir: str = ""            # folder with tnsnames.ora (and wallet files)
    wallet_location: str = ""
    wallet_password: str = field(default="", repr=False)
    oracle_client_dir: str = ""     # Instant Client folder, for thick-mode auth methods

    # Tokens (Entra ID / OAuth2 / IAM) pasted by the user instead of fetched automatically
    access_token: str = field(default="", repr=False)

    # Behaviour
    schemas: str = ""               # comma-separated schemas to include (blank = all user schemas)
    include_sample_rows: bool = False
    connect_timeout: int = 15

    def schema_list(self) -> list[str]:
        return [s.strip() for s in self.schemas.split(",") if s.strip()]

    def describe(self) -> str:
        """Short, secret-free description for the UI."""
        eng = ENGINES[self.engine].label
        where = self.dsn or self.host or "local"
        if self.port and not self.dsn:
            where += f":{self.port}"
        db = self.database or self.service_name or self.sid
        who = self.username or self.client_id or ENGINES[self.engine].auth(self.auth).short
        return f"{eng} · {who} @ {where}" + (f" / {db}" if db else "")


# ------------------------------------------------------------------ form catalogue
@dataclass(frozen=True)
class Field:
    key: str
    label: str
    kind: str = "text"              # text | password | int | select | bool | path | textarea
    default: object = ""
    help: str = ""
    placeholder: str = ""
    options: tuple = ()
    required: bool = False


@dataclass(frozen=True)
class AuthMethod:
    key: str
    label: str
    short: str
    fields: tuple[str, ...] = ()
    help: str = ""
    package: str = ""               # extra pip package it needs, if any


@dataclass(frozen=True)
class Engine:
    key: str
    label: str
    dialect: str                    # sqlglot dialect
    default_port: int | None
    connection_fields: tuple[str, ...]
    advanced_fields: tuple[str, ...]
    auth_methods: tuple[AuthMethod, ...]
    help: str = ""

    def auth(self, key: str) -> AuthMethod:
        for a in self.auth_methods:
            if a.key == key:
                return a
        raise KeyError(f"Unknown auth method '{key}' for {self.label}")


FIELDS: dict[str, Field] = {f.key: f for f in [
    Field("host", "Server / host", required=True,
          placeholder="localhost, (localdb)\\MSSQLLocalDB, SERVER\\INSTANCE, db.example.com"),
    Field("port", "Port", "int", None, "Leave blank for the default port or a named instance."),
    Field("database", "Database", placeholder="e.g. hospital"),
    Field("username", "Username"),
    Field("password", "Password", "password"),
    Field("odbc_driver", "ODBC driver", "text", "",
          "Blank = newest installed 'ODBC Driver xx for SQL Server'."),
    Field("encrypt", "Encrypt", "select", "yes", "Azure SQL requires encryption.",
          options=("yes", "no", "strict")),
    Field("trust_server_certificate", "Trust server certificate", "bool", False,
          "Only for local/dev servers with self-signed certificates."),
    Field("read_only_intent", "ApplicationIntent=ReadOnly", "bool", False,
          "Route to a readable secondary replica (Always On / Business Critical)."),
    Field("client_id", "Client (application) ID", placeholder="00000000-0000-0000-0000-000000000000"),
    Field("client_secret", "Client secret", "password"),
    Field("tenant_id", "Tenant ID", help="Optional. Directory (tenant) ID."),
    Field("access_token", "Access token", "textarea", "",
          "Optional. Paste a token; leave blank to fetch one automatically."),
    Field("sslmode", "SSL mode", "select", "prefer", "verify-full is the safest for remote servers.",
          options=("disable", "allow", "prefer", "require", "verify-ca", "verify-full")),
    Field("sslrootcert", "CA certificate file", "path", "", "Server CA bundle (for verify-ca / verify-full)."),
    Field("sslcert", "Client certificate file", "path", "", required=True),
    Field("sslkey", "Client key file", "path", "", required=True),
    Field("sslpassword", "Key password", "password", "", "Only if the private key is encrypted."),
    Field("aws_region", "AWS region", placeholder="ap-south-1", required=True),
    Field("krbsrvname", "Kerberos service name", help="Usually 'postgres'.", default="postgres"),
    Field("service_name", "Service name", placeholder="FREEPDB1, ORCLPDB1, xxx_high"),
    Field("sid", "SID", help="Only for old databases without a service name."),
    Field("dsn", "DSN / TNS alias / Easy Connect", placeholder="mydb_high  or  host:1521/service",
          help="Overrides host, port and service name."),
    Field("config_dir", "Config folder (tnsnames.ora)", "path"),
    Field("wallet_location", "Wallet folder", "path", "", "Folder with ewallet.pem / cwallet.sso."),
    Field("wallet_password", "Wallet password", "password"),
    Field("oracle_client_dir", "Oracle Instant Client folder", "path", "",
          "Needed for external / OS / Kerberos authentication (thick mode)."),
    Field("schemas", "Schemas to include", "text", "",
          "Comma-separated. Blank = all user schemas (Oracle: your own schema)."),
    Field("include_sample_rows", "Send 3 sample rows per table to Gemini", "bool", False,
          "Improves SQL for coded values, but shares data values with Google."),
    Field("connect_timeout", "Connect timeout (s)", "int", 15),
]}

_MSSQL_COMMON = ("host", "port", "database")
_MSSQL_ADV = ("odbc_driver", "encrypt", "trust_server_certificate", "read_only_intent", "schemas",
              "include_sample_rows", "connect_timeout")
_ENTRA = {
    "entra_password": AuthMethod(
        "entra_password", "Microsoft Entra ID – password", "Entra password",
        ("username", "password"),
        "Entra user (UPN) and password. Fails if the account requires MFA."),
    "entra_interactive": AuthMethod(
        "entra_interactive", "Microsoft Entra ID – interactive / MFA", "Entra MFA", ("username",),
        "Opens a Microsoft sign-in window on this computer (supports MFA). Username is optional."),
    "entra_integrated": AuthMethod(
        "entra_integrated", "Microsoft Entra ID – integrated", "Entra integrated", (),
        "Uses the signed-in Windows account on a domain-joined / Entra-joined machine."),
    "entra_sp": AuthMethod(
        "entra_sp", "Microsoft Entra ID – service principal", "Service principal",
        ("client_id", "client_secret"), "App registration client ID and secret."),
    "entra_msi": AuthMethod(
        "entra_msi", "Microsoft Entra ID – managed identity", "Managed identity", ("client_id",),
        "Runs on an Azure VM / App Service / AKS. Client ID only for a user-assigned identity."),
    "entra_default": AuthMethod(
        "entra_default", "Microsoft Entra ID – Azure CLI / environment (DefaultAzureCredential)",
        "Azure credential", ("access_token",),
        "Uses az login, AZURE_* environment variables, VS Code, workload or managed identity — "
        "or a pasted access token.", "azure-identity"),
}

ENGINES: dict[str, Engine] = {e.key: e for e in [
    Engine(
        "sqlserver", "SQL Server", "tsql", 1433, _MSSQL_COMMON, _MSSQL_ADV, (
            AuthMethod("windows", "Windows authentication (integrated)", "Windows",
                       (), "Signs in as the current Windows user. Works for LocalDB too."),
            AuthMethod("sql", "SQL Server authentication", "SQL login", ("username", "password")),
            *_ENTRA.values(),
        ),
        "On-premises or VM SQL Server, SQL Server Express and LocalDB. Needs Microsoft ODBC Driver 17/18."),
    Engine(
        "azuresql", "Azure SQL", "tsql", 1433, _MSSQL_COMMON, _MSSQL_ADV, (
            AuthMethod("sql", "SQL authentication", "SQL login", ("username", "password")),
            *_ENTRA.values(),
        ),
        "Azure SQL Database, Managed Instance, Synapse SQL and Fabric SQL endpoints."),
    Engine(
        "postgres", "PostgreSQL", "postgres", 5432,
        ("host", "port", "database"),
        ("sslmode", "sslrootcert", "schemas", "include_sample_rows", "connect_timeout"), (
            AuthMethod("password", "Password (SCRAM / MD5)", "Password", ("username", "password")),
            AuthMethod("passwordless", "No password: .pgpass, PGPASSWORD, trust or peer", "pgpass",
                       ("username",), "libpq looks up the password itself (pgpass file / env var)."),
            AuthMethod("client_cert", "SSL client certificate", "Client cert",
                       ("username", "sslcert", "sslkey", "sslpassword"),
                       "Certificate authentication (pg_hba 'cert'). Use sslmode verify-full."),
            AuthMethod("entra_token", "Microsoft Entra ID (Azure Database for PostgreSQL)", "Entra ID",
                       ("username", "access_token"),
                       "Username = Entra user/group/app name. Token fetched with "
                       "DefaultAzureCredential (az login …) unless pasted.", "azure-identity"),
            AuthMethod("aws_iam", "AWS IAM (RDS / Aurora)", "AWS IAM", ("username", "aws_region"),
                       "Generates an IAM auth token with your AWS credentials.", "boto3"),
            AuthMethod("kerberos", "Kerberos / GSSAPI", "Kerberos", ("username", "krbsrvname"),
                       "Uses your Kerberos ticket (kinit / Windows SSPI)."),
        ),
        "PostgreSQL 10+, including Azure Database for PostgreSQL, Amazon RDS/Aurora, Cloud SQL, Supabase, Neon."),
    Engine(
        "oracle", "Oracle", "oracle", 1521,
        ("host", "port", "service_name", "sid", "dsn"),
        ("config_dir", "schemas", "include_sample_rows", "connect_timeout"), (
            AuthMethod("password", "Username and password", "Password", ("username", "password")),
            AuthMethod("wallet", "Wallet / mTLS (Autonomous Database)", "Wallet",
                       ("username", "password", "config_dir", "wallet_location", "wallet_password"),
                       "Unzip the ADB wallet; DSN is an alias like mydb_high."),
            AuthMethod("token", "OAuth2 access token (Microsoft Entra ID / OCI)", "Token",
                       ("access_token",),
                       "Paste an OAuth2 database access token. Needs a TLS (tcps) connection, "
                       "e.g. Autonomous Database or a database configured for Entra ID."),
            AuthMethod("external", "External: OS / Kerberos / wallet credentials", "External",
                       ("oracle_client_dir",),
                       "No password in the app. Needs Oracle Instant Client (thick mode)."),
        ),
        "Oracle Database 12.1+ including Autonomous Database and Oracle Free. Pure-Python driver."),
]}
