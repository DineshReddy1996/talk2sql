"""Turn a pasted connection string into a ConnectionConfig, for every supported engine.

SQL Server / Azure SQL
    ADO.NET / SqlClient   Server=tcp:x.database.windows.net,1433;Initial Catalog=db;Authentication=ActiveDirectoryDefault
    ODBC                  Driver={ODBC Driver 18 for SQL Server};Server=host;Database=db;UID=u;PWD=p
    JDBC                  jdbc:sqlserver://host:1433;databaseName=db;authentication=ActiveDirectoryPassword
    URL (SQLAlchemy)      mssql+pyodbc://u:p@host:1433/db?driver=ODBC+Driver+18+for+SQL+Server
PostgreSQL
    URI                   postgresql://u:p@host:5432/db?sslmode=require
    libpq keywords        host=h port=5432 dbname=db user=u sslmode=verify-full
    Npgsql (.NET)         Host=h;Port=5432;Database=db;Username=u;Password=p;SSL Mode=Require
    JDBC                  jdbc:postgresql://h:5432/db?user=u&password=p&sslmode=require
Oracle
    SQL*Plus style        user/password@host:1521/service   ·   /@wallet_alias (external)
    Easy Connect / TNS    host:1521/service   ·   tcps://host:2484/service   ·   (DESCRIPTION=…)   ·   alias
    JDBC                  jdbc:oracle:thin:@//host:1521/service   ·   jdbc:oracle:thin:@host:1521:SID
    ODP.NET               Data Source=host:1521/service;User Id=u;Password=p
    URL (SQLAlchemy)      oracle+oracledb://u:p@host:1521/?service_name=svc

Keys we don't need (Pooling, MultipleActiveResultSets, Command Timeout …) are ignored. The query
timeout always stays talk2sql's own (10 s), even if the string says Command Timeout=0.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, unquote, urlsplit

from .base import ConnectionFailed
from .config import ConnectionConfig

AZURE_HOSTS = ("database.windows.net", "sql.azuresynapse.net", "datawarehouse.fabric.microsoft.com",
               "database.fabric.microsoft.com", "database.chinacloudapi.cn", "database.usgovcloudapi.net")

EXAMPLES = {
    "sqlserver": "Server=myhost,1433;Database=Sales;User ID=reader;Password=…;Encrypt=True;"
                 "TrustServerCertificate=True",
    "azuresql": "Server=tcp:myserver.database.windows.net,1433;Initial Catalog=Sales;"
                "Authentication=ActiveDirectoryDefault;Encrypt=True",
    "postgres": "postgresql://reader:…@myhost:5432/sales?sslmode=require",
    "oracle": "reader/…@myhost:1521/FREEPDB1",
}
FORMATS = {
    "sqlserver": "ADO.NET / SqlClient, ODBC, JDBC (jdbc:sqlserver://…) or mssql:// URL",
    "azuresql": "ADO.NET / SqlClient (as shown in the Azure portal), ODBC, JDBC or mssql:// URL",
    "postgres": "postgresql:// URI, libpq keywords (host=… dbname=…), Npgsql (Host=…;Database=…) or JDBC",
    "oracle": "user/password@host:port/service, Easy Connect, TNS descriptor or alias, JDBC, "
              "ODP.NET (Data Source=…;User Id=…) or oracle:// URL",
}

# SqlClient / ODBC / JDBC "Authentication=" values -> our auth methods
MSSQL_AUTH = {
    "sqlpassword": "sql",
    "activedirectorypassword": "entra_password",
    "activedirectoryinteractive": "entra_interactive",
    "activedirectoryintegrated": "entra_integrated",
    "activedirectoryserviceprincipal": "entra_sp",
    "activedirectorymanagedidentity": "entra_msi",
    "activedirectorymsi": "entra_msi",
    "activedirectorydefault": "entra_default",
    "activedirectoryworkloadidentity": "entra_default",
    "activedirectorydevicecodeflow": None,
    "notspecified": "",
}
PG_SSLMODES = {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}


# ------------------------------------------------------------------ low-level splitting
def _norm(key: str) -> str:
    return re.sub(r"[\s_\-]", "", key).lower()


def split_kv(text: str, sep: str = ";") -> dict[str, str]:
    """ADO.NET / ODBC / Npgsql style key=value pairs. Handles {braced;values}, "quoted" and
    'quoted' values (doubled quote = literal quote). Keys are normalised (lower case, no spaces)."""
    out: dict[str, str] = {}
    i, n = 0, len(text)
    while i < n:
        while i < n and (text[i] in sep or text[i].isspace()):
            i += 1
        if i >= n:
            break
        eq = text.find("=", i)
        if eq == -1:
            raise ConnectionFailed(f"Can't read '{text[i:i + 30]}…' — expected key=value pairs.")
        key = text[i:eq].strip()
        j = eq + 1
        while j < n and text[j] in " \t":
            j += 1
        if j < n and text[j] in "{\"'":
            close = "}" if text[j] == "{" else text[j]
            j += 1
            buf = []
            while j < n:
                if text[j] == close:
                    if j + 1 < n and text[j + 1] == close:      # escaped }} / "" / ''
                        buf.append(close)
                        j += 2
                        continue
                    j += 1
                    break
                buf.append(text[j])
                j += 1
            value = "".join(buf)
            end = text.find(sep, j)
            j = n if end == -1 else end
        else:
            end = text.find(sep, j)
            end = n if end == -1 else end
            value = text[j:end].strip()
            j = end
        if key:
            out[_norm(key)] = value
        i = j
    return out


def split_libpq(text: str) -> dict[str, str]:
    """libpq 'host=h port=5432 dbname=x' (space separated, 'single quoted' values, \\ escapes)."""
    out = {}
    for m in re.finditer(r"([A-Za-z_]+)\s*=\s*('(?:[^'\\]|\\.)*'|\S+)", text):
        v = m.group(2)
        if v.startswith("'"):
            # Only \' and \\ are escapes, so Windows paths like 'C:\certs\ca.crt' survive.
            v = re.sub(r"\\(['\\])", r"\1", v[1:-1])
        out[m.group(1).lower()] = v
    return out


def _first(d: dict, *keys: str, default: str = "") -> str:
    for k in keys:
        if d.get(k) not in (None, ""):
            return d[k]
    return default


def _truthy(v) -> bool:
    return str(v).strip().lower() in ("true", "yes", "1", "sspi", "mandatory", "strict", "on")


def _int(v) -> int | None:
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


def _netloc(netloc: str) -> tuple[str, str, str, int | None]:
    """user, password, host, port from a URL netloc. Tolerates several hosts (takes the first),
    [IPv6] and '@' inside the password."""
    creds, _, hostpart = netloc.rpartition("@")
    user, _, pw = creds.partition(":")
    hostpart = hostpart.split(",")[0]
    m = re.match(r"^\[([^\]]+)\](?::(\d+))?$", hostpart) or re.match(r"^([^:]*)(?::(\d+))?$", hostpart)
    host, port = (m.group(1), _int(m.group(2))) if m else (hostpart, None)
    return unquote(user), unquote(pw), unquote(host), port


# ------------------------------------------------------------------ engine detection
def detect_engine(text: str, hint: str | None = None) -> str:
    t = text.strip()
    low = t.lower()
    is_azure = any(h in low for h in AZURE_HOSTS)
    mssql = "azuresql" if is_azure else ("azuresql" if hint == "azuresql" else "sqlserver")
    if re.match(r"^(jdbc:)?postgres(ql)?(\+\w+)?:", low):
        return "postgres"
    if re.match(r"^(jdbc:oracle:|oracle(\+\w+)?://)", low):
        return "oracle"
    if re.match(r"^(jdbc:sqlserver:|mssql(\+\w+)?://|sqlserver://)", low):
        return mssql
    if is_azure:
        return "azuresql"
    if "(description" in low or re.match(r"^/@", t) or re.match(r"^tcps?://", low):
        return "oracle"
    if "=" not in t:                                       # user/pw@dsn, host:port/service, alias
        return "oracle" if hint in (None, "oracle") or "/" in t or "@" in t else hint
    if ";" not in t and re.search(r"(^|\s)(dbname|host|hostaddr|sslmode|user|port)\s*=", low):
        return "postgres"                                  # libpq keyword string
    d = split_kv(t)
    ds = d.get("datasource", "")
    scores = {
        "postgres": sum(k in d for k in ("host", "username", "sslmode", "searchpath", "rootcertificate",
                                         "kerberosservicename", "sslcertificate")),
        "oracle": sum(k in d for k in ("tnsadmin", "walletlocation", "dbaprivilege", "statementcachesize"))
        + (2 if re.search(r"\(description|/", ds.lower()) else 0)
        + (2 if d.get("userid", "").strip() == "/" else 0),
        "sqlserver": sum(k in d for k in (
            "server", "initialcatalog", "database", "address", "addr", "networkaddress",
            "trustservercertificate", "integratedsecurity", "trustedconnection", "authentication",
            "driver", "applicationintent", "encrypt", "multipleactiveresultsets", "uid", "pwd",
            "persistsecurityinfo", "multisubnetfailover")),
    }
    if "host" in d and "postgres" in scores:
        scores["postgres"] += 2
    hint_family = "sqlserver" if hint in ("sqlserver", "azuresql") else hint
    if hint_family and scores.get(hint_family, 0) > 0 and scores[hint_family] >= max(scores.values()):
        return mssql if hint_family == "sqlserver" else hint_family
    best = max(scores, key=scores.get)
    if scores[best] == 0:
        return hint or "sqlserver"
    return mssql if best == "sqlserver" else best


# ------------------------------------------------------------------ SQL Server / Azure SQL
def _mssql_from_dict(d: dict, engine: str) -> ConnectionConfig:
    server = _first(d, "server", "datasource", "address", "addr", "networkaddress", "servername")
    if not server:
        raise ConnectionFailed("The connection string has no Server / Data Source.")
    s = re.sub(r"^tcp:", "", server.strip(), flags=re.I)
    port = None
    if "," in s:
        s, p = s.rsplit(",", 1)
        port = _int(p)
    port = _int(d.get("portnumber")) or port
    if d.get("instancename") and "\\" not in s:
        s = f"{s}\\{d['instancename']}"
    cfg = ConnectionConfig(
        engine=engine, auth="sql", host=s.strip(), port=port,
        database=_first(d, "initialcatalog", "database", "databasename"),
        username=_first(d, "userid", "uid", "user", "username"),
        password=_first(d, "password", "pwd"))
    enc = d.get("encrypt")
    if enc is not None:
        e = enc.strip().lower()
        cfg.encrypt = "strict" if e == "strict" else ("yes" if _truthy(e) else "no")
    cfg.trust_server_certificate = _truthy(d.get("trustservercertificate", "false"))
    cfg.read_only_intent = d.get("applicationintent", "").strip().lower() == "readonly"
    if d.get("driver"):
        cfg.odbc_driver = d["driver"].strip().strip("{}")
    timeout = _int(_first(d, "connecttimeout", "connectiontimeout", "logintimeout", "timeout"))
    if timeout and timeout > 0:
        cfg.connect_timeout = timeout

    auth = _first(d, "authentication")
    if auth:
        key = _norm(auth)
        if key not in MSSQL_AUTH:
            raise ConnectionFailed(f"Authentication={auth} isn't recognised.")
        mapped = MSSQL_AUTH[key]
        if mapped is None:
            raise ConnectionFailed("Authentication=ActiveDirectoryDeviceCodeFlow can't be used from a web "
                                   "app — use ActiveDirectoryInteractive or ActiveDirectoryDefault.")
        cfg.auth = mapped or cfg.auth
    if not auth or MSSQL_AUTH.get(_norm(auth)) == "":
        if _truthy(_first(d, "integratedsecurity", "trustedconnection", default="false")):
            cfg.auth = "entra_integrated" if engine == "azuresql" else "windows"
    if cfg.auth == "entra_sp":
        cfg.client_id, cfg.client_secret = cfg.username, cfg.password
        cfg.username = cfg.password = ""
    elif cfg.auth == "entra_msi":
        cfg.client_id, cfg.username, cfg.password = cfg.username, "", ""
    elif cfg.auth in ("windows", "entra_integrated", "entra_default"):
        cfg.username = cfg.password = ""
    return cfg


def parse_mssql(text: str, engine: str = "sqlserver") -> ConnectionConfig:
    t = text.strip()
    low = t.lower()
    if low.startswith("jdbc:sqlserver:"):
        rest = re.sub(r"^jdbc:sqlserver://", "", t, flags=re.I)
        head, _, props = rest.partition(";")
        d = split_kv(props)
        m = re.match(r"^(.*?)(?::(\d+))?$", head)
        host, port = (m.group(1), m.group(2)) if m else (head, None)
        if host:
            d["server"] = host + (f",{port}" if port else "")
        return _mssql_from_dict(d, engine)
    if re.match(r"^(mssql(\+\w+)?|sqlserver)://", low):
        u = urlsplit(t)
        q = {_norm(k): v for k, v in parse_qsl(u.query, keep_blank_values=True)}
        if "odbcconnect" in q:
            return _mssql_from_dict(split_kv(q["odbcconnect"]), engine)
        user, pw, host, port = _netloc(u.netloc)
        d = dict(q)
        d["server"] = host + (f",{port}" if port else "")
        d["database"] = unquote(u.path.lstrip("/"))
        if user:
            d["uid"] = user
        if pw:
            d["pwd"] = pw
        if not user and "authentication" not in d:
            d.setdefault("trustedconnection", "yes")           # SQLAlchemy: no user = integrated
        return _mssql_from_dict(d, engine)
    return _mssql_from_dict(split_kv(t), engine)


# ------------------------------------------------------------------ PostgreSQL
def _pg_sslmode(v: str) -> str:
    v = re.sub(r"[\s_]", "", v).lower()
    v = {"verifyfull": "verify-full", "verifyca": "verify-ca"}.get(v, v)
    return v if v in PG_SSLMODES else "prefer"


def parse_postgres(text: str) -> ConnectionConfig:
    t = text.strip()
    low = t.lower()
    d: dict[str, str] = {}
    if re.match(r"^(jdbc:)?postgres(ql)?(\+\w+)?://", low):
        url = re.sub(r"^(jdbc:)?postgres(ql)?(\+\w+)?://", "postgresql://", t, flags=re.I)
        u = urlsplit(url)
        d = {k.lower(): v for k, v in parse_qsl(u.query, keep_blank_values=True)}
        user, pw, host, port = _netloc(u.netloc)
        d.setdefault("host", host)
        if port:
            d.setdefault("port", str(port))
        if u.path.strip("/"):
            d.setdefault("dbname", unquote(u.path.strip("/")))
        if user:
            d.setdefault("user", user)
        if pw:
            d.setdefault("password", pw)
        if low.startswith("jdbc:") and _truthy(d.get("ssl", "false")) and "sslmode" not in d:
            d["sslmode"] = "require"
    elif ";" in t:                                                  # Npgsql
        n = split_kv(t)
        d = {"host": _first(n, "host", "server"), "port": _first(n, "port"),
             "dbname": _first(n, "database", "db"),
             "user": _first(n, "username", "userid", "user", "userName".lower()),
             "password": _first(n, "password", "pwd"),
             "sslmode": _first(n, "sslmode"), "sslrootcert": _first(n, "rootcertificate"),
             "sslcert": _first(n, "sslcertificate"), "sslkey": _first(n, "sslkey"),
             "sslpassword": _first(n, "sslpassword"), "krbsrvname": _first(n, "kerberosservicename"),
             "connect_timeout": _first(n, "timeout"),
             "integrated": _first(n, "integratedsecurity")}
    else:
        d = split_libpq(t)
    host = _first(d, "host", "hostaddr").split(",")[0]
    if not host:
        raise ConnectionFailed("The connection string has no host.")
    cfg = ConnectionConfig(
        engine="postgres", auth="password", host=host, port=_int(str(d.get("port", "")).split(",")[0]),
        database=_first(d, "dbname", "database"), username=_first(d, "user", "username"),
        password=_first(d, "password"), sslrootcert=_first(d, "sslrootcert"),
        sslcert=_first(d, "sslcert"), sslkey=_first(d, "sslkey"), sslpassword=_first(d, "sslpassword"),
        krbsrvname=_first(d, "krbsrvname"))
    if d.get("sslmode"):
        cfg.sslmode = _pg_sslmode(d["sslmode"])
    timeout = _int(_first(d, "connect_timeout", "connecttimeout", "logintimeout"))
    if timeout and timeout > 0:
        cfg.connect_timeout = timeout
    if cfg.sslcert and cfg.sslkey and not cfg.password:
        cfg.auth = "client_cert"
    elif cfg.password:
        cfg.auth = "password"
    elif cfg.krbsrvname or d.get("gssencmode") == "require" or _truthy(d.get("integrated", "false")):
        cfg.auth = "kerberos"
    else:
        cfg.auth = "passwordless"          # .pgpass / PGPASSWORD / trust — or typed in the dialog
    if cfg.auth == "kerberos" and not cfg.krbsrvname:
        cfg.krbsrvname = "postgres"
    return cfg


# ------------------------------------------------------------------ Oracle
def parse_oracle(text: str) -> ConnectionConfig:
    s = text.strip()
    low = s.lower()
    user = pw = dsn = config_dir = wallet = ""
    external = False
    if re.match(r"^oracle(\+\w+)?://", low):
        u = urlsplit(re.sub(r"^oracle(\+\w+)?://", "oracle://", s, flags=re.I))
        q = {k.lower(): v for k, v in parse_qsl(u.query)}
        user, pw, host, port = _netloc(u.netloc)
        path = unquote(u.path.strip("/"))
        cfg = ConnectionConfig(engine="oracle", auth="password", host=host, port=port, username=user,
                               password=pw, service_name=q.get("service_name", ""),
                               sid="" if q.get("service_name") else path)
        if not (cfg.service_name or cfg.sid):
            raise ConnectionFailed("Add ?service_name=… (or a SID path) to the oracle:// URL.")
        return cfg
    if re.search(r"(?i)\bdata\s*source\s*=", s) and ";" in s:        # ODP.NET
        d = split_kv(s)
        user, pw, dsn = d.get("userid", ""), d.get("password", ""), d.get("datasource", "")
        config_dir, wallet = d.get("tnsadmin", ""), d.get("walletlocation", "")
        if user.strip() == "/":
            user, external = "", True
    else:
        jdbc = bool(re.match(r"^jdbc:oracle:", low))
        if jdbc:
            s = re.sub(r"^jdbc:oracle:(thin|oci\d*):", "", s, flags=re.I)
            if s.startswith("@"):
                s = s[1:]
        m = re.match(r"^([^@\s/]*)(?:/([^@]*))?@(.+)$", s)
        if m:
            user, pw, dsn = m.group(1), m.group(2) or "", m.group(3)
            external = not user and not pw
        else:
            dsn = s
    dsn = dsn.strip()
    if dsn.startswith("//"):
        dsn = dsn[2:]
    if not dsn:
        raise ConnectionFailed("The connection string has no database address (DSN).")
    cfg = ConnectionConfig(engine="oracle", auth="password", username=user, password=pw,
                           config_dir=config_dir, wallet_location=wallet)
    m = re.match(r"^([\w.\-]+):(\d+):([\w$#]+)$", dsn)                  # host:port:SID (JDBC)
    if m:
        cfg.host, cfg.port, cfg.sid = m.group(1), int(m.group(2)), m.group(3)
    else:
        cfg.dsn = dsn
    if external:
        cfg.auth = "external"
    elif wallet or (config_dir and "tcps" in dsn.lower()):
        cfg.auth = "wallet"
    return cfg


# ------------------------------------------------------------------ entry point
def parse_connection_string(text: str, engine_hint: str | None = None) -> ConnectionConfig:
    """Parse any supported connection string. engine_hint (the selected tab) settles strings
    that could belong to more than one engine (e.g. 'Data Source=…;User Id=…')."""
    t = (text or "").strip()
    if len(t) >= 2 and t[0] == t[-1] and t[0] in "\"'":
        t = t[1:-1].strip()
    if not t:
        raise ConnectionFailed("Paste a connection string.")
    engine = detect_engine(t, engine_hint)
    if engine in ("sqlserver", "azuresql"):
        return parse_mssql(t, engine)
    if engine == "postgres":
        return parse_postgres(t)
    return parse_oracle(t)
