"""Integration tests against real SQL Server / PostgreSQL / Oracle servers.

Skipped unless a DISPOSABLE test database is configured with a JSON ConnectionConfig, e.g.

    T2S_TEST_SQLSERVER='{"engine":"sqlserver","auth":"windows","host":"(localdb)\\\\MSSQLLocalDB","database":"talk2sql_demo"}'
    T2S_TEST_POSTGRES='{"engine":"postgres","auth":"password","host":"localhost","database":"demo","username":"postgres","password":"..."}'
    T2S_TEST_ORACLE='{"engine":"oracle","auth":"password","host":"localhost","service_name":"FREEPDB1","username":"demo","password":"..."}'

The account must be able to create tables: the hospital sample is (re)loaded into it.
CI runs these against service containers (see .github/workflows/ci.yml).
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from talk2sql.agent import NL2SQLAgent
from talk2sql.connectors import ConnectionConfig, ConnectionFailed, connect
from talk2sql.db import UnsafeQueryError

ENGINES = {"sqlserver": "T2S_TEST_SQLSERVER", "postgres": "T2S_TEST_POSTGRES", "oracle": "T2S_TEST_ORACLE"}

# Dialect-specific SQL for the same questions.
TOP_DEPTS = {
    "sqlserver": """SELECT TOP (3) d.name AS department, CAST(SUM(b.amount_inr) AS DECIMAL(18,2)) AS revenue_inr
                    FROM dbo.bills b JOIN dbo.admissions a ON a.id = b.admission_id
                    JOIN dbo.departments d ON d.id = a.department_id GROUP BY d.name ORDER BY revenue_inr DESC""",
    "postgres": """SELECT d.name AS department, ROUND(SUM(b.amount_inr), 2) AS revenue_inr
                   FROM bills b JOIN admissions a ON a.id = b.admission_id
                   JOIN departments d ON d.id = a.department_id GROUP BY d.name ORDER BY revenue_inr DESC LIMIT 3""",
    "oracle": """SELECT d.name AS department, ROUND(SUM(b.amount_inr), 2) AS revenue_inr
                 FROM bills b JOIN admissions a ON a.id = b.admission_id
                 JOIN departments d ON d.id = a.department_id GROUP BY d.name ORDER BY revenue_inr DESC
                 FETCH FIRST 3 ROWS ONLY""",
}
MONTHLY = {
    "sqlserver": "SELECT CONVERT(char(7), appointment_date, 126) AS month, COUNT(*) AS visits "
                 "FROM dbo.appointments GROUP BY CONVERT(char(7), appointment_date, 126) ORDER BY month",
    "postgres": "SELECT to_char(appointment_date, 'YYYY-MM') AS month, COUNT(*) AS visits FROM appointments "
                "GROUP BY 1 ORDER BY 1",
    "oracle": "SELECT TO_CHAR(appointment_date, 'YYYY-MM') AS month, COUNT(*) AS visits FROM appointments "
              "GROUP BY TO_CHAR(appointment_date, 'YYYY-MM') ORDER BY month",
}
SLOW = {
    "sqlserver": "SELECT SUM(CAST(a.amount_inr * b.amount_inr AS FLOAT) * c.beds) AS x FROM dbo.bills a "
                 "CROSS JOIN dbo.bills b CROSS JOIN dbo.departments c "
                 "WHERE (a.id + b.id + c.id) % 7 <> (a.id * b.id) % 5",
    "postgres": "SELECT COUNT(*) AS n FROM bills a, bills b, bills c",
    "oracle": "SELECT COUNT(*) AS n FROM bills a, bills b, bills c",
}
WRITE = {"sqlserver": "DELETE FROM dbo.departments", "postgres": "DELETE FROM departments",
         "oracle": "DELETE FROM departments"}
TABLES = {"admissions", "appointments", "bills", "departments", "doctors", "lab_tests", "patients"}


def _cfg(engine: str) -> ConnectionConfig | None:
    raw = os.getenv(ENGINES[engine])
    return ConnectionConfig(**json.loads(raw)) if raw else None


@pytest.fixture(scope="module", params=list(ENGINES))
def live(request):
    engine = request.param
    cfg = _cfg(engine)
    if cfg is None:
        pytest.skip(f"{ENGINES[engine]} not set")
    from talk2sql.samples.hospital import build
    from talk2sql.samples.load import DATA, load
    path = DATA / "hospital.db"
    if not path.exists():
        build(path)
    load(path, cfg, log=lambda *_: None)
    db = connect(cfg)
    yield engine, cfg, db
    db.close()


def test_connect_and_introspect(live):
    engine, _, db = live
    assert db.server_info()
    tables = {t.name.lower(): t for t in db.introspect(refresh=True)}
    assert TABLES <= set(tables)
    assert tables["bills"].row_count and tables["bills"].row_count > 1000
    assert any(c.pk for c in tables["patients"].columns)
    assert {ref.split(".")[-1].lower() for _, ref, _ in tables["admissions"].foreign_keys} >= \
        {"patients", "doctors", "departments"}


def test_dialect_queries(live):
    engine, _, db = live
    r = db.run_query(TOP_DEPTS[engine])
    assert r.columns == ["department", "revenue_inr"] and len(r.rows) == 3
    assert r.rows[0][1] >= r.rows[1][1] and isinstance(r.rows[0][1], (int, float))
    r = db.run_query(MONTHLY[engine], max_rows=5)
    assert r.truncated and len(r.rows) == 5 and len(r.rows[0][0]) == 7     # 'YYYY-MM'


def test_writes_blocked_by_guard_and_database(live):
    engine, _, db = live
    with pytest.raises(UnsafeQueryError):
        db.run_query(WRITE[engine])

    # Bypass the static guard on purpose: the database session must still not keep a write.
    def raw(conn):
        cur = conn.cursor()
        db._begin_read_only(conn, cur, 5)
        cur.execute(WRITE[engine])
    try:
        db._run(raw)
    except Exception:  # noqa: BLE001 - PostgreSQL/Oracle refuse inside READ ONLY
        pass
    assert db.run_query("SELECT COUNT(*) AS n FROM departments" if engine != "sqlserver"
                        else "SELECT COUNT(*) AS n FROM dbo.departments").rows[0][0] == 12


def test_timeout_and_recovery(live):
    engine, _, db = live
    t = time.time()
    with pytest.raises(TimeoutError):
        db.run_query(SLOW[engine], timeout_s=2)
    assert time.time() - t < 15
    assert db.run_query(MONTHLY[engine]).rows


def test_wrong_password(live):
    engine, cfg, _ = live
    if not cfg.password:
        pytest.skip("integrated auth")
    bad = ConnectionConfig(**{**cfg.__dict__, "password": cfg.password + "x"})
    with pytest.raises(ConnectionFailed):
        connect(bad)


def test_agent_self_corrects_dialect(live):
    engine, _, db = live
    wrong = "SELECT name FROM departments ORDER BY beds DESC LIMIT 1" if engine != "postgres" \
        else "SELECT TOP (1) name FROM departments ORDER BY beds DESC"
    right = {"sqlserver": "SELECT TOP (1) name FROM dbo.departments ORDER BY beds DESC, name",
             "postgres": "SELECT name FROM departments ORDER BY beds DESC, name LIMIT 1",
             "oracle": "SELECT name FROM departments ORDER BY beds DESC, name FETCH FIRST 1 ROWS ONLY"}[engine]
    calls = []

    def gen(system, prompt):
        calls.append(prompt)
        return dict(answerable=True, sql=wrong if len(calls) == 1 else right, explanation="",
                    chart_type="none", chart_x="", chart_y="", follow_ups=[])

    ans = NL2SQLAgent(db, gen).ask("Which department has the most beds?")
    assert ans.ok and len(ans.attempts) == 2 and ans.attempts[0].error
    assert "It failed with this error" in calls[1]
    assert ans.result.columns == ["name"] and len(ans.result.rows) == 1


def test_app_end_to_end(live, monkeypatch):
    """Full Streamlit run: connected server DB -> question -> chart/table, no exceptions."""
    from streamlit.testing.v1 import AppTest
    engine, _, db = live

    def fake_demo():
        def gen(system, prompt):
            return dict(answerable=True, sql=TOP_DEPTS[engine], explanation="Top departments.",
                        chart_type="bar", chart_x="department", chart_y="revenue_inr",
                        follow_ups=["Revenue by month?"])
        gen.summarize = lambda p: "Cardiology and Oncology lead revenue."
        return gen

    monkeypatch.setattr("talk2sql.demo.demo_generator", fake_demo)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=60)
    at.session_state["source"] = "Database"
    at.session_state["server_db"] = db
    at.session_state["server_cfg"] = db.cfg
    at.run()
    assert not at.exception
    at.chat_input[0].set_value("Top 3 departments by revenue").run()
    assert not at.exception
    assert any("Top departments." in m.value for m in at.markdown) or at.get("arrow_vega_lite_chart")
