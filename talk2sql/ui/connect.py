"""'Connect to a database' dialog: SQL Server, Azure SQL, PostgreSQL, Oracle.

The form is generated from talk2sql.connectors.config.ENGINES, so every engine shows only the
fields its chosen authentication method needs. Values can be pre-filled from environment
variables (T2S_ENGINE, T2S_AUTH, T2S_HOST, T2S_PASSWORD, …) so secrets can live in .env.
Credentials are kept only in this browser session's memory and are never written to disk.
"""

from __future__ import annotations

import dataclasses
import os

import streamlit as st

from ..connectors import ENGINES, FIELDS, ConnectionConfig, ConnectionFailed, connect
from ..connectors.connstr import EXAMPLES, FORMATS, parse_connection_string

ENGINE_ICONS = {"sqlserver": ":material/dns:", "azuresql": ":material/cloud:",
                "postgres": ":material/storage:", "oracle": ":material/database:"}
_CFG_FIELDS = {f.name for f in dataclasses.fields(ConnectionConfig)}


def _env_default(key: str, fallback=None):
    v = os.getenv(f"T2S_{key.upper()}")
    if v is None:
        return fallback
    f = FIELDS.get(key)
    if f and f.kind == "int":
        return int(v) if v.strip() else None
    if f and f.kind == "bool":
        return v.strip().lower() in ("1", "true", "yes", "on")
    return v


def _initial(key: str, prev: ConnectionConfig | None):
    if prev is not None and hasattr(prev, key):
        return getattr(prev, key)
    f = FIELDS[key]
    return _env_default(key, f.default)


def _widget(key: str, engine_key: str, prev: ConnectionConfig | None, container=st):
    f = FIELDS[key]
    eng = ENGINES[engine_key]
    wkey = f"cx_{key}"
    init = _initial(key, prev)
    label = f.label
    placeholder = f.placeholder or None
    help_ = f.help or None
    if key == "port":
        placeholder = f"{eng.default_port} (default)"
        return container.number_input(label, value=init, min_value=1, max_value=65535, step=1,
                                      placeholder=placeholder, help=help_, key=wkey)
    if key == "host" and engine_key == "azuresql":
        placeholder = "yourserver.database.windows.net"
    if key == "host" and engine_key == "postgres":
        placeholder = "localhost, myserver.postgres.database.azure.com, xxx.rds.amazonaws.com"
    if key == "host" and engine_key == "oracle":
        placeholder = "localhost or db.example.com (or use DSN below)"
        label = "Host"
    if key == "username" and engine_key == "azuresql" and st.session_state.get("cx_auth", "").startswith("entra"):
        placeholder = "user@yourtenant.com"
    if f.kind == "password":
        return container.text_input(label, value=init or "", type="password", help=help_,
                                    key=wkey, autocomplete="off")
    if f.kind == "int":
        return container.number_input(label, value=init, min_value=1, step=1, help=help_, key=wkey)
    if f.kind == "bool":
        return container.toggle(label, value=bool(init), help=help_, key=wkey)
    if f.kind == "select":
        opts = list(f.options)
        idx = opts.index(init) if init in opts else 0
        return container.selectbox(label, opts, index=idx, help=help_, key=wkey)
    if f.kind == "textarea":
        return container.text_area(label, value=init or "", help=help_, key=wkey, height=90,
                                   placeholder="eyJ0eXAiOiJKV1Qi…")
    return container.text_input(label, value=init or "", placeholder=placeholder,
                                help=help_ if f.kind != "path" else (help_ or "") +
                                " Path on the computer running talk2sql.", key=wkey)


def _drivers_note(engine_key: str) -> None:
    if engine_key in ("sqlserver", "azuresql"):
        try:
            import pyodbc
            found = [d for d in pyodbc.drivers() if "for SQL Server" in d and "ODBC Driver" in d]
        except ImportError:
            found = None
        if found is None:
            st.warning("The `pyodbc` package is missing: `pip install pyodbc`.", icon=":material/warning:")
        elif not found:
            st.warning("Install **Microsoft ODBC Driver 18 for SQL Server** to connect "
                       "(learn.microsoft.com/sql/connect/odbc).", icon=":material/warning:")
        else:
            st.caption(f":material/check_circle: {found[-1]} found")


def _heading(text: str) -> None:
    st.markdown(f'<div class="t2s-dialog-steps">{text}</div>', unsafe_allow_html=True)


