# 🗄️ talk2sql — ask your database in plain English

Type a question like **"Top 5 customers by revenue last quarter"**. **Gemini** writes the SQL, talk2sql runs it **read-only** against your database (**SQL Server, Azure SQL, PostgreSQL, Oracle** or SQLite), and you get a table, a chart and a one-line insight.

[![CI](https://github.com/DineshReddy1996/talk2sql/actions/workflows/ci.yml/badge.svg)](https://github.com/DineshReddy1996/talk2sql/actions/workflows/ci.yml)

![talk2sql answering "Top 5 customers by total revenue" with an insight, a ranked bar chart and follow-up suggestions](docs/screenshot.jpg)

> **No API key? It still runs.** Without `GEMINI_API_KEY` the app starts in **demo mode**: the example questions use pre-written SQL that runs against the real sample database.

## Why this is more than a chat wrapper

| Feature | What happens |
|---|---|
| **Schema-aware prompting** | Reads your tables, columns, foreign keys and sample rows, then gives that context to Gemini |
| **Structured output** | Gemini returns JSON (`sql`, `explanation`, `chart_type`, axes) that is validated with Pydantic |
| **Self-correcting agent** | If the SQL fails, the database error goes back to Gemini, which fixes the query (up to 2 retries) |
| **Your real databases** | SQL Server, Azure SQL, PostgreSQL and Oracle, with every common sign-in method: Windows, SQL login, Microsoft Entra ID (password, MFA, integrated, service principal, managed identity, `az login`), client certificates, AWS IAM, Kerberos, Oracle wallets and OAuth tokens. Gemini is told the dialect (T-SQL `TOP`, Oracle `FETCH FIRST`, Postgres `date_trunc` …) |
| **Defence-in-depth safety** | Server databases: every query is parsed and must be a single `SELECT` (no `SELECT INTO`, `FOR UPDATE`, `EXEC`, `xp_`/`dbms_`/`pg_read_file`, `OPENROWSET`, `WAITFOR` …), then runs in a **read-only transaction** that is always rolled back. SQLite: file opened `mode=ro`, `PRAGMA query_only`, and a SQLite **authorizer** that only allows reads. `DROP`, `UPDATE`, `ATTACH`, `PRAGMA` and `load_extension` are blocked. Results are capped at 1,000 rows, and queries are stopped after 10 s |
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

In the app, choose **SQLite file** and pick `data/hospital.db` (or load it into a server, see below). Questions to try:

- Which department earns the most revenue from admissions?
- Monthly dengue admissions in 2025 and 2026 *(monsoon spike)*
- Average length of stay by ward type
- No-show rate by visit type
- How much is pending in unpaid bills, by insurance provider?
- Readmission rate by department
- Busiest day of the week for OPD appointments

## Connect your own database

Choose **Database** in the sidebar → **Connect to a database**. Pick the engine and the sign-in method; the form only asks for what that method needs. Use **Test connection** first.

| Database | Sign-in methods |
|---|---|
| **SQL Server** (incl. Express, LocalDB) | Windows authentication · SQL Server login · Microsoft Entra ID (password, interactive/MFA, integrated, service principal, managed identity, `DefaultAzureCredential`/`az login`/access token) |
| **Azure SQL** (Database, Managed Instance, Synapse, Fabric) | SQL authentication · all the Microsoft Entra ID methods above |
| **PostgreSQL** (incl. Azure, RDS/Aurora, Cloud SQL, Supabase, Neon) | Password (SCRAM/MD5) · `.pgpass`/`PGPASSWORD`/trust · SSL client certificate · Microsoft Entra ID token · AWS IAM token · Kerberos/GSSAPI |
| **Oracle** (incl. Autonomous Database, Oracle Free) | Username/password (Easy Connect, SID or TNS alias) · wallet/mTLS · OAuth2 access token · external (OS / Kerberos / wallet credentials, needs Instant Client) |

**Drivers** are installed by `requirements.txt` (`pyodbc`, `psycopg`, `oracledb`, `azure-identity`). SQL Server / Azure SQL also need [Microsoft ODBC Driver 18 for SQL Server](https://learn.microsoft.com/sql/connect/odbc/download-odbc-driver-for-sql-server). Oracle needs nothing else (pure-Python thin mode) unless you use *external* sign-in. AWS IAM needs `pip install boto3`.

### Or paste a connection string

Switch the dialog to **Paste connection string** and paste the string you already use in SSMS, Azure portal, .NET, JDBC, SQLAlchemy or `psql`. talk2sql shows how it understood it (engine, sign-in method, server, database, encryption) before you connect. If the string has no password, a password box appears.

| Database | Accepted formats (examples) |
|---|---|
| **SQL Server / Azure SQL** | ADO.NET / SqlClient `Server=tcp:x.database.windows.net,1433;Initial Catalog=db;Authentication=ActiveDirectoryDefault;Encrypt=True` · ODBC `Driver={ODBC Driver 18 for SQL Server};Server=h;Database=db;UID=u;PWD=p` · JDBC `jdbc:sqlserver://h:1433;databaseName=db;integratedSecurity=true` · URL `mssql+pyodbc://u:p@h/db?driver=…` (incl. `odbc_connect=`) |
| **PostgreSQL** | URI `postgresql://u:p@h:5432/db?sslmode=require` · libpq `host=h dbname=db user=u sslcert=… sslkey=…` · Npgsql `Host=h;Database=db;Username=u;SSL Mode=VerifyFull` · JDBC `jdbc:postgresql://h/db?user=u&ssl=true` |
| **Oracle** | `user/pass@host:1521/service` · Easy Connect / `tcps://…` · `(DESCRIPTION=…)` · TNS alias · `/@alias` (external) · JDBC `jdbc:oracle:thin:@//h:1521/svc` or `@h:1521:SID` · ODP.NET `Data Source=…;User Id=…;Password=…;TNS_ADMIN=…` · `oracle+oracledb://u:p@h/?service_name=svc` |

Sign-in keywords map to the methods above: `Authentication=SqlPassword`, `ActiveDirectoryPassword` / `Interactive` / `Integrated` / `ServicePrincipal` / `ManagedIdentity` (`MSI`) / `Default` / `WorkloadIdentity`, `Integrated Security=True` / `Trusted_Connection=yes` (Windows; Entra integrated on Azure), Postgres client certificates / Kerberos / passwordless, Oracle wallet and external. Settings talk2sql doesn't need (`Pooling`, `MultipleActiveResultSets`, `Persist Security Info`, `Command Timeout` …) are ignored — queries always stop after 10 s. Pre-fill it with `T2S_CONNECTION_STRING` in `.env`.

**Keep secrets in `.env`** (optional): any form field can be pre-filled with a `T2S_` variable, e.g.

```ini
T2S_ENGINE=postgres
T2S_AUTH=password
T2S_HOST=localhost
T2S_DATABASE=hospital
T2S_USERNAME=talk2sql_reader
T2S_PASSWORD=...
```

### Use a read-only account

talk2sql blocks writes itself, but the safest setup is an account that *can't* write:

```sql
-- SQL Server / Azure SQL (run in your database)
CREATE LOGIN talk2sql_reader WITH PASSWORD = '<strong password>';   -- Azure SQL: CREATE USER ... WITH PASSWORD, or FROM EXTERNAL PROVIDER for Entra
CREATE USER talk2sql_reader FOR LOGIN talk2sql_reader;
ALTER ROLE db_datareader ADD MEMBER talk2sql_reader;

-- PostgreSQL
CREATE ROLE talk2sql_reader LOGIN PASSWORD '<strong password>';
GRANT USAGE ON SCHEMA public TO talk2sql_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO talk2sql_reader;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO talk2sql_reader;

-- Oracle
CREATE USER talk2sql_reader IDENTIFIED BY "<strong password>";
GRANT CREATE SESSION TO talk2sql_reader;
GRANT SELECT ON app_owner.patients TO talk2sql_reader;   -- one per table, or GRANT READ ANY TABLE
```

With Oracle, set **Schemas to include** (Advanced) to the owner, e.g. `APP_OWNER`, when the reader doesn't own the tables.

### Load the sample data into a server

```bash
# SQL Server / LocalDB with Windows sign-in (create the database first)
python -m talk2sql.samples.load hospital --engine sqlserver --host "(localdb)\MSSQLLocalDB" --database talk2sql_demo
# PostgreSQL / Oracle (password is prompted)
python -m talk2sql.samples.load hospital --engine postgres --host localhost --database talk2sql_demo --user postgres
python -m talk2sql.samples.load shop --engine oracle --host localhost --service-name FREEPDB1 --user demo
```

The loader writes tables, so use an admin/owner account for it and the read-only account in talk2sql.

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

`tests/test_live_databases.py` also runs everything against **real** SQL Server, PostgreSQL and Oracle servers when `T2S_TEST_SQLSERVER` / `T2S_TEST_POSTGRES` / `T2S_TEST_ORACLE` hold a JSON connection config for a disposable database (see the file). CI does this with service containers.

## Roadmap ideas

- MySQL / MariaDB and Snowflake connectors
- Saved questions and a pinned dashboard view
- Dark theme
- Gemini Live voice input

## Security notes

- Your API key lives only in `.env`, which is git-ignored.
- Database passwords, secrets and tokens are kept only in the browser session's memory (never written to disk, never logged, never sent to Gemini). Only the schema — table/column names, types, keys and row counts — goes to Gemini. Sample rows are off by default for server databases.
- Even with the safety layers, connect with a **read-only database account** (see above) or point it at a copy of production data.

MIT licensed.
