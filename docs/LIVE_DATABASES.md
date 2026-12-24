# talk2sql — Connecting to live databases

This document covers three things:

1. What was built so talk2sql can connect to **SQL Server, Azure SQL, PostgreSQL and Oracle**.
2. Why **Docker** was used along the way.
3. What we could **build next**.

Commits on `main`:

| Commit | What it did |
|---|---|
| `36c1aea` | Connect to SQL Server, Azure SQL, PostgreSQL and Oracle |
| `600a5f6` | CI: fix the Microsoft ODBC Driver 18 install on GitHub runners |
| `cda8896` | Accept connection strings for all four databases |

---

## 1. What we built

### 1.1 Before and after

| | Before | After |
|---|---|---|
| Data sources | Built-in sample data, or an uploaded SQLite file | Sample data, SQLite file, **or a live database server** |
| Databases | SQLite only | SQLite, **SQL Server** (incl. Express and LocalDB), **Azure SQL** (Database, Managed Instance, Synapse, Fabric), **PostgreSQL** (incl. Azure, AWS RDS/Aurora, Cloud SQL, Supabase, Neon), **Oracle** (incl. Autonomous Database and Oracle Free) |
| SQL Gemini writes | SQLite only | SQL written for the connected database (T-SQL, PostgreSQL or Oracle) |
| How you connect | — | Fill in a form, **or paste a connection string** |

### 1.2 How the code is laid out

```
app.py                          Streamlit page: "Database" data source, connection card, schema list
talk2sql/
├── connectors/
│   ├── config.py               ConnectionConfig + every engine, sign-in method and form field
│   ├── base.py                 Database interface, SQLiteDatabase, ServerDatabase (shared logic)
│   ├── sqlserver.py            SQL Server and Azure SQL (pyodbc + Microsoft ODBC Driver 17/18)
│   ├── postgres.py             PostgreSQL (psycopg 3)
│   ├── oracle.py               Oracle (python-oracledb, thin mode; thick mode only for "external")
│   └── connstr.py              Connection-string parser for all four databases
├── sqlguard.py                 Read-only SQL checker (sqlglot), aware of each SQL dialect
├── agent.py                    Gemini prompt with rules for each dialect
├── ui/connect.py               "Connect to a database" dialog
└── samples/load.py             Loads the shop or hospital sample data into any server
```

The agent depends only on the `Database` interface (`introspect`, `run_query`, `server_info`, `close`). SQLite and the three server connectors all implement it, so the agent's ask → run → self-correct loop works the same way for every database.

### 1.3 Sign-in methods supported

| Database | Sign-in methods |
|---|---|
| **SQL Server** | Windows authentication · SQL Server login · Microsoft Entra ID: password, interactive/MFA, integrated, service principal, managed identity, `DefaultAzureCredential` / `az login` / access token |
| **Azure SQL** | SQL authentication · all of the Entra ID methods above |
| **PostgreSQL** | Password (SCRAM/MD5) · passwordless (`.pgpass` / `PGPASSWORD` / trust) · SSL client certificate · Entra ID token · AWS IAM token · Kerberos/GSSAPI |
| **Oracle** | Username/password (Easy Connect, service name, SID, TNS alias) · wallet / mTLS · OAuth2 access token (Entra ID / OCI) · external (OS / Kerberos / wallet credentials) |

The dialog asks only for the fields the chosen method needs. **Test connection** checks the settings without switching the app over to the database.

### 1.4 Connection strings (latest addition)

You can paste the string you already use in SSMS, the Azure portal, .NET, JDBC, SQLAlchemy or `psql`:

| Database | Formats accepted |
|---|---|
| SQL Server / Azure SQL | ADO.NET / SqlClient · ODBC · JDBC `jdbc:sqlserver://` · `mssql+pyodbc://` (incl. `odbc_connect=`) |
| PostgreSQL | `postgresql://` URI · libpq `host=… dbname=…` · Npgsql `Host=…;Username=…` · JDBC |
| Oracle | `user/pass@host:port/service` · Easy Connect / `tcps://` · `(DESCRIPTION=…)` · TNS alias · `/@alias` · JDBC (service or SID) · ODP.NET · `oracle+oracledb://` |

