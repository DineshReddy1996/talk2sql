import pandas as pd
import pytest

from talk2sql.demo import EXAMPLES, demo_generator
from talk2sql.agent import NL2SQLAgent
from talk2sql.formatting import (format_number, format_sql, friendly_error, humanize_column,
                                 indian_group, is_temporal)
from talk2sql.seed import build
from talk2sql.ui.charts import build_chart, pick_axes


@pytest.mark.parametrize("n,out", [(0, "0"), (999, "999"), (1000, "1,000"), (128304, "1,28,304"),
                                   (12345678, "1,23,45,678"), (-150000, "-1,50,000")])
def test_indian_grouping(n, out):
    assert indian_group(n) == out


def test_format_number():
    assert format_number(128304.35, "total_revenue_inr") == "₹1,28,304"
    assert format_number(499.5, "price_inr") == "₹499.50"
    assert format_number(12.345, "cancel_return_pct") == "12.3%"
    assert format_number(2500000.0, "revenue_inr", compact=True) == "₹25 L"
    assert format_number(3000, "orders") == "3,000"
    assert format_number(None, "x") == "—"


@pytest.mark.parametrize("col,label", [
    ("total_revenue_inr", "Total revenue (₹)"), ("cancel_return_pct", "Cancel return (%)"),
    ("customer_id", "Customer ID"), ("month", "Month")])
def test_humanize_column(col, label):
    assert humanize_column(col) == label


def test_is_temporal():
    assert is_temporal("month", ["2026-01", "2026-02"])
    assert is_temporal("x", ["2026-01-05", "2026-02-01"])
    assert not is_temporal("city", ["Hyderabad", "Pune"])
    assert not is_temporal("day_name", ["Monday", "Tuesday"])


def test_format_sql_splits_one_liners_only():
    one = "SELECT a FROM t LEFT JOIN u ON u.id = t.id WHERE x = 1 AND y = 2 GROUP BY a ORDER BY a LIMIT 5"
    out = format_sql(one)
    assert out.splitlines()[0] == "SELECT a"
    assert "LEFT JOIN u ON u.id = t.id" in out.splitlines()
    assert "  AND y = 2" in out.splitlines()
    multi = "SELECT a\nFROM t"
    assert format_sql(multi) == multi


@pytest.mark.parametrize("msg,headline", [
    ("404 NOT_FOUND models/gemini-2.5-flash is no longer available", "isn't available"),
    ("429 RESOURCE_EXHAUSTED", "quota"),
    ("400 API key not valid", "API key"),
])
def test_friendly_error(msg, headline):
    assert headline in friendly_error(msg)[0]


def test_chart_choice():
    bars = pd.DataFrame({"city": ["A", "B", "C"], "revenue_inr": [3.0, 1.0, 2.0]})
    assert build_chart(bars, "bar", "city", "revenue_inr") is not None
    trend = pd.DataFrame({"month": ["2026-01", "2026-02"], "orders": [5, 7]})
    assert build_chart(trend, "none", "", "") is not None          # detected as time series
    assert build_chart(bars.head(1), "bar", "city", "revenue_inr") is None   # single row
    assert pick_axes(bars, "nope", "nope") == ("city", "revenue_inr")      # bad hint -> fallback
    assert build_chart(pd.DataFrame({"a": [1, 2]}), "bar", "a", "a") is None  # nothing to plot


def test_every_demo_example_runs(tmp_path):
    db = build(tmp_path / "shop.db")
    agent = NL2SQLAgent(db, demo_generator())
    for q in EXAMPLES:
        ans = agent.ask(q)
        assert ans.ok, (q, ans.error)
        assert ans.result.rows
        assert agent.explain_result(ans)
    assert len(agent.ask("Which product category sells best in Hyderabad?").attempts) == 2
    assert not agent.ask("what's the weather").ok


def test_friendly_error_for_overload():
    title, hint = friendly_error("Gemini request failed: 503 UNAVAILABLE. This model is currently "
                                 "experiencing high demand.")
    assert title == "Gemini is busy right now" and "Try again" in hint
