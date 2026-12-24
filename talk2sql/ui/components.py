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
    "rows": '<path d="M3 5h18M3 12h18M3 19h18"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "lock": '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
    "check": '<path d="M5 12l5 5L20 7"/>',
    "chart": '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
    "shield": '<path d="M12 3l8 3v6c0 4.5-3.4 8.3-8 9-4.6-.7-8-4.5-8-9V6z"/><path d="M9 12l2 2 4-4"/>',
}


def inject_css() -> None:
    st.html(f"<style>{_CSS}</style>")


def html(markup: str) -> None:
    st.markdown(markup, unsafe_allow_html=True)


# ------------------------------------------------------------------ chrome
def brand(version: str = "") -> None:
    v = f'<span class="t2s-version">v{escape(version)}</span>' if version else ""
    html(f"""<div class="t2s-brand">
      <div class="t2s-logo">{_svg(ICON['db'], 18, '#fff')}</div>
      <div><div class="t2s-brand-name">talk2sql{v}</div>
      <div class="t2s-brand-sub">Natural-language analytics</div></div></div>""")


def section(label: str, count: str = "") -> None:
    c = f'<span class="count">{escape(count)}</span>' if count else ""
    html(f'<div class="t2s-section"><span>{escape(label)}</span>{c}</div>')


def topbar(title: str, crumbs: list[str], stats: list[tuple[str, str]],
           pills: list[tuple[str, str]]) -> None:
    """crumbs: breadcrumb labels (first one gets the engine badge); stats: (value, label);
    pills: (dot_class, text) with dot_class in {'', 'demo', 'off', 'none', 'mono'}."""
    def pill(d: str, t: str) -> str:
        if d in ("none", "mono"):
            return f'<span class="t2s-pill {d}">{escape(t)}</span>'
        return f'<span class="t2s-pill"><span class="t2s-dot {d}"></span>{escape(t)}</span>'

    trail = ""
    for i, c in enumerate(crumbs):
        if i:
            trail += '<span class="sep">/</span>'
        trail += (f'<span class="t2s-engine">{_svg(ICON["db"], 12)}{escape(c)}</span>' if i == 0
                  else f"<span>{escape(c)}</span>")
    st_html = "".join(f"<span><b>{escape(v)}</b> {escape(l)}</span>" for v, l in stats)
    html(f"""<div class="t2s-topbar"><div style="min-width:0">
      <div class="t2s-crumbs">{trail}</div>
      <div class="t2s-title" title="{escape(title)}">{escape(title)}</div>
      {f'<div class="t2s-stats">{st_html}</div>' if stats else ''}</div>
      <div class="t2s-pills">{"".join(pill(d, t) for d, t in pills)}</div></div>""")


def welcome(db_name: str, stats: list[tuple[str, str, str]]) -> None:
    """Empty-state panel: what the app does + a stat strip for the connected database."""
    strip = "".join(
        f'<div><div class="t2s-kpi-label">{escape(l)}</div>'
        f'<div class="t2s-kpi-value" title="{escape(v)}">{escape(v)}</div>'
        f'<div class="t2s-kpi-hint" title="{escape(h)}">{escape(h)}</div></div>' for l, v, h in stats)
    html(f"""<div class="t2s-welcome"><div class="t2s-welcome-body">
      <span class="t2s-eyebrow">{_svg(ICON['spark'], 12)} Gemini · read-only SQL</span>
      <div class="t2s-welcome-title">What would you like to know?</div>
      <p>Ask about <b>{escape(db_name)}</b> in plain English. talk2sql writes the SQL, runs it
      read-only, and answers with a chart, a table and a one-line insight.</p>
      <div class="t2s-steps"><span class="t2s-step"><i>1</i>Ask a question</span>
      <span class="t2s-step"><i>2</i>Review the SQL</span>
      <span class="t2s-step"><i>3</i>Explore the chart &amp; table</span></div></div>
      <div class="t2s-strip">{strip}</div></div>""")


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
    html(f"""<div class="t2s-insight"><div class="t2s-insight-icon">{_svg(ICON['spark'], 16)}</div>
      <div><div class="t2s-insight-label">Key insight</div>
      <div class="t2s-insight-text">{escape(text)}</div></div></div>""")


_CHIP_ICON = {"rows": "rows", "ms": "clock", "ok": "lock", "fix": "check"}


def answer_head(chips: list[tuple[str, str]], label: str = "Answer") -> None:
    """Card header: label on the left, run facts on the right. chips: (kind, text) where kind
    is '', 'ok' or 'warn', optionally prefixed with an icon key: 'rows:', 'ms:', 'ok:'."""
    html(f"""<div class="t2s-answer-head"><span class="t2s-answer-label">{_svg(ICON['chart'], 15)}{escape(label)}</span>
      {_chips(chips)}</div>""")


def _chips(chips: list[tuple[str, str]]) -> str:
    out = []
    for kind, text in chips:
        icon_key, _, k = kind.rpartition(":")
        icon = _svg(ICON[_CHIP_ICON[icon_key]], 11) if icon_key in _CHIP_ICON else ""
        out.append(f'<span class="t2s-chip {k}">{icon}{escape(text)}</span>')
    return '<div class="t2s-meta">' + "".join(out) + "</div>"


def meta(chips: list[tuple[str, str]]) -> None:
    html(_chips(chips))


def followups_label() -> None:
    html('<div class="t2s-followups-label">Suggested follow-ups</div>')


_ALERT = {"error": ("alert", "#B91C1C"), "warn": ("alert", "#B45309"), "info": ("info", "#1D4ED8")}


def alert(kind: str, title: str, text: str) -> None:
    """kind: 'info' (blue, neutral guidance), 'warn' (amber, recoverable) or 'error' (red)."""
    icon, color = _ALERT.get(kind, _ALERT["info"])
    html(f"""<div class="t2s-alert {kind if kind in _ALERT else 'info'}">
      <div class="t2s-alert-icon">{_svg(ICON[icon], 18, color)}</div>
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
    html(f"""<div class="t2s-safe">{_svg(ICON['shield'], 15, '#047857')}
      <div><b>Read-only by design.</b> {escape(SAFETY_TEXT.get(engine, SAFETY_TEXT['sqlite']))}
      Max 1,000 rows · 10 s per query.{extra}</div></div>""")


def more_tables(n: int) -> None:
    html(f'<div class="t2s-more">+ {n} more — search to find them</div>')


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
