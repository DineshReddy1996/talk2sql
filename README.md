# 🗄️ talk2sql — ask your database in plain English

Type a question like **"Top 5 customers by revenue last quarter"**. **Gemini** writes the SQL, talk2sql runs it **read-only** against your SQLite database, and you get a table, a chart and a one-line insight.

[![CI](https://github.com/DineshReddy1996/talk2sql/actions/workflows/ci.yml/badge.svg)](https://github.com/DineshReddy1996/talk2sql/actions/workflows/ci.yml)

![talk2sql answering "Top 5 customers by total revenue" with an insight, a ranked bar chart and follow-up suggestions](docs/screenshot.jpg)

> **No API key? It still runs.** Without `GEMINI_API_KEY` the app starts in **demo mode**: the example questions use pre-written SQL that runs against the real sample database.

## Why this is more than a chat wrapper

| Feature | What happens |
|---|---|
| **Schema-aware prompting** | Reads your tables, columns, foreign keys and sample rows, then gives that context to Gemini |
| **Structured output** | Gemini returns JSON (`sql`, `explanation`, `chart_type`, axes) that is validated with Pydantic |
| **Self-correcting agent** | If the SQL fails, the database error goes back to Gemini, which fixes the query (up to 2 retries) |
| **Defence-in-depth safety** | File opened `mode=ro`, `PRAGMA query_only`, and a SQLite **authorizer** that only allows reads. `DROP`, `UPDATE`, `ATTACH`, `PRAGMA` and `load_extension` are blocked. Results are capped at 1,000 rows, and queries are stopped after 10 s |
| **Resilient to Gemini outages** | Busy or overloaded responses (503, 429, 5xx) are retried with exponential backoff and jitter. Optional `GEMINI_FALLBACK_MODELS` lets another model answer, and a **Try again** button appears if it still fails |
| **Follow-up questions** | "now only for Hyderabad" works, because recent Q→SQL pairs are passed as context |
| **Analyst-grade output** | An AI insight headline, ranked horizontal bars or time-series area charts, KPI cards for single-row answers, and Indian number formatting (₹1,28,304 · ₹25 L · ₹1.3 Cr) |
| **Polished UI** | Custom design system: sticky status header, schema explorer with PK/FK badges, follow-up suggestions, friendly error states, mobile layout |
| **Offline tests + CI** | The agent is tested with a fake Gemini, so CI needs no API key |

## Quick start

```bash
git clone https://github.com/DineshReddy1996/talk2sql.git
cd talk2sql
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # then paste your key from https://aistudio.google.com/apikey
streamlit run app.py
```

A sample **Indian e-commerce database** is generated on first run (400 customers, 3,000 orders, 24 products, 2025–2026). You can also upload any `.db` or `.sqlite` file from the sidebar.

### Command line

```bash
python -m talk2sql "Monthly revenue trend for 2026"
python -m talk2sql "Which city has the most cancelled orders?" --db path/to/your.db
```

## Try it on a hospital database

A second **synthetic** dataset is included (randomly generated: no real patients or records):
7 tables, 12 departments, 1,500 patients, 8,000 appointments, 1,200 admissions, 5,000 lab tests and about 7,700 bills.

```bash
python -m talk2sql.samples.hospital        # writes data/hospital.db
```

In the app, choose **Upload SQLite** and pick `data/hospital.db`. Questions to try:

- Which department earns the most revenue from admissions?
- Monthly dengue admissions in 2025 and 2026 *(monsoon spike)*
- Average length of stay by ward type
- No-show rate by visit type
- How much is pending in unpaid bills, by insurance provider?
- Readmission rate by department
- Busiest day of the week for OPD appointments

## Example questions

- Top 5 customers by total revenue
- Monthly revenue trend for 2026
- Which product category sells best in Hyderabad?
- What percentage of orders were cancelled or returned, by channel?
- Which products were never bought by Corporate customers?

## How it works

```
question ──► schema + sample rows + history ──► Gemini (JSON: sql, chart)
                                                       │
                     ┌──── error? feed it back ◄───────┤
                     ▼                                 ▼
             read-only SQLite (authorizer, timeout, row cap) ──► table + chart + insight
```

| File | Role |
|---|---|
| `talk2sql/db.py` | Read-only execution, safety layers, schema introspection |
| `talk2sql/agent.py` | Prompting, structured output, self-correction loop, insights |
| `talk2sql/seed.py` | Generates the sample database |
| `talk2sql/formatting.py` | SQL layout, ₹ and lakh/crore formatting, column labels, friendly errors |
| `talk2sql/ui/` | Design system (CSS), components and Altair charts |
| `talk2sql/demo.py` | Demo mode with pre-written answers to the example questions |
| `app.py` | Streamlit page layout |
| `.streamlit/config.toml` | Theme: colors, Inter font, radius |

## Cost

Each question makes 1 Gemini call, plus 1 for the insight, plus 1 per retry. On the Flash models that's a fraction of a rupee per question. The free tier works for trying it out. Set a **spend cap** in AI Studio if billing is on.

## Run tests

```bash
pip install -r requirements-dev.txt
pytest -q
```

## Roadmap ideas

- PostgreSQL and MySQL support (with a read-only DB user)
- Saved questions and a pinned dashboard view
- Dark theme
- Gemini Live voice input

## Security notes

- Your API key lives only in `.env`, which is git-ignored.
- Even with the safety layers, point it at a **copy** of production data, or use a read-only database user.

MIT licensed.
