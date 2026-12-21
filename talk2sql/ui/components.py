"""Small HTML building blocks for the Streamlit UI. All dynamic text is HTML-escaped,
because it can come from the model or from the user's database."""

from __future__ import annotations

from html import escape
from pathlib import Path

import pandas as pd
import streamlit as st

from ..db import Table
from ..formatting import format_number, humanize_column, is_currency, is_percent

_CSS = (Path(__file__).with_name("styles.css")).read_text(encoding="utf-8")


def _svg(path: str, size: int = 16, color: str = "currentColor", stroke: float = 2) -> str:
    return (f'<svg width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" stroke="{color}" '
            f'stroke-width="{stroke}" stroke-linecap="round" stroke-linejoin="round">{path}</svg>')


ICON = {
    "db": '<ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5"/>'
          '<path d="M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
    "spark": '<path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z"/>'
             '<path d="M19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z"/>',
    "alert": '<circle cx="12" cy="12" r="9"/><path d="M12 8v5M12 16h.01"/>',
    "info": '<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/>',
    "shield": '<path d="M12 3l8 3v6c0 4.5-3.4 8.3-8 9-4.6-.7-8-4.5-8-9V6z"/><path d="M9 12l2 2 4-4"/>',
}


def inject_css() -> None:
    st.html(f"<style>{_CSS}</style>")


def html(markup: str) -> None:
    st.markdown(markup, unsafe_allow_html=True)


# ------------------------------------------------------------------ chrome
def brand() -> None:
    html(f"""<div class="t2s-brand">
      <div class="t2s-logo">{_svg(ICON['db'], 20, '#fff')}</div>
      <div><div class="t2s-brand-name">talk2sql</div>
      <div class="t2s-brand-sub">Natural-language analytics</div></div></div>""")


def section(label: str) -> None:
    html(f'<div class="t2s-section">{escape(label)}</div>')


def topbar(title: str, subtitle: str, pills: list[tuple[str, str]]) -> None:
    """pills: list of (dot_class or '', text). dot_class in {'', 'demo', 'off', 'none'}."""
    def dot(d: str) -> str:
        return "" if d == "none" else f'<span class="t2s-dot {d}"></span>'

    chips = "".join(f'<span class="t2s-pill">{dot(d)}{escape(t)}</span>' for d, t in pills)
    html(f"""<div class="t2s-topbar"><div><div class="t2s-title">{escape(title)}</div><p>{escape(subtitle)}</p></div>
      <div class="t2s-pills">{chips}</div></div>""")


def hero(db_name: str) -> None:
    html(f"""<div class="t2s-hero">
      <span class="t2s-eyebrow">{_svg(ICON['spark'], 13)} Powered by Gemini · read-only</span>
      <div class="t2s-hero-title">What would you like to know?</div>
      <p>Ask a question about <b>{escape(db_name)}</b> in plain English. talk2sql writes the SQL,
      runs it safely, and turns the result into a chart and a one-line insight.</p></div>""")


def kpis(items: list[tuple[str, str, str]], *, big: bool = False) -> None:
    cards = "".join(
        f'<div class="t2s-kpi"><div class="t2s-kpi-label" title="{escape(label)}">{escape(label)}</div>'
        f'<div class="t2s-kpi-value" title="{escape(value)}">{escape(value)}</div>'
        f'{f"<div class=t2s-kpi-hint>{escape(hint)}</div>" if hint else ""}</div>'
        for label, value, hint in items)
    html(f'<div class="t2s-kpis{" big" if big else ""}">{cards}</div>')


def subhead(text: str) -> None:
    html(f'<div class="t2s-subhead">{escape(text)}</div>')


# ------------------------------------------------------------------ answer pieces
def user_message(text: str) -> None:
    html(f'<div class="t2s-user-msg">{escape(text)}</div>')


def explanation(text: str) -> None:
    if text:
        html(f'<div class="t2s-answer-sub">{escape(text)}</div>')


def insight(text: str) -> None:
    html(f"""<div class="t2s-insight"><div class="t2s-insight-icon">{_svg(ICON['spark'], 15, '#fff')}</div>
      <div><div class="t2s-insight-label">Insight</div>
      <div class="t2s-insight-text">{escape(text)}</div></div></div>""")


def meta(chips: list[tuple[str, str]]) -> None:
    """chips: list of (kind, text), kind in {'', 'ok', 'warn'}."""
    html('<div class="t2s-meta">' + "".join(
        f'<span class="t2s-chip {k}">{escape(t)}</span>' for k, t in chips) + "</div>")