def _details_form(engine_key: str, prev: ConnectionConfig | None):
    """Field-by-field form. Returns a function that builds the ConnectionConfig."""
    eng = ENGINES[engine_key]
    values: dict = {}
    _heading("Server")
    if engine_key == "oracle":
        c1, c2 = st.columns([3, 1])
        values["host"] = _widget("host", engine_key, prev, c1)
        values["port"] = _widget("port", engine_key, prev, c2)
        c1, c2 = st.columns(2)
        values["service_name"] = _widget("service_name", engine_key, prev, c1)
        values["sid"] = _widget("sid", engine_key, prev, c2)
        values["dsn"] = _widget("dsn", engine_key, prev)
    else:
        c1, c2 = st.columns([3, 1])
        values["host"] = _widget("host", engine_key, prev, c1)
        values["port"] = _widget("port", engine_key, prev, c2)
        values["database"] = _widget("database", engine_key, prev)
    conn_fields = set(eng.connection_fields)

    _heading("Sign-in")
    auth_keys = [a.key for a in eng.auth_methods]
    prev_auth = prev.auth if prev and prev.engine == engine_key else _env_default("auth", auth_keys[0])
    auth_key = st.selectbox("Authentication", auth_keys,
                            index=auth_keys.index(prev_auth) if prev_auth in auth_keys else 0,
                            format_func=lambda k: eng.auth(k).label, key="cx_auth")
    method = eng.auth(auth_key)
    if method.help:
        st.caption(f":material/info: {method.help}")
    _package_note(method.package)

    auth_fields = [k for k in method.fields if k not in conn_fields]
    if auth_fields:
        cols = st.columns(2) if len(auth_fields) > 1 else [st]
        for i, k in enumerate(auth_fields):
            target = cols[i % len(cols)] if FIELDS[k].kind not in ("textarea",) else st
            values[k] = _widget(k, engine_key, prev, target)
    if engine_key in ("sqlserver", "azuresql") and auth_key == "entra_sp":
        values["tenant_id"] = _widget("tenant_id", engine_key, prev)

    with st.expander("Advanced", icon=":material/tune:"):
        adv = [k for k in eng.advanced_fields if k not in values]
        cols = st.columns(2)
        for i, k in enumerate(adv):
            values[k] = _widget(k, engine_key, prev, cols[i % 2])

    def build() -> ConnectionConfig:
        return ConnectionConfig(engine=engine_key, auth=auth_key,
                                **{k: (v.strip() if isinstance(v, str) else v)
                                   for k, v in values.items() if k in _CFG_FIELDS and v is not None})
    return build


def _package_note(package: str) -> None:
    if not package:
        return
    try:
        __import__(package.replace("-", "."))
    except ImportError:
        st.warning(f"This method needs `pip install {package}`.", icon=":material/warning:")


