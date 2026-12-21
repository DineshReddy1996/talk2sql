"""Chart selection and styling (Altair). Picks a readable chart for the result:
- trends over time  -> smooth area + line with points
- category ranking  -> horizontal bars sorted by value (long labels stay readable),
                       top bar highlighted, value labels at bar ends
"""

from __future__ import annotations

import altair as alt
import pandas as pd

from ..formatting import humanize_column, is_currency, is_percent, is_temporal

PRIMARY = "#4F46E5"
PRIMARY_SOFT = "#A5B4FC"
INK = "#0F172A"
MUTED = "#64748B"
GRID = "#EEF1F6"
FONT = "Inter, system-ui, sans-serif"
MAX_BARS = 25


def pick_axes(df: pd.DataFrame, x: str, y: str) -> tuple[str, str] | None:
    """Use the model's suggestion when valid, otherwise first label + first numeric column."""
    numeric = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])]
    if x in df.columns and y in numeric and x != y:
        return x, y
    labels = [c for c in df.columns if c not in numeric]
    if labels and numeric:
        return labels[0], numeric[-1]
    return None


def _value_format(col: str) -> tuple[str, str]:
    """(tooltip format, axis labelExpr) — axis uses Indian units: K, L (lakh), Cr (crore)."""
    if is_percent(col):
        return ".1f", "format(datum.value, '.0f') + '%'"
    p = "'₹' + " if is_currency(col) else ""
    expr = (f"abs(datum.value) >= 1e7 ? {p}format(datum.value / 1e7, '.1~f') + ' Cr' : "
            f"abs(datum.value) >= 1e5 ? {p}format(datum.value / 1e5, '.1~f') + ' L' : "
            f"abs(datum.value) >= 1e3 ? {p}format(datum.value / 1e3, '.0f') + 'K' : "
            f"{p}format(datum.value, ',')")
    return (",.2f" if is_currency(col) else ","), expr


def build_chart(df: pd.DataFrame, chart_type: str, x: str, y: str) -> alt.Chart | None:
    """Return a styled chart, or None when a chart wouldn't help (single row, no numbers…)."""
    if len(df) < 2:
        return None
    axes = pick_axes(df, x, y)
    if axes is None:
        return None
    x, y = axes
    temporal = chart_type == "line" or is_temporal(x, df[x])
    if chart_type == "none" and not temporal:
        return None
    y_title = humanize_column(y)
    tip_fmt, label_expr = _value_format(y)
    prefix = "₹" if is_currency(y) else ""

    if temporal:
        data = df[[x, y]].copy()
        parsed = pd.to_datetime(data[x].astype(str), errors="coerce")
        if parsed.notna().all():
            data[x] = parsed
            x_enc = alt.X(f"{x}:T", title=None, axis=alt.Axis(format="%b %y", labelAngle=0,
                                                               tickCount="month", grid=False))
            tip_x = alt.Tooltip(f"{x}:T", title=humanize_column(x), format="%b %Y")
        else:
            x_enc = alt.X(f"{x}:O", title=None, sort=None, axis=alt.Axis(labelAngle=0, grid=False))
            tip_x = alt.Tooltip(f"{x}:O", title=humanize_column(x))
        y_enc = alt.Y(f"{y}:Q", title=y_title, axis=alt.Axis(labelExpr=label_expr, tickCount=5))
        tips = [tip_x, alt.Tooltip(f"{y}:Q", title=y_title, format=tip_fmt)]
        base = alt.Chart(data).encode(x=x_enc, y=y_enc, tooltip=tips)
        area = base.mark_area(
            interpolate="monotone", line=False,
            color=alt.Gradient(gradient="linear", x1=1, x2=1, y1=1, y2=0, stops=[
                alt.GradientStop(color="rgba(79,70,229,0.02)", offset=0),
                alt.GradientStop(color="rgba(79,70,229,0.22)", offset=1)]))
        line = base.mark_line(interpolate="monotone", color=PRIMARY, strokeWidth=2.5)
        points = base.mark_circle(size=55, color=PRIMARY, stroke="#fff", strokeWidth=1.5)
        chart = (area + line + points).properties(height=320)
    else:
        data = df[[x, y]].copy()
        data[x] = data[x].astype(str)
        data = data.sort_values(y, ascending=False).head(MAX_BARS)
        data["_label"] = data[y].map(lambda v: f"{prefix}{_short(v, y)}")
        top = data[y].max()
        y_enc = alt.Y(f"{x}:N", sort="-x", title=None,
                      axis=alt.Axis(labelLimit=240, labelPadding=8, ticks=False, domain=False))
        x_enc = alt.X(f"{y}:Q", title=y_title, axis=alt.Axis(labelExpr=label_expr, tickCount=5),
                      scale=alt.Scale(domainMax=float(top) * 1.15 if top > 0 else None))
        tips = [alt.Tooltip(f"{x}:N", title=humanize_column(x)),
                alt.Tooltip(f"{y}:Q", title=y_title, format=tip_fmt)]
        base = alt.Chart(data).encode(y=y_enc, x=x_enc, tooltip=tips)
        bars = base.mark_bar(cornerRadiusTopRight=6, cornerRadiusBottomRight=6, height={"band": .68}).encode(
            color=alt.condition(alt.datum[y] == top, alt.value(PRIMARY), alt.value(PRIMARY_SOFT)))
        labels = base.mark_text(align="left", dx=6, fontSize=12, fontWeight=600, color=INK).encode(
            text="_label:N")
        chart = (bars + labels).properties(height=max(150, 42 * len(data)))

    return (chart
            .configure(font=FONT, background="transparent")
            .configure_view(strokeWidth=0)
            .configure_axis(labelColor=MUTED, titleColor=MUTED, labelFontSize=12, titleFontSize=12,
                            titleFontWeight=500, gridColor=GRID, domainColor=GRID, tickColor=GRID)
            .configure_axisY(titlePadding=10))


def _short(v: float, col: str) -> str:
    if is_percent(col):
        return f"{v:.1f}%"
    a = abs(v)
    if a >= 1e7:
        return f"{v / 1e7:.2f} Cr"
    if a >= 1e5:
        return f"{v / 1e5:.2f} L"
    if a >= 1e3:
        return f"{v / 1e3:.1f}K"
    return f"{v:,.0f}" if float(v).is_integer() else f"{v:,.2f}"
