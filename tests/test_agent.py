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
    ans = NL2SQLAgent(db, boom, sleep=lambda s: None).ask("x")
    assert not ans.ok and "429" in ans.error and ans.retryable


# ------------------------------------------------------------------ busy / overload handling
class Busy(Exception):
    """Mimics google.genai.errors.ServerError for a 503 high-demand response."""
    def __init__(self, code=503):
        super().__init__(f"{code} UNAVAILABLE. This model is currently experiencing high demand.")
        self.code = code


def flaky(failures, then, code=503):
    calls = {"n": 0}

    def gen(system, prompt):
        calls["n"] += 1
        if calls["n"] <= failures:
            raise Busy(code)
        return then
    gen.calls = calls
    return gen


def test_retries_busy_gemini_then_succeeds(db):
    sleeps, steps = [], []
    gen = flaky(2, plan("SELECT COUNT(*) AS n FROM orders"))
    agent = NL2SQLAgent(db, gen, sleep=sleeps.append, backoff_s=1.5)
    ans = agent.ask("count", on_step=steps.append)
    assert ans.ok and gen.calls["n"] == 3
    assert len(sleeps) == 2 and sleeps[1] > sleeps[0] >= 1.5        # exponential backoff
    assert any("Gemini is busy" in s for s in steps)


def test_gives_up_after_api_retries_and_marks_retryable(db):
    gen = flaky(99, plan("SELECT 1 AS x"))
    ans = NL2SQLAgent(db, gen, sleep=lambda s: None, api_retries=3).ask("x")
    assert not ans.ok and ans.retryable and gen.calls["n"] == 4
    assert "503" in ans.error


def test_non_transient_errors_are_not_retried(db):
    gen = flaky(99, plan("SELECT 1 AS x"), code=400)
    ans = NL2SQLAgent(db, gen, sleep=lambda s: None).ask("x")
    assert not ans.ok and not ans.retryable and gen.calls["n"] == 1


def test_is_transient():
    from talk2sql.agent import is_transient
    assert is_transient(Busy(503)) and is_transient(Busy(429))
    assert not is_transient(Busy(400)) and not is_transient(Busy(404))
    assert is_transient(RuntimeError("503 UNAVAILABLE high demand"))
    assert not is_transient(ValueError("no such column: foo"))


def test_fallback_model_used_when_primary_overloaded(monkeypatch, db):
    """gemini_generator tries GEMINI_FALLBACK_MODELS when the primary model is busy."""
    from types import SimpleNamespace

    from talk2sql.agent import gemini_generator

    seen = []

    class FakeModels:
        def generate_content(self, model, contents, config):
            seen.append(model)
            if model == "primary-model":
                raise Busy(503)
            return SimpleNamespace(parsed=None, text='{"answerable": true, "sql": "SELECT 1 AS x", '
                                   '"explanation": "", "chart_type": "none", "chart_x": "", '
                                   '"chart_y": "", "follow_ups": []}')

    monkeypatch.setenv("GEMINI_FALLBACK_MODELS", "backup-model")
    gen = gemini_generator(model="primary-model", client=SimpleNamespace(models=FakeModels()))
    ans = NL2SQLAgent(db, gen, sleep=lambda s: None, api_retries=0).ask("x")
    assert ans.ok and ans.model_used == "backup-model"
    assert seen == ["primary-model", "backup-model"]