def _string_form(engine_key: str):
    """Paste-a-connection-string form. Returns a builder, or None while the string is invalid."""
    text = st.text_area(
        "Connection string", value=_env_default("connection_string", "") or "", key="cx_connstr",
        height=110, placeholder=EXAMPLES[engine_key],
        help=f"Accepted: {FORMATS[engine_key]}. Settings talk2sql doesn't need (Pooling, "
             "Command Timeout, MultipleActiveResultSets …) are ignored; queries always stop after 10 s.")
    parsed, error = None, None
    if text.strip():
        try:
            parsed = parse_connection_string(text, engine_key)
        except ConnectionFailed as e:
            error = str(e)
    secret_label = {"entra_sp": "Client secret", "wallet": "Database password"}.get(
        parsed.auth if parsed else "", "Password")
    needs_secret = bool(parsed) and (
        (parsed.auth in ("sql", "password", "entra_password", "wallet", "passwordless")
         and not parsed.password)
        or (parsed.auth == "entra_sp" and not parsed.client_secret))
    has_secret = bool(parsed) and bool(parsed.password or parsed.client_secret)
    secret = ""
    if needs_secret or has_secret:
        c1, _ = st.columns(2)
        secret = c1.text_input(
            secret_label, type="password", key="cx_cs_password", autocomplete="off",
            help="Not in the string? Type it here. If the string has one, this replaces it.")
    with st.expander("Advanced", icon=":material/tune:"):
        a1, a2 = st.columns(2)
        schemas = _widget("schemas", engine_key, None, a1)
        samples = _widget("include_sample_rows", engine_key, None, a2)
    if not text.strip():
        st.caption(f":material/info: Paste a {ENGINES[engine_key].label} connection string. "
                   f"Accepted: {FORMATS[engine_key]}.")
        return None
    if error:
        st.error(f"**Can't read this connection string.** {error}", icon=":material/error:")
        return None
    eng = ENGINES[parsed.engine]
    method = eng.auth(parsed.auth)
    bits = [eng.label, method.label, parsed.describe().split(" · ", 1)[-1]]
    if parsed.engine in ("sqlserver", "azuresql"):
        bits.append(f"Encrypt={parsed.encrypt}" + (" · trust server certificate"
                                                   if parsed.trust_server_certificate else ""))
    elif parsed.engine == "postgres":
        bits.append(f"sslmode={parsed.sslmode}")
    st.success("**Understood:** " + " · ".join(bits), icon=":material/check_circle:")
    if parsed.engine != engine_key and {parsed.engine, engine_key} != {"sqlserver", "azuresql"}:
        st.info(f"This looks like a **{eng.label}** connection string, so it will be used as one.",
                icon=":material/swap_horiz:")
    if needs_secret and not secret:
        st.caption(f":material/key: No {secret_label.lower()} in the string — type it above"
                   + (" (or leave empty to use .pgpass / PGPASSWORD)." if parsed.auth == "passwordless"
                      else "."))
    _package_note(method.package)

    def build() -> ConnectionConfig:
        cfg = dataclasses.replace(parsed)
        if secret:
            if cfg.auth == "entra_sp":
                cfg.client_secret = secret
            elif cfg.auth in ("token",):
                cfg.access_token = secret
            else:
                cfg.password = secret
                if cfg.auth == "passwordless":
                    cfg.auth = "password"
        cfg.schemas = (schemas or "").strip()
        cfg.include_sample_rows = bool(samples)
        return cfg
    return build


@st.dialog("Connect to a database", width="large")
def connection_dialog() -> None:
    prev: ConnectionConfig | None = st.session_state.get("server_cfg")
    engines = list(ENGINES)
    default_engine = (prev.engine if prev else _env_default("engine", "sqlserver"))
    _heading("Database")
    engine_key = st.segmented_control(
        "Database", engines, label_visibility="collapsed", default=default_engine if default_engine in engines else "sqlserver",
        format_func=lambda k: ENGINES[k].label, key="cx_engine", width="stretch") or "sqlserver"
    st.caption(ENGINES[engine_key].help)
    _drivers_note(engine_key)

    modes = ["Fill in details", "Paste connection string"]
    _heading("Connect with")
    mode = st.segmented_control(
        "Connect with", modes, key="cx_mode", width="stretch", label_visibility="collapsed",
        default=modes[1] if _env_default("connection_string") else modes[0]) or modes[0]
    build = _string_form(engine_key) if mode == modes[1] else _details_form(engine_key, prev)

    st.divider()
    st.caption(":material/lock: Credentials stay in this browser session's memory only — never "
               "saved to disk or sent to Gemini. Use a **read-only** database account.")

    c1, c2 = st.columns(2)
    test = c1.button("Test connection", icon=":material/network_check:", width="stretch",
                     disabled=build is None)
    go = c2.button("Connect", type="primary", icon=":material/link:", width="stretch",
                   disabled=build is None)
    if (test or go) and build is not None:
        cfg = build()
        with st.spinner("Connecting…" + (" Complete the sign-in in the window that opens."
                                         if cfg.auth == "entra_interactive" else "")):
            try:
                db = connect(cfg)
                info = db.server_info()
                if go:
                    tables = db.introspect()
            except ConnectionFailed as e:
                st.error(f"**Couldn't connect.** {e}", icon=":material/error:")
                return
            except Exception as e:  # noqa: BLE001
                st.error(f"**Couldn't read the database.** {type(e).__name__}: {e}",
                         icon=":material/error:")
                return
        if test:
            st.success(f"Connected — {info}", icon=":material/check_circle:")
            db.close()
            return
        old = st.session_state.get("server_db")
        if old is not None:
            old.close()
        st.session_state.server_db = db
        st.session_state.server_cfg = cfg
        st.session_state.server_info = info
        st.session_state.messages = []
        if not tables:
            st.session_state.connect_warning = ("Connected, but no tables or views are visible to "
                                                "this account (check permissions or the schema filter).")
        st.rerun()


def disconnect() -> None:
    db = st.session_state.pop("server_db", None)
    if db is not None:
        db.close()
    st.session_state.pop("server_info", None)
    st.session_state.messages = []