- **Sign-in keywords** become the matching method. For example, `Authentication=ActiveDirectoryDefault` becomes Entra ID via `DefaultAzureCredential`, and `Integrated Security=True` becomes Windows authentication.
- **Before connecting**, the dialog shows how it read the string: database, sign-in method, server, database name and encryption.
- **Password box:** appears only when the string has no password.
- **Ignored settings:** settings the app doesn't need (`Pooling`, `MultipleActiveResultSets`, `Command Timeout` …) are skipped.

### 1.5 Keeping it read-only and safe

Every query goes through several checks, so a bad SQL statement from Gemini can't change your data:

1. **SQL parser check (`sqlguard.py`).** sqlglot parses the statement in the right dialect. Only a single `SELECT` (or `UNION`/`INTERSECT`/`EXCEPT`) is allowed. INSERT/UPDATE/DELETE/MERGE, `SELECT INTO`, DDL, GRANT, EXEC, SET and locking are rejected.
2. **Blocked-name list.** Dangerous functions are refused: `OPENROWSET`, `OPENQUERY`, `xp_*`, `sp_*`, `WAITFOR`, `pg_sleep`, `pg_read_file`, `dblink`, `dbms_*`, `utl_*` and others.
3. **Read-only transaction in the database itself:**
   - PostgreSQL: `read_only` session plus `statement_timeout`.
   - Oracle: `SET TRANSACTION READ ONLY` plus `call_timeout`.
   - SQL Server: always rolled back, with a query timeout.
4. **Limits.** At most 1,000 rows come back, and each query stops after 10 seconds.
5. **Credentials:** kept only in that browser session's memory. They are never written to disk, never cached between users, and never sent to Gemini. Only the schema (table and column names) and the question go to Gemini.
6. **Recommended:** the README gives the SQL to create a **read-only database account** for each engine.

### 1.6 Prompts for each database

Gemini gets rules for the connected database. The prompt names the dialect and uses the qualified `schema.table` names. It also says:
- **T-SQL:** use `TOP (n)`, and `CONVERT(char(7), col, 126)` for months. `FORMAT()` is avoided because it loads slowly: we measured 24 s on a cold server versus 23 ms.
- **PostgreSQL:** use `LIMIT`, `date_trunc` and `to_char`.
- **Oracle:** use `FETCH FIRST n ROWS ONLY` and `TO_CHAR`. All-uppercase column names are lowercased so the charts keep working.

### 1.7 Reliability details

- **Connections:** one per browser session, reconnected automatically if it drops.
- **Error messages:** rewritten in plain words, for example wrong password, database not found, firewall, untrusted certificate, or server not reachable.
- **Retries:** one retry on brief network/DNS errors (this happened with Azure SQL on the office network). For Oracle, ORA-01466 is retried right after tables are re-created.
- **Large databases:** row counts come from catalogue statistics (no full table scans), and the schema read is capped at 200 tables.

### 1.8 Testing

| Test set | Count | What it covers |
|---|---|---|
| `tests/test_connectors.py` | 76 | Read-only checks for each dialect, every sign-in method's connection settings, secrets never printed, dialect prompts, agent self-correction |
| `tests/test_connstr.py` | 54 | Every connection-string format and sign-in keyword |
| `tests/test_live_databases.py` | 24 (8 per engine) | Real SQL Server, PostgreSQL and Oracle: connect, read the schema, dialect queries, **writes blocked by the database**, timeouts and recovery, wrong password, agent end-to-end, every connection-string format |

- **Full suite:** 179 passed locally. **CI:** 5 GitHub Actions jobs (Python 3.11–3.14, plus the live-database job) all passed on `cda8896`.
- **Manual checks on real servers:**
  - Your on-premises SQL Server 2016 (192.168.10.119, SQL login): 198 tables connected.
  - Your **Azure SQL ShopKartLab**, using your pasted `Authentication=ActiveDirectoryDefault` string: 7 tables, about 24.5 lakh rows.
  - LocalDB with Windows authentication.
  - PostgreSQL with password and with an SSL client certificate.
  - Oracle with Easy Connect and with a SID.
- **Not tried against a real server yet:** Entra password/interactive/service principal/managed identity, AWS IAM, Kerberos, Oracle wallet/token/external. These are covered by unit tests only, because they need cloud or enterprise setups.

---

## 2. Why Docker is involved

**Short answer: Docker is used only for testing. You don't need Docker to run talk2sql.** The app connects to whatever database server you point it at.

### Why we used it

