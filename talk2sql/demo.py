"""Demo mode: canned Gemini answers for the example questions, so anyone can try the UI
without an API key (and screenshots cost nothing). Queries still run for real."""

from __future__ import annotations

from .formatting import format_number, humanize_column, is_temporal


def _num(s: str):
    try:
        return int(s)
    except ValueError:
        try:
            return float(s)
        except ValueError:
            return s


def _label(col: str) -> str:
    return humanize_column(col).replace(" (₹)", "").replace(" (%)", " rate")


def _month(s: str) -> str:
    try:
        from datetime import datetime
        return datetime.strptime(s, "%Y-%m").strftime("%B %Y")
    except ValueError:
        return s


_DELIVERED = "o.status NOT IN ('Cancelled', 'Returned')"

# question -> (list of plans; the first may be deliberately wrong to show self-correction)
_PLANS: dict[str, list[dict]] = {
    "Top 5 customers by total revenue": [{
        "sql": f"""SELECT
  c.name AS customer,
  c.city,
  ROUND(SUM(oi.quantity * oi.unit_price_inr), 2) AS total_revenue_inr
FROM customers c
JOIN orders o ON o.customer_id = c.id
JOIN order_items oi ON oi.order_id = o.id
WHERE {_DELIVERED}
GROUP BY c.id
ORDER BY total_revenue_inr DESC
LIMIT 5""",
        "explanation": "Adds up the value of every non-cancelled, non-returned order per customer "
                       "and keeps the five highest.",
        "chart_type": "bar", "chart_x": "customer", "chart_y": "total_revenue_inr",
        "follow_ups": ["Average order value by customer segment",
                       "Monthly revenue trend for 2026"],
    }],
    "Monthly revenue trend for 2026": [{
        "sql": f"""SELECT
  strftime('%Y-%m', o.order_date) AS month,
  COUNT(DISTINCT o.id) AS orders,
  ROUND(SUM(oi.quantity * oi.unit_price_inr), 2) AS revenue_inr
FROM orders o
JOIN order_items oi ON oi.order_id = o.id
WHERE o.order_date >= '2026-01-01'
  AND {_DELIVERED}
GROUP BY month
ORDER BY month""",
        "explanation": "Groups 2026 orders by month and sums their value, excluding cancelled "
                       "and returned orders.",
        "chart_type": "line", "chart_x": "month", "chart_y": "revenue_inr",
        "follow_ups": ["Which product category sells best in Hyderabad?",
                       "Top 5 customers by total revenue"],
    }],
    "Which product category sells best in Hyderabad?": [
        {   # wrong column on purpose -> demonstrates the self-correction loop
            "sql": """SELECT p.category_name, SUM(oi.quantity) AS units
FROM products p JOIN order_items oi ON oi.product_id = p.id
GROUP BY 1""",
            "explanation": "", "chart_type": "bar", "chart_x": "category_name",
            "chart_y": "units", "follow_ups": [],
        },
        {
            "sql": f"""SELECT
  p.category,
  SUM(oi.quantity) AS units_sold,
  ROUND(SUM(oi.quantity * oi.unit_price_inr), 2) AS revenue_inr
FROM order_items oi
JOIN orders o ON o.id = oi.order_id
JOIN customers c ON c.id = o.customer_id
JOIN products p ON p.id = oi.product_id
WHERE c.city = 'Hyderabad'
  AND {_DELIVERED}
GROUP BY p.category
ORDER BY revenue_inr DESC""",
            "explanation": "Ranks product categories by revenue from customers based in "
                           "Hyderabad, ignoring cancelled and returned orders.",
            "chart_type": "bar", "chart_x": "category", "chart_y": "revenue_inr",
            "follow_ups": ["What percentage of orders were cancelled or returned, by channel?",
                           "Total revenue, orders and average order value in 2026"],
        },
    ],
    "What percentage of orders were cancelled or returned, by channel?": [{
        "sql": """SELECT
  channel,
  COUNT(*) AS total_orders,
  SUM(CASE WHEN status IN ('Cancelled', 'Returned') THEN 1 ELSE 0 END) AS cancelled_or_returned,
  ROUND(100.0 * SUM(CASE WHEN status IN ('Cancelled', 'Returned') THEN 1 ELSE 0 END)
        / COUNT(*), 1) AS cancel_return_pct
FROM orders
GROUP BY channel
ORDER BY cancel_return_pct DESC""",
        "explanation": "For each sales channel, counts all orders and the share that ended up "
                       "cancelled or returned.",
        "chart_type": "bar", "chart_x": "channel", "chart_y": "cancel_return_pct",
        "follow_ups": ["Monthly revenue trend for 2026"],
    }],
    "Average order value by customer segment": [{
        "sql": f"""WITH order_totals AS (
  SELECT
    o.id,
    c.segment,
    SUM(oi.quantity * oi.unit_price_inr) AS order_value
  FROM orders o
  JOIN customers c ON c.id = o.customer_id
  JOIN order_items oi ON oi.order_id = o.id
  WHERE {_DELIVERED}
  GROUP BY o.id
)
SELECT
  segment,
  COUNT(*) AS orders,
  ROUND(AVG(order_value), 2) AS avg_order_value_inr
FROM order_totals
GROUP BY segment
ORDER BY avg_order_value_inr DESC""",
        "explanation": "Works out each order's total value, then averages it within each "
                       "customer segment.",
        "chart_type": "bar", "chart_x": "segment", "chart_y": "avg_order_value_inr",
        "follow_ups": ["Top 5 customers by total revenue"],
    }],
    "Total revenue, orders and average order value in 2026": [{
        "sql": f"""SELECT
  ROUND(SUM(oi.quantity * oi.unit_price_inr), 2) AS total_revenue_inr,
  COUNT(DISTINCT o.id) AS orders,
  ROUND(SUM(oi.quantity * oi.unit_price_inr) / COUNT(DISTINCT o.id), 2) AS avg_order_value_inr
FROM orders o
JOIN order_items oi ON oi.order_id = o.id
WHERE o.order_date >= '2026-01-01'
  AND {_DELIVERED}""",
        "explanation": "Sums 2026 revenue from completed orders, counts those orders and "
                       "divides one by the other.",
        "chart_type": "none", "chart_x": "", "chart_y": "",
        "follow_ups": ["Monthly revenue trend for 2026",
                       "Average order value by customer segment"],
    }],
}