def alert(kind: str, title: str, text: str) -> None:
    icon, color = (ICON["alert"], "#B91C1C") if kind == "error" else (ICON["info"], "#B45309")
    css_kind = "info" if kind == "warn" else kind
    html(f"""<div class="t2s-alert {css_kind}"><div class="t2s-alert-icon">{_svg(icon, 16, color)}</div>
      <div><div class="t2s-alert-title">{escape(title)}</div>
      <div class="t2s-alert-text">{escape(text)}</div></div></div>""")


SAFETY_TEXT = {
    "sqlite": "Opened read-only; writes, schema changes and ATTACH are blocked.",
    "sqlserver": "Only single SELECTs pass; every query runs in a transaction that is rolled back.",
    "azuresql": "Only single SELECTs pass; every query runs in a transaction that is rolled back.",
    "postgres": "Only single SELECTs pass, inside a READ ONLY transaction that is rolled back.",
    "oracle": "Only single SELECTs pass, inside SET TRANSACTION READ ONLY, then rolled back.",
}


def safety_note(engine: str = "sqlite") -> None:
    extra = "" if engine == "sqlite" else " Best with a read-only database account."
    html(f"""<div class="t2s-safe">{_svg(ICON['shield'], 16, '#047857')}
      <div><b>Read-only by design.</b> {escape(SAFETY_TEXT.get(engine, SAFETY_TEXT['sqlite']))}
      Max 1,000 rows · 10 s timeout.{extra}</div></div>""")


def connection_card(engine: str, description: str, info: str) -> None:
    detail = description.split(" · ", 1)[1] if " · " in description else description
    html(f"""<div class="t2s-conn"><div class="t2s-conn-head"><span class="t2s-dot"></span>
      <b>{escape(engine)}</b><span class="t2s-conn-state">Connected</span></div>
      <div class="t2s-conn-detail" title="{escape(detail)}">{escape(detail)}</div>
      {f'<div class="t2s-conn-info" title="{escape(info)}">{escape(info)}</div>' if info else ''}</div>""")


# ------------------------------------------------------------------ schema
def schema_table(t: Table) -> None:
    fks = {c for c, _, _ in t.foreign_keys}
    rows = []
    for c in t.columns:
        badges = []
        if c.pk:
            badges.append('<span class="t2s-badge pk">PK</span>')
        if c.name in fks:
            badges.append('<span class="t2s-badge fk">FK</span>')
        badges.append(f'<span class="t2s-badge">{escape((c.type or "ANY").upper())}</span>')
        rows.append(f'<li><span class="t2s-col-name" title="{escape(c.name)}">{escape(c.name)}</span>'
                    f'<span class="t2s-badges">{"".join(badges)}</span></li>')
    html(f'<ul class="t2s-cols">{"".join(rows)}</ul>')


# ------------------------------------------------------------------ results table
def column_config(df: pd.DataFrame) -> dict:
    """Readable headers. Number formatting is done by the Styler (Indian digit grouping)."""
    return {col: (st.column_config.NumberColumn(humanize_column(col))
                  if pd.api.types.is_numeric_dtype(df[col])
                  else st.column_config.TextColumn(humanize_column(col)))
            for col in df.columns}


def _display_value(col: str, v) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return "—"
    v = _py(v)
    if is_currency(col) and isinstance(v, float) and not v.is_integer():
        whole, frac = divmod(round(abs(v), 2), 1)
        return f"{'-' if v < 0 else ''}₹{format_number(int(whole))}.{round(frac * 100):02d}"
    return format_number(v, col)


def result_table(df: pd.DataFrame, key: str) -> None:
    numeric = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])
               and not c.lower().endswith("id")]
    styled = df.style.format({c: (lambda v, c=c: _display_value(c, v)) for c in numeric})
    height = min(460, 35 * (len(df) + 1) + 3)
    st.dataframe(styled, column_config=column_config(df), hide_index=True, width="stretch",
                 height=height, key=key)


def single_row_kpis(df: pd.DataFrame) -> None:
    row = df.iloc[0]
    kpis([(humanize_column(c), format_number(_py(row[c]), c), "") for c in df.columns], big=True)


def _py(v):
    """numpy scalar -> python scalar."""
    return v.item() if hasattr(v, "item") else v
