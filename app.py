"""talk2sql — Streamlit UI.   Run:  streamlit run app.py"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from talk2sql import NL2SQLAgent, gemini_generator, introspect
from talk2sql.agent import DEFAULT_MODEL, Answer
from talk2sql.demo import EXAMPLES, demo_generator
from talk2sql.formatting import format_sql, friendly_error, indian_group
from talk2sql.seed import DEFAULT_DB, build
from talk2sql.ui import components as ui
from talk2sql.ui.charts import build_chart

load_dotenv()
st.set_page_config(page_title="talk2sql · Ask your data", page_icon=":material/database:",
                   layout="wide", initial_sidebar_state="auto")
ui.inject_css()

SUGGESTION_ICONS = [":material/leaderboard:", ":material/trending_up:", ":material/location_on:",
                    ":material/assignment_return:", ":material/groups:", ":material/payments:"]


@st.cache_resource(show_spinner=False)
def get_agent(db_path: str, mode: str, api_key: str, model: str) -> NL2SQLAgent:
    gen = demo_generator() if mode == "demo" else gemini_generator(api_key=api_key, model=model)
    return NL2SQLAgent(db_path, gen)


@st.cache_data(show_spinner=False)
def load_schema(db_path: str, mtime: float):
    return introspect(db_path, sample_rows=0)


def sample_db() -> Path:
    if not DEFAULT_DB.exists():
        build(DEFAULT_DB)
    return DEFAULT_DB


st.session_state.setdefault("messages", [])
st.session_state.setdefault("pending", None)

# ================================================================== sidebar
with st.sidebar:
    ui.brand()

    ui.section("Data source")
    source = st.segmented_control("Data source", ["Sample data", "Upload SQLite"],
                                  default="Sample data", label_visibility="collapsed",
                                  width="stretch") or "Sample data"
    db_path: Path | None = None
    db_name = ""
    if source == "Sample data":
        db_path, db_name = sample_db(), "Sample shop (India e-commerce)"
    else:
        up = st.file_uploader("SQLite file", type=["db", "sqlite", "sqlite3"],
                              label_visibility="collapsed")
        if up is not None:
            tmp = Path(tempfile.gettempdir()) / f"talk2sql_{up.file_id}.db"
            if not tmp.exists():
                tmp.write_bytes(up.getvalue())
            db_path, db_name = tmp, up.name
        else:
            st.caption("Drop a .db / .sqlite file. It stays on this machine.")

    tables = []
    if db_path:
        try:
            tables = load_schema(str(db_path), db_path.stat().st_mtime)
        except Exception as e:  # noqa: BLE001
            ui.alert("error", "Can't read this database", str(e))
            db_path = None

    if tables:
        ui.section(f"Schema · {len(tables)} tables")
        for t in tables:
            with st.expander(f"{t.name}  ·  {indian_group(t.row_count)} rows",
                             icon=":material/table_chart:"):
                ui.schema_table(t)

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

    ui.safety_note()
    st.write("")
    if st.button("New conversation", icon=":material/add_comment:", width="stretch"):
        st.session_state.messages = []
        st.rerun()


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
    if ans.insight:
        ui.insight(ans.insight)
    ui.explanation(plan.explanation)

    if df.empty:
        ui.alert("info", "No matching rows", "The query ran fine but nothing matched. "
                 "Try widening the filters.")
    elif len(df) == 1 and len(df.columns) <= 4:
        ui.single_row_kpis(df)

    chart = build_chart(df, plan.chart_type, plan.chart_x, plan.chart_y) if not df.empty else None
    tabs = st.tabs((["Chart"] if chart is not None else []) + ["Table", "SQL"])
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

    chips = [("", f"{indian_group(len(df))} row{'s' if len(df) != 1 else ''}"),
             ("", f"{res.elapsed_ms:.0f} ms"), ("ok", "Read-only")]
    if len(ans.attempts) > 1:
        chips.append(("warn", f"Self-corrected ×{len(ans.attempts) - 1}"))
    if ans.model_used:
        chips.append(("warn", f"Answered by fallback {ans.model_used}"))
    if res.truncated:
        chips.append(("warn", "Showing first 1,000 rows"))
    ui.meta(chips)
    render_follow_ups(ans, idx)


def render_follow_ups(ans: Answer, idx: int) -> None:
    follow = [f for f in (ans.plan.follow_ups if ans.plan else []) if f.strip()][:3]
    if not follow:
        return
    st.write("")
    cols = st.columns(len(follow))
    for j, (col, q) in enumerate(zip(cols, follow)):
        if col.button(q, key=f"fu_{idx}_{j}", icon=":material/subdirectory_arrow_right:",
                      width="stretch"):
            st.session_state.pending = q
            st.rerun()


# ================================================================== main
total_rows = sum(t.row_count for t in tables)
status = ("", "Gemini connected") if mode == "live" else ("demo", "Demo mode")
ui.topbar("Ask your data",
          f"{db_name} · {len(tables)} tables · {indian_group(total_rows)} rows" if db_path
          else "Choose a database to begin",
          [status, ("none", model if mode == "live" else "No API key")])

messages = st.session_state.messages
question = st.chat_input("Ask a question, e.g. Which city had the highest revenue last quarter?",
                         disabled=db_path is None)
if st.session_state.pending:
    question, st.session_state.pending = st.session_state.pending, None

if not messages and not question and db_path:
    ui.hero(db_name)
    largest = max(tables, key=lambda t: t.row_count) if tables else None
    ui.kpis([
        ("Tables", str(len(tables)), "in this database"),
        ("Total rows", indian_group(total_rows), "across all tables"),
        ("Columns", str(sum(len(t.columns) for t in tables)), "available to query"),
        ("Largest table", largest.name if largest else "—",
         f"{indian_group(largest.row_count)} rows" if largest else ""),
    ])
    if source == "Sample data":
        ui.subhead("Try one of these")
        cols = st.columns(2)
        for k, ex in enumerate(EXAMPLES):
            if cols[k % 2].button(ex, key=f"suggest_{k}", icon=SUGGESTION_ICONS[k % 6],
                                  width="stretch"):
                st.session_state.pending = ex
                st.rerun()
    if mode == "demo":
        st.write("")
        if source == "Sample data":
            ui.alert("info", "Running in demo mode",
                     "No Gemini API key found, so the example questions use pre-written SQL "
                     "(the queries still run for real). Add GEMINI_API_KEY to .env, or paste a "
                     "key under Settings, to ask anything.")
        else:
            ui.alert("info", "Add a Gemini API key to query this database",
                     "Demo mode only knows the sample shop questions. Add GEMINI_API_KEY to .env, "
                     "or paste a key under Settings, to ask about your own data.")

for idx, msg in enumerate(messages):
    if msg["role"] == "user":
        with st.chat_message("user", avatar=":material/person:"):
            ui.user_message(msg["content"])
    else:
        with st.chat_message("assistant", avatar=":material/database:"):
            render_answer(msg["content"], idx)

if question and db_path:
    history = [(m["content"].question, m["content"].attempts[-1].sql)
               for m in messages if m["role"] == "assistant" and m["content"].ok]
    messages.append({"role": "user", "content": question})
    with st.chat_message("user", avatar=":material/person:"):
        ui.user_message(question)
    with st.chat_message("assistant", avatar=":material/database:"):
        holder = st.empty()
        with holder.status("Reading the schema…", expanded=False) as status_box:
            try:
                agent = get_agent(str(db_path), mode, api_key, model)
                ans = agent.ask(question, history, on_step=lambda m: status_box.update(label=f"{m}…"))
                if want_insight and ans.ok and ans.result.rows:
                    status_box.update(label="Writing the insight…")
                    agent.explain_result(ans)
            except Exception as e:  # noqa: BLE001 - e.g. bad key at client creation
                ans = Answer(question=question, error=str(e))
        holder.empty()
        render_answer(ans, len(messages))
    messages.append({"role": "assistant", "content": ans})