EXAMPLES = list(_PLANS)


def demo_generator():
    """A Generator with the same interface as gemini_generator()."""
    calls: dict[str, int] = {}

    def generate(system: str, prompt: str) -> dict:
        question = prompt.rsplit("Question:", 1)[-1].split("\n", 1)[0].strip()
        plans = next((v for k, v in _PLANS.items() if k.lower() == question.lower()), None)
        if plans is None:
            return {"answerable": False, "sql": "", "chart_type": "none", "chart_x": "",
                    "chart_y": "", "follow_ups": EXAMPLES[:3],
                    "explanation": "Demo mode only answers the example questions. Add a "
                                   "GEMINI_API_KEY to ask anything."}
        n = calls.get(question, 0)
        # Retries (prompt contains the error) move on to the next plan.
        idx = min(n, len(plans) - 1) if "It failed with this error" in prompt else 0
        calls[question] = idx + 1
        return {"answerable": True, **plans[idx]}

    def summarize(prompt: str) -> str:
        block = prompt.split("SQL result", 1)[-1].split("\n\n", 1)[0]  # table ends at blank line
        lines = block.splitlines()[1:]
        if len(lines) < 2:
            return ""
        header = [h.strip() for h in lines[0].split(",")]
        first = [_num(v.strip()) for v in lines[1].split(",")]
        fmt = [f"{_label(h)} {format_number(v, h)}" for h, v in zip(header, first)]
        rows = [ln for ln in lines[1:] if ln.strip()]
        if len(rows) == 1:
            return "In 2026 so far: " + ", ".join(fmt) + "."
        if is_temporal(header[0], [r.split(",")[0] for r in rows]):
            peak = max(rows, key=lambda r: _num(r.split(",")[-1].strip()) or 0).split(",")
            return (f"{_label(header[-1])} peaked in {_month(peak[0].strip())} at "
                    f"{format_number(_num(peak[-1].strip()), header[-1])}.")
        return (f"{first[0]} leads with {_label(header[-1]).lower()} of "
                f"{format_number(first[-1], header[-1])}.")

    generate.summarize = summarize  # type: ignore[attr-defined]
    return generate
