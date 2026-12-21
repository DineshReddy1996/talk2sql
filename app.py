"""Streamlit UI for talk2sql.  Run:  streamlit run app.py"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from talk2sql import NL2SQLAgent, gemini_generator, introspect
from talk2sql.agent import DEFAULT_MODEL
from talk2sql.seed import DEFAULT_DB, build

load_dotenv()
st.set_page_config(page_title="talk2sql", page_icon="🗄️", layout="wide")

EXAMPLES = [
    "Top 5 customers by total revenue",
    "Monthly revenue trend for 2026",
    "Which product category sells best in Hyderabad?",
    "What percentage of orders were cancelled or returned, by channel?",
    "Average order value by customer segment",
    "Which products were never bought by Corporate customers?",
]


@st.cache_resource(show_spinner=False)
def get_agent(db_path: str, api_key: str, model: str) -> NL2SQLAgent:
    return NL2SQLAgent(db_path, gemini_generator(api_key=api_key, model=model))


def sample_db() -> Path:
    if not DEFAULT_DB.exists():
        build(DEFAULT_DB)
    return DEFAULT_DB


# ---------------------------------------------------------------- sidebar
with st.sidebar:
    st.header("🗄️ talk2sql")
    st.caption("Ask your database questions in plain English. Gemini writes the SQL; "
               "it runs **read-only**.")

    source = st.radio("Database", ["Sample shop (India e-commerce)", "Upload SQLite file"])
    db_path: Path | None
    if source.startswith("Sample"):
        db_path = sample_db()
    else:
        up = st.file_uploader("SQLite file", type=["db", "sqlite", "sqlite3"])
        db_path = None
        if up is not None:
            tmp = Path(tempfile.gettempdir()) / f"talk2sql_{up.file_id}.db"
            if not tmp.exists():
                tmp.write_bytes(up.getvalue())
            db_path = tmp

    api_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or ""
    if not api_key:
        api_key = st.text_input("Gemini API key", type="password",
                                help="Better: put GEMINI_API_KEY in a .env file.")
    model = st.text_input("Model", os.getenv("GEMINI_MODEL", DEFAULT_MODEL))
    want_insight = st.toggle("AI insight under each answer", value=True)

    if db_path:
        st.subheader("Schema")
        try:
            for t in introspect(db_path, sample_rows=0):
                with st.expander(f"{t.name}  ·  {t.row_count:,} rows"):
                    st.markdown("\n".join(
                        f"- `{c.name}` {c.type}{' 🔑' if c.pk else ''}" for c in t.columns))
        except Exception as e:  # noqa: BLE001
            st.error(f"Can't read database: {e}")
            db_path = None

    if st.button("Clear chat", width="stretch"):
        st.session_state.messages = []


# ---------------------------------------------------------------- render helpers
def render_answer(ans) -> None:
    if ans.plan and ans.plan.explanation and ans.ok:
        st.markdown(ans.plan.explanation)
    if ans.error:
        st.warning(ans.error)
    if ans.attempts:
        final = ans.attempts[-1]
        st.code(final.sql, language="sql")
        if len(ans.attempts) > 1:
            with st.expander(f"🔁 Self-corrected after {len(ans.attempts) - 1} failed attempt(s)"):
                for i, a in enumerate(ans.attempts, 1):
                    st.markdown(f"**Attempt {i}**" + (f" — ❌ `{a.error}`" if a.error else " — ✅"))
                    st.code(a.sql, language="sql")
    if not ans.ok:
        return

    res = ans.result
    df = pd.DataFrame(res.rows, columns=res.columns)
    if ans.insight:
        st.info(f"💡 {ans.insight}")

    plan = ans.plan
    x, y = plan.chart_x, plan.chart_y
    can_chart = (plan.chart_type in {"bar", "line"} and len(df) > 1 and x in df.columns
                 and y in df.columns and pd.api.types.is_numeric_dtype(df[y]))
    if can_chart:
        tab_chart, tab_table = st.tabs(["📊 Chart", "📋 Table"])
        with tab_chart:
            chart = st.line_chart if plan.chart_type == "line" else st.bar_chart
            chart(df, x=x, y=y)
        with tab_table:
            st.dataframe(df, width="stretch", hide_index=True)
    else:
        st.dataframe(df, width="stretch", hide_index=True)

    note = f"{len(df):,} row(s) · {res.elapsed_ms:.0f} ms"
    if res.truncated:
        note += " · ⚠️ truncated to first 1,000 rows"
    c1, c2 = st.columns([3, 1])
    c1.caption(note)
    c2.download_button("⬇️ CSV", df.to_csv(index=False).encode(), "result.csv", "text/csv",
                       key=f"dl_{id(ans)}", width="stretch")


# ---------------------------------------------------------------- main
st.title("Ask your data anything")
st.session_state.setdefault("messages", [])

for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        if msg["role"] == "user":
            st.markdown(msg["content"])
        else:
            render_answer(msg["content"])

question = st.chat_input("e.g. Which city had the highest revenue last quarter?")

if not st.session_state.messages and not question:
    st.markdown("**Try one of these:**")
    cols = st.columns(3)
    for i, ex in enumerate(EXAMPLES):
        if cols[i % 3].button(ex, width="stretch"):
            question = ex

if question:
    if not db_path:
        st.error("Choose or upload a database first.")
        st.stop()
    if not api_key:
        st.error("Add your Gemini API key (GEMINI_API_KEY in .env, or in the sidebar).")
        st.stop()

    history = [(m["content"].question, m["content"].attempts[-1].sql)
               for m in st.session_state.messages
               if m["role"] == "assistant" and m["content"].ok]
    st.session_state.messages.append({"role": "user", "content": question})
    with st.chat_message("user"):
        st.markdown(question)
    with st.chat_message("assistant"):
        with st.spinner("Writing and running SQL…"):
            agent = get_agent(str(db_path), api_key, model)
            ans = agent.ask(question, history)
            if want_insight and ans.ok:
                agent.explain_result(ans)
        render_answer(ans)
    st.session_state.messages.append({"role": "assistant", "content": ans})
