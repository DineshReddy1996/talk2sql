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


@st.dialog("Connect to a database", width="large")
def connection_dialog() -> None:
    prev: ConnectionConfig | None = st.session_state.get("server_cfg")
    engines = list(ENGINES)
    default_engine = (prev.engine if prev else _env_default("engine", "sqlserver"))
    engine_key = st.segmented_control(
        "Database", engines, default=default_engine if default_engine in engines else "sqlserver",
        format_func=lambda k: ENGINES[k].label, key="cx_engine", width="stretch") or "sqlserver"
    eng = ENGINES[engine_key]
    st.caption(eng.help)
    _drivers_note(engine_key)

    auth_keys = [a.key for a in eng.auth_methods]
    prev_auth = prev.auth if prev and prev.engine == engine_key else _env_default("auth", auth_keys[0])
    auth_key = st.selectbox("Authentication", auth_keys,
                            index=auth_keys.index(prev_auth) if prev_auth in auth_keys else 0,
                            format_func=lambda k: eng.auth(k).label, key="cx_auth")
    method = eng.auth(auth_key)
    if method.help:
        st.caption(f":material/info: {method.help}")
    if method.package:
        try:
            __import__(method.package.replace("-", "."))
        except ImportError:
            st.warning(f"This method needs `pip install {method.package}`.", icon=":material/warning:")

    values: dict = {}
    conn_fields = list(eng.connection_fields)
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
    conn_fields = set(conn_fields)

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

    st.caption(":material/lock: Credentials stay in this browser session's memory only — never "
               "saved to disk or sent to Gemini. Use a **read-only** database account.")

    c1, c2 = st.columns(2)
    test = c1.button("Test connection", icon=":material/network_check:", width="stretch")
    go = c2.button("Connect", type="primary", icon=":material/link:", width="stretch")
    if test or go:
        cfg = ConnectionConfig(engine=engine_key, auth=auth_key,
                               **{k: (v.strip() if isinstance(v, str) else v)
                                  for k, v in values.items() if k in _CFG_FIELDS and v is not None})
        with st.spinner("Connecting…" + (" Complete the sign-in in the window that opens."
                                         if auth_key == "entra_interactive" else "")):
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