1. **We needed real servers to test against.** Unit tests can check that a connection string *looks* right. Only a real server proves that sign-in works, that the database itself blocks writes in a read-only transaction, and that timeouts and reconnects work. This PC had no PostgreSQL or Oracle installed. Docker starts an official server image in seconds without installing anything on Windows:

   | Container | Image | Used for |
   |---|---|---|
   | `t2s-pg` | `postgres:17-alpine` (port 55432) | Password sign-in, passwordless, **SSL client certificates** (we made our own certificate authority and `pg_hba.conf`), read-only role |
   | `t2s-ora` | `gvenzl/oracle-free:23-slim-faststart` (port 51521) | Password, Easy Connect, SID, read-only user, `ORA-01456` write blocking |

   SQL Server was tested on **LocalDB**, which was already on this PC. An early SQL Server container was removed once LocalDB covered it.

2. **Throwaway and repeatable.** The containers hold only synthetic hospital data and test-only passwords. They can be deleted and re-created at any time, and nothing touches your real databases.

3. **CI does the same thing.** GitHub Actions starts the same images (plus SQL Server 2022) as *service containers*, so every push runs the live tests on real servers.

4. **Reproducing the CI failure.** When the CI job failed while installing the Microsoft ODBC driver, we ran an `ubuntu:24.04` container locally. That reproduced the GitHub runner, so we could confirm the fix before pushing it.

### What you need on your own machine

- **Python packages:** `pip install -r requirements.txt`.
- **SQL Server / Azure SQL:** [Microsoft ODBC Driver 18 for SQL Server](https://learn.microsoft.com/sql/connect/odbc/download-odbc-driver-for-sql-server).
- **No Docker.** Docker is needed only if you want to run the live tests on your own throwaway servers.

---

## 3. Possible enhancements

### Quick wins (days)

| # | Enhancement | Why |
|---|---|---|
| 1 | **Saved connections** (encrypted, without passwords, or using the Windows Credential Manager) | No retyping the server and database every time |
| 2 | **Schema / table picker** before introspecting | Large databases like your 198-table server: give Gemini only the tables that matter, for better SQL and fewer tokens |
| 3 | **Export results** to CSV / Excel, and copy the SQL | Users take answers into reports |
| 4 | **Query history** for each connection, with re-run | Repeat checks without asking again |
| 5 | **"Explain this SQL"** in plain English, under each query | Builds trust for users who don't write SQL |
| 6 | **Business glossary** (`revenue = SUM(amount) WHERE status='paid'`) given to Gemini | Answers that match the company's own definitions |

### Medium (weeks)

| # | Enhancement | Why |
|---|---|---|
| 7 | **More engines:** MySQL / MariaDB, Snowflake, BigQuery, Databricks, DuckDB/Parquet | Same connector interface; reaches many more teams |
| 8 | **Relevant-schema retrieval** (embeddings over tables/columns) | Scales to thousands of tables without sending the whole schema |
| 9 | **Learn from good answers:** store question → SQL pairs a user marked correct, and use them as examples | Accuracy improves on each database over time |
| 10 | **Dashboards:** pin charts and refresh them on a schedule | Turns one-off questions into a live report |
| 11 | **Cost and usage panel:** Gemini tokens per question, monthly total against your ₹ cap | Keeps spending visible |
| 12 | **Test Entra and cloud sign-in on real cloud services** in CI (Azure SQL with a service principal, RDS with IAM) | Closes the "unit-tested only" gap |

### Bigger (product level)

| # | Enhancement | Why |
|---|---|---|
| 13 | **Multi-user deployment** (Docker image plus Azure App Service / Container Apps) with **Entra single sign-on** | Teams use one shared, secured instance |
| 14 | **Row-level / column-level masking** (hide PII columns such as phone, email, Aadhaar from Gemini and results) | Needed for real hospital or customer data |
| 15 | **Audit log** of who asked what, the SQL that ran, and how many rows came back | Compliance and trust |
| 16 | **Admin policies:** allowed schemas, row limits and timeouts per connection | Safe rollout to non-technical users |
| 17 | **Scheduled insights:** "email me if sales drop 20 % week over week" | Moves from ask-when-needed to proactive alerts |
| 18 | **Voice input / Indian languages** (Hindi, Telugu, …) through Gemini | Opens the app to more users |

### Suggested next three

1. **Schema picker plus relevant-schema retrieval (#2, #8):** the biggest accuracy gain on large real databases like yours.
2. **PII masking (#14):** needed before pointing it at real hospital or customer data.
3. **Saved connections and query history (#1, #4):** the biggest day-to-day convenience.
