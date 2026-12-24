"""talk2sql — Streamlit UI.   Run:  streamlit run app.py"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from talk2sql import NL2SQLAgent, __version__, gemini_generator
from talk2sql.agent import DEFAULT_MODEL, DIALECT_NAMES, Answer
from talk2sql.connectors import ENGINES, Database, SQLiteDatabase
from talk2sql.demo import EXAMPLES, demo_generator
from talk2sql.formatting import format_sql, friendly_error, indian_group
from talk2sql.seed import DEFAULT_DB, build
from talk2sql.ui import components as ui
from talk2sql.ui.charts import build_chart
from talk2sql.ui.connect import ENGINE_ICONS, connection_dialog, disconnect

load_dotenv()
st.set_page_config(page_title="talk2sql · Ask your data", page_icon=":material/database:",
                   layout="wide", initial_sidebar_state="auto")
ui.inject_css()

SUGGESTION_ICONS = [":material/leaderboard:", ":material/trending_up:", ":material/location_on:",
                    ":material/assignment_return:", ":material/groups:", ":material/payments:"]


def get_agent(db: Database, mode: str, api_key: str, model: str) -> NL2SQLAgent:
    """One agent per browser session + database (server connections hold this user's credentials,
    so they are never shared between sessions through st.cache_resource)."""
    key = (db.key, mode, hash(api_key), model)
    cache = st.session_state.setdefault("agents", {})
    if key not in cache:
        cache.clear()
        gen = demo_generator() if mode == "demo" else gemini_generator(api_key=api_key, model=model)
        cache[key] = NL2SQLAgent(db, gen)
    return cache[key]


@st.cache_resource(show_spinner=False)
def sqlite_source(path: str, mtime: float, name: str) -> SQLiteDatabase:
    return SQLiteDatabase(path, name=name)


def rows_label(n: int | None) -> str:
    return "rows unknown" if n is None else f"{indian_group(n)} rows"


def sample_db() -> Path:
    if not DEFAULT_DB.exists():
        build(DEFAULT_DB)
    return DEFAULT_DB


st.session_state.setdefault("messages", [])
st.session_state.setdefault("pending", None)

# ================================================================== sidebar
with st.sidebar:
    ui.brand(__version__)
    if st.button("New conversation", icon=":material/edit_square:", width="stretch", key="new_chat"):
        st.session_state.messages = []
        st.rerun()

    ui.section("Data source")
    source = st.segmented_control("Data source", ["Sample data", "SQLite file", "Database"],
                                  default=st.session_state.get("source", "Sample data"),
                                  label_visibility="collapsed", width="stretch",
                                  key="source") or "Sample data"
    db: Database | None = None
    db_name = ""
    if source == "Sample data":
        p = sample_db()
        db, db_name = sqlite_source(str(p), p.stat().st_mtime, "Sample shop"), "Sample shop (India e-commerce)"
    elif source == "SQLite file":
        up = st.file_uploader("SQLite file", type=["db", "sqlite", "sqlite3"],
                              label_visibility="collapsed")
        if up is not None:
            tmp = Path(tempfile.gettempdir()) / f"talk2sql_{up.file_id}.db"
            if not tmp.exists():
                tmp.write_bytes(up.getvalue())
            db, db_name = sqlite_source(str(tmp), tmp.stat().st_mtime, up.name), up.name
        else:
            st.caption("Drop a .db / .sqlite file. It stays on this machine.")
    else:
        db = st.session_state.get("server_db")
        if db is None:
            st.caption("SQL Server · Azure SQL · PostgreSQL · Oracle — with Windows, SQL, "
                       "Microsoft Entra ID, certificate, IAM, wallet and token sign-in.")
            if st.button("Connect to a database", icon=":material/add_link:", type="primary",
                         width="stretch"):
                connection_dialog()
        else:
            cfg = st.session_state.server_cfg
            db_name = cfg.database or cfg.service_name or cfg.sid or cfg.dsn or cfg.host
            ui.connection_card(ENGINES[cfg.engine].label, cfg.describe(),
                               st.session_state.get("server_info", ""))
            c1, c2, c3 = st.columns(3)
            if c1.button("", icon=":material/edit:", width="stretch", key="cx_edit",
                         help="Edit connection"):
                connection_dialog()
            if c2.button("", icon=":material/refresh:", width="stretch", key="cx_reload",
                         help="Reload schema (after tables change)"):
                db.introspect(refresh=True)
                st.session_state.pop("agents", None)
                st.rerun()
            if c3.button("", icon=":material/link_off:", width="stretch", key="cx_close",
                         help="Disconnect"):
                disconnect()
                st.rerun()
        if st.session_state.get("connect_warning"):
            ui.alert("warn", "No tables found", st.session_state.pop("connect_warning"))

    tables = []
    if db is not None:
        try:
            tables = db.introspect()
        except Exception as e:  # noqa: BLE001
            ui.alert("error", "Can't read this database", str(e))
            db = None

    if tables:
        many_schemas = len({t.schema for t in tables}) > 1
        ui.section("Schema", f"{len(tables)} {'objects' if any(t.kind == 'view' for t in tables) else 'tables'}")
        shown = tables
        if len(tables) > 8:
            q = st.text_input("Search tables", key="schema_q", placeholder="Search tables or columns",
                              label_visibility="collapsed", icon=":material/search:").strip().lower()
            if q:
                shown = [t for t in tables if q in t.qualified.lower()
                         or any(q in c.name.lower() for c in t.columns)]
                if not shown:
                    st.caption("No table or column matches.")
        limit = 40
        for t in shown[:limit]:
            name = t.qualified if many_schemas else t.name
            with st.expander(f"{name}  ·  {rows_label(t.row_count) if t.kind == 'table' else 'view'}",
                             icon=":material/table_chart:" if t.kind == "table" else ":material/view_list:"):
                ui.schema_table(t)
        if len(shown) > limit:
            ui.more_tables(len(shown) - limit)

    ui.section("Settings")
    env_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or ""
    with st.expander("Model & API key", icon=":material/tune:"):
        typed_key = "" if env_key else st.text_input(
            "Gemini API key", type="password", placeholder="Paste key, or leave empty for demo",
            help="Best kept in a .env file as GEMINI_API_KEY. Without a key the app runs in demo mode.")
        model = st.text_input("Model", os.getenv("GEMINI_MODEL", DEFAULT_MODEL))
        want_insight = st.toggle("Write an insight for each answer", value=True)
    api_key = env_key or typed_key
    mode = "live" if api_key else "demo"

    ui.safety_note(db.engine if db is not None else "sqlite")


# ================================================================== answer rendering
def render_answer(ans: Answer, idx: int) -> None:
    if ans.error:
        if ans.plan is not None and not ans.plan.answerable:
            ui.alert("info", "This data can't answer that", ans.error)
        else:
            title, hint = friendly_error(ans.error)
            ui.alert("warn" if ans.retryable else "error", title, hint)
            if ans.retryable and st.button("Try again", key=f"retry_{idx}", type="primary",
                                           icon=":material/refresh:"):
                # Drop the failed question + answer, then ask again.
                st.session_state.messages = st.session_state.messages[:max(0, idx - 1)]
                st.session_state.pending = ans.question
                st.rerun()
            with st.expander("Technical details", icon=":material/bug_report:"):
                st.code(ans.error, language="text", wrap_lines=True)
                for i, a in enumerate(ans.attempts, 1):
                    st.caption(f"Attempt {i}" + (f" — {a.error}" if a.error else ""))
                    st.code(format_sql(a.sql), language="sql")
        render_follow_ups(ans, idx)
        return

    plan, res = ans.plan, ans.result
    df = pd.DataFrame(res.rows, columns=res.columns)
    chips = [("rows:", f"{indian_group(len(df))} row{'s' if len(df) != 1 else ''}"),
             ("ms:", f"{res.elapsed_ms:.0f} ms"), ("ok:ok", "Read-only")]
    if len(ans.attempts) > 1:
        chips.append(("fix:warn", f"Self-corrected ×{len(ans.attempts) - 1}"))
    if ans.model_used:
        chips.append(("warn", f"Fallback model {ans.model_used}"))
    if res.truncated:
        chips.append(("warn", "First 1,000 rows"))
    ui.answer_head(chips)
    if ans.insight:
        ui.insight(ans.insight)
    ui.explanation(plan.explanation)

    if df.empty:
        ui.alert("info", "No matching rows", "The query ran fine but nothing matched. "
                 "Try widening the filters.")
    elif len(df) == 1 and len(df.columns) <= 4:
        ui.single_row_kpis(df)

    chart = build_chart(df, plan.chart_type, plan.chart_x, plan.chart_y) if not df.empty else None
    tabs = st.tabs(([":material/bar_chart: Chart"] if chart is not None else [])
                   + [":material/table_rows: Table", ":material/code: SQL"])
    i = 0
    if chart is not None:
        with tabs[0]:
            st.altair_chart(chart, width="stretch", theme=None)
        i = 1
    with tabs[i]:
        if not df.empty:
            ui.result_table(df, key=f"df_{idx}")
        st.download_button("Download CSV", df.to_csv(index=False).encode("utf-8"),
                           file_name="talk2sql_result.csv", mime="text/csv",
                           icon=":material/download:", key=f"dl_{idx}")
    with tabs[i + 1]:
        st.code(format_sql(ans.attempts[-1].sql), language="sql")
        failed = [a for a in ans.attempts if a.error]
        if failed:
            st.caption(f"Gemini fixed {len(failed)} failed attempt(s) before this query worked:")
            for a in failed:
                st.code(f"-- {a.error}\n{format_sql(a.sql)}", language="sql", wrap_lines=True)

    render_follow_ups(ans, idx)


def render_follow_ups(ans: Answer, idx: int) -> None:
    follow = [f for f in (ans.plan.follow_ups if ans.plan else []) if f.strip()][:3]
    if not follow:
        return
    ui.followups_label()
    cols = st.columns(len(follow))
    for j, (col, q) in enumerate(zip(cols, follow)):
        if col.button(q, key=f"fu_{idx}_{j}", icon=":material/subdirectory_arrow_right:",
                      width="stretch"):
            st.session_state.pending = q
            st.rerun()


# ================================================================== main
total_rows = sum(t.row_count or 0 for t in tables)
total_cols = sum(len(t.columns) for t in tables)
status = ("", "Gemini connected") if mode == "live" else ("demo", "Demo mode")
engine_label = DIALECT_NAMES.get(db.engine, "") if db is not None else ""
if db is not None:
    ui.topbar(db_name, [engine_label, source],
              [(str(len(tables)), "tables"), (indian_group(total_rows), "rows"), (str(total_cols), "columns")],
              [status, ("mono", model) if mode == "live" else ("none", "No API key")])
else:
    ui.topbar("No database selected", [source], [], [status])

messages = st.session_state.messages
question = st.chat_input("Ask a question about your data…  e.g. Which city had the highest revenue "
                         "last quarter?", disabled=db is None)
if st.session_state.pending:
    question, st.session_state.pending = st.session_state.pending, None

if not messages and not question and db is None:
    ui.alert("info", "Choose a database to begin",
             "Upload a SQLite file, or connect to SQL Server, Azure SQL, PostgreSQL or Oracle "
             "from the sidebar.")

if not messages and not question and db is not None:
    largest = max(tables, key=lambda t: t.row_count or 0) if tables else None
    ui.welcome(db_name, [
        ("Tables", str(len(tables)), "in this database"),
        ("Total rows", indian_group(total_rows), "across all tables"),
        ("Columns", str(total_cols), "available to query"),
        ("Largest table", largest.name if largest else "—",
         rows_label(largest.row_count) if largest else ""),
    ])
    if mode == "demo":
        if source == "Sample data":
            ui.alert("info", "Demo mode — no Gemini API key",
                     "The example questions below use pre-written SQL (the queries still run for real). "
                     "Add GEMINI_API_KEY to .env, or paste a key under Settings, to ask anything.")
        else:
            ui.alert("info", "Add a Gemini API key to query this database",
                     "Demo mode only knows the sample shop questions. Add GEMINI_API_KEY to .env, "
                     "or paste a key under Settings, to ask about your own data.")
    if source == "Sample data":
        ui.subhead("Try a question")
        cols = st.columns(2)
        for k, ex in enumerate(EXAMPLES):
            if cols[k % 2].button(ex, key=f"suggest_{k}", icon=SUGGESTION_ICONS[k % 6],
                                  width="stretch"):
                st.session_state.pending = ex
                st.rerun()

for idx, msg in enumerate(messages):
    if msg["role"] == "user":
        with st.chat_message("user", avatar=":material/person:"):
            ui.user_message(msg["content"])
    else:
        with st.chat_message("assistant", avatar=":material/database:"):
            render_answer(msg["content"], idx)

if question and db is not None:
    history = [(m["content"].question, m["content"].attempts[-1].sql)
               for m in messages if m["role"] == "assistant" and m["content"].ok]
    messages.append({"role": "user", "content": question})
    with st.chat_message("user", avatar=":material/person:"):
        ui.user_message(question)
    with st.chat_message("assistant", avatar=":material/database:"):
        holder = st.empty()
        with holder.status("Reading the schema…", expanded=False) as status_box:
            try:
                agent = get_agent(db, mode, api_key, model)
                ans = agent.ask(question, history, on_step=lambda m: status_box.update(label=f"{m}…"))
                if want_insight and ans.ok and ans.result.rows:
                    status_box.update(label="Writing the insight…")
                    agent.explain_result(ans)
            except Exception as e:  # noqa: BLE001 - e.g. bad key at client creation
                ans = Answer(question=question, error=str(e))
        holder.empty()
        render_answer(ans, len(messages))
    messages.append({"role": "assistant", "content": ans})
