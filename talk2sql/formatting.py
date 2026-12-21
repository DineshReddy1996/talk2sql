"""Pure display helpers: SQL layout, Indian number formatting, column labels, error messages."""

from __future__ import annotations

import re

_ACRONYMS = {"id": "ID", "sku": "SKU", "url": "URL", "gst": "GST", "aov": "AOV", "ytd": "YTD"}
_TEMPORAL_NAME = re.compile(r"(date|month|year|day|week|quarter|period|time)", re.I)
_TEMPORAL_VALUE = re.compile(r"^\d{4}(-\d{2}){0,2}([ T].*)?$")


# ------------------------------------------------------------------ column semantics
def is_currency(col: str) -> bool:
    c = col.lower()
    return c.endswith(("_inr", "_rs", "_rupees")) or c in {"inr", "revenue", "sales", "amount"}


def is_percent(col: str) -> bool:
    c = col.lower()
    return c.endswith(("_pct", "_percent", "_percentage", "_rate")) or c in {"pct", "percent"}


def humanize_column(col: str) -> str:
    """total_revenue_inr -> 'Total revenue (₹)', cancel_return_pct -> 'Cancel return (%)'."""
    parts = [p for p in re.split(r"[_\s]+", col.strip()) if p]
    if not parts:
        return col
    suffix = ""
    if parts[-1].lower() in {"inr", "rs", "rupees"}:
        parts, suffix = parts[:-1], " (₹)"
    elif parts[-1].lower() in {"pct", "percent", "percentage"}:
        parts, suffix = parts[:-1], " (%)"
    words = [_ACRONYMS.get(p.lower(), p.lower()) for p in parts] or [col]
    words[0] = words[0][:1].upper() + words[0][1:]
    return " ".join(words) + suffix


def is_temporal(name: str, values) -> bool:
    """True if a column looks like dates/months (by name or by its values)."""
    sample = [str(v) for v in list(values)[:20] if v is not None]
    if sample and all(_TEMPORAL_VALUE.match(s) for s in sample):
        return True
    return bool(_TEMPORAL_NAME.search(name)) and not any(s.isalpha() for s in sample)


# ------------------------------------------------------------------ numbers
def indian_group(n: int) -> str:
    """1234567 -> '12,34,567' (lakh/crore grouping)."""
    s = str(abs(int(n)))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        head = ",".join(re.findall(r"\d{1,2}", head[::-1]))[::-1]
        s = f"{head},{tail}"
    return ("-" if n < 0 else "") + s


def format_number(value, col: str = "", *, compact: bool = False) -> str:
    """Format a value for display based on what its column holds."""
    if value is None:
        return "—"
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return str(value)
    if is_percent(col):
        return f"{value:.1f}%"
    if compact and abs(value) >= 1e5:
        for size, unit in ((1e7, " Cr"), (1e5, " L")):
            if abs(value) >= size:
                out = f"{value / size:.2f}".rstrip("0").rstrip(".") + unit
                return ("₹" + out) if is_currency(col) else out
    if is_currency(col):
        whole = int(round(value))
        if isinstance(value, float) and abs(value) < 1000 and value != whole:
            return f"₹{value:,.2f}"
        return f"₹{indian_group(whole)}"
    if isinstance(value, float) and not value.is_integer():
        return f"{value:,.2f}"
    return indian_group(int(value))


# ------------------------------------------------------------------ SQL
_CLAUSES = (r"WITH|SELECT|FROM|(?:LEFT |RIGHT |INNER |FULL |CROSS )?(?:OUTER )?JOIN|WHERE|"
            r"GROUP BY|HAVING|ORDER BY|LIMIT|UNION ALL|UNION|EXCEPT|INTERSECT")
# Lookbehinds stop "LEFT JOIN" / "GROUP BY" style pairs from being split in the middle.
_CLAUSE_RE = re.compile(
    rf"(?<!LEFT)(?<!RIGHT)(?<!INNER)(?<!FULL)(?<!CROSS)(?<!OUTER)(?<!UNION)\s+(?=(?:{_CLAUSES})\b)",
    re.I)


def format_sql(sql: str) -> str:
    """Put each main clause on its own line if the model returned a one-liner."""
    s = sql.strip()
    if "\n" in s:
        return s
    s = _CLAUSE_RE.sub("\n", s)
    s = re.sub(r"\s+(AND|OR)\s+", r"\n  \1 ", s, flags=re.I)
    return s


# ------------------------------------------------------------------ errors
def friendly_error(message: str) -> tuple[str, str]:
    """Map a raw error to (headline, what to do)."""
    m = message.lower()
    if m.startswith("database connection failed"):
        return ("Lost the connection to the database",
                "Use Reload or Edit next to the connection in the sidebar to reconnect, then ask again. "
                + message.split(":", 1)[-1].strip()[:200])
    if "404" in m and ("model" in m or "not_found" in m):
        return ("This Gemini model isn't available",
                "Open Settings in the sidebar and pick a current model, for example "
                "gemini-3.5-flash-lite.")
    if "api key" in m or "api_key" in m or "401" in m or "permission_denied" in m or "403" in m:
        return ("Gemini rejected the API key",
                "Check GEMINI_API_KEY in your .env file, or create a new key in Google AI Studio.")
    if any(w in m for w in ("503", "unavailable", "high demand", "overloaded", "500 internal",
                            "502", "504", "deadline_exceeded")):
        return ("Gemini is busy right now",
                "Google's servers are under heavy load. This is temporary: talk2sql already "
                "retried a few times. Try again in a few seconds.")
    if "429" in m or "resource_exhausted" in m or "quota" in m:
        return ("Gemini rate limit or quota reached",
                "Wait a minute and try again. If billing is on, check your prepay credit balance "
                "and spend cap in AI Studio.")
    if "timeout" in m or "took longer" in m:
        return ("The query took too long",
                "Try narrowing the question, for example to one year or one city.")
    if "could not produce a working query" in m:
        return ("Couldn't write a working query",
                "Try rephrasing the question using names from the schema in the sidebar.")
    if "only read-only" in m or "blocked" in m:
        return ("That would change data, so it was blocked",
                "talk2sql only runs read-only questions.")
    if "demo mode" in m:
        return ("Demo mode", message)
    return ("Something went wrong", "See the technical details below.")
