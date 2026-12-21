# 🗄️ talk2sql — ask your database in plain English

Type a question like **"Top 5 customers by revenue last quarter"**. **Gemini** writes the SQL, talk2sql runs it **read-only** against your SQLite database, and you get a table, a chart and a one-line insight.

[![CI](https://github.com/DineshReddy1996/talk2sql/actions/workflows/ci.yml/badge.svg)](https://github.com/DineshReddy1996/talk2sql/actions/workflows/ci.yml)

## Why this is more than a chat wrapper

| Feature | What happens |
|---|---|
| **Schema-aware prompting** | Reads your tables, columns, foreign keys and sample rows, then gives that context to Gemini |
| **Structured output** | Gemini returns JSON (`sql`, `explanation`, `chart_type`, axes) that is validated with Pydantic |
| **Self-correcting agent** | If the SQL fails, the database error goes back to Gemini, which fixes the query (up to 2 retries) |
| **Defence-in-depth safety** | File opened `mode=ro`, `PRAGMA query_only`, and a SQLite **authorizer** that only allows reads. `DROP`, `UPDATE`, `ATTACH`, `PRAGMA` and `load_extension` are blocked. Results are capped at 1,000 rows, and queries are stopped after 10 s |
| **Follow-up questions** | "now only for Hyderabad" works, because recent Q→SQL pairs are passed as context |
| **Auto charts** | Line charts for trends and bar charts for comparisons. CSV download |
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
| `app.py` | Streamlit UI |

## Cost

Each question makes 1 Gemini call, plus 1 for the insight, plus 1 per retry. On the Flash models that's a fraction of a rupee per question. The free tier works for trying it out. Set a **spend cap** in AI Studio if billing is on.

## Run tests

```bash
pip install -r requirements-dev.txt
pytest -q
```

## Roadmap ideas

- PostgreSQL and MySQL support (with a read-only DB user)
- Saved questions and a dashboard view
- Gemini Live voice input

## Security notes

- Your API key lives only in `.env`, which is git-ignored.
- Even with the safety layers, point it at a **copy** of production data, or use a read-only database user.

MIT licensed.
