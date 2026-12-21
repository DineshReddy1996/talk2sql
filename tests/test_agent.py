"""Agent tests use a fake generator, so they run offline with no API key."""

from datetime import date

import pytest

from talk2sql.agent import NL2SQLAgent
from talk2sql.seed import build


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    return build(tmp_path_factory.mktemp("d") / "shop.db", n_customers=30, n_orders=100)


def plan(sql, chart="none", x="", y="", answerable=True, explanation="ok"):
    return {"answerable": answerable, "sql": sql, "explanation": explanation,
            "chart_type": chart, "chart_x": x, "chart_y": y, "follow_ups": []}


class FakeGemini:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.prompts = []

    def __call__(self, system, prompt):
        self.prompts.append(prompt)
        return self.responses.pop(0)


def test_happy_path(db):
    fake = FakeGemini(plan("SELECT category, COUNT(*) AS n FROM products GROUP BY 1",
                           "bar", "category", "n"))
    ans = NL2SQLAgent(db, fake, today=date(2026, 12, 21)).ask("products per category")
    assert ans.ok and len(ans.attempts) == 1
    assert len(ans.result.rows) == 5
    assert "Today's date: 2026-12-21" in fake.prompts[0]
    assert "TABLE products" in fake.prompts[0]


def test_self_corrects_after_error(db):
    fake = FakeGemini(
        plan("SELECT revenue FROM orders"),  # no such column
        plan("SELECT COUNT(*) AS n FROM orders"),
    )
    ans = NL2SQLAgent(db, fake).ask("how many orders")
    assert ans.ok and len(ans.attempts) == 2
    assert ans.attempts[0].error and "no such column" in ans.attempts[0].error
    assert "It failed with this error" in fake.prompts[1]


def test_unsafe_sql_is_retried_not_run(db):
    fake = FakeGemini(plan("DELETE FROM orders"), plan("SELECT COUNT(*) AS n FROM orders"))
    ans = NL2SQLAgent(db, fake).ask("count orders")
    assert ans.ok and ans.result.rows == [(100,)]
    assert "UnsafeQueryError" in ans.attempts[0].error


def test_gives_up_after_max_retries(db):
    fake = FakeGemini(*[plan("SELECT nope FROM nowhere")] * 3)
    ans = NL2SQLAgent(db, fake, max_retries=2).ask("??")
    assert not ans.ok and len(ans.attempts) == 3
    assert "Could not produce a working query" in ans.error


def test_unanswerable(db):
    fake = FakeGemini(plan("", answerable=False, explanation="No weather data in this database."))
    ans = NL2SQLAgent(db, fake).ask("what's the weather?")
    assert not ans.ok and "weather" in ans.error


def test_bad_chart_type_is_normalised(db):
    fake = FakeGemini(plan("SELECT 1 AS x", chart="pie"))
    ans = NL2SQLAgent(db, fake).ask("x")
    assert ans.plan.chart_type == "none"


def test_follow_up_history_in_prompt(db):
    fake = FakeGemini(plan("SELECT 1 AS x"))
    NL2SQLAgent(db, fake).ask("now only Hyderabad",
                              history=[("revenue by city", "SELECT city FROM customers")])
    assert "Q: revenue by city" in fake.prompts[0]


def test_generator_exception_is_reported(db):
    def boom(system, prompt):
        raise RuntimeError("429 quota exceeded")
    ans = NL2SQLAgent(db, boom).ask("x")
    assert not ans.ok and "429" in ans.error
