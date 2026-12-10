"""Plotly figure builders. Every figure uses the one 'shopmind' template from theme.py."""

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go

from . import theme

theme.register_template()


def _finish(fig: go.Figure, title: str | None = None, height: int = 340) -> go.Figure:
    """Apply the shared template, title and height."""
    fig.update_layout(template=theme.TEMPLATE_NAME, height=height, title=title or None)
    return fig


def volume_line(df: pd.DataFrame, x: str, y: str, title: str, color: str | None = None, height: int = 340) -> go.Figure:
    """Line chart of a metric over time, optionally one line per `color` group."""
    fig = px.line(df, x=x, y=y, color=color)
    fig.update_traces(line=dict(width=2.2))
    if color is None:
        fig.update_traces(line_color=theme.ACCENT, fill="tozeroy", fillcolor="rgba(124,92,255,0.12)")
    else:  # legend on top, no redundant title
        fig.update_layout(legend=dict(orientation="h", y=1.14, x=1, xanchor="right", title=None))
    fig.update_xaxes(title=None)
    return _finish(fig, title, height)


def bar_h(df: pd.DataFrame, x: str, y: str, title: str, height: int = 340) -> go.Figure:
    """Horizontal bar chart, largest at the top."""
    fig = px.bar(df.sort_values(x), x=x, y=y, orientation="h")
    fig.update_traces(marker_color=theme.ACCENT, marker_cornerradius=4)
    return _finish(fig, title, height)


def bar_v(df: pd.DataFrame, x: str, y: str, title: str, height: int = 340) -> go.Figure:
    """Vertical bar chart in the accent colour."""
    fig = px.bar(df, x=x, y=y)
    fig.update_traces(marker_color=theme.ACCENT, marker_cornerradius=4)
    return _finish(fig, title, height)


def rating_bar(counts: dict[int, int], title: str = "Rating breakdown") -> go.Figure:
    """Review count per star rating (5 at the top)."""
    stars = [5, 4, 3, 2, 1]
    fig = go.Figure(
        go.Bar(
            x=[counts.get(s, 0) for s in stars],
            y=[f"{s} ★" for s in stars],
            orientation="h",
            marker=dict(color=theme.ACCENT, cornerradius=4),
        )
    )
    fig.update_yaxes(autorange="reversed")
    return _finish(fig, title, 260)


def sentiment_donut(pos: float, neg: float, title: str = "Sentiment") -> go.Figure:
    """Donut of positive / neutral / negative shares (percentages)."""
    neu = max(100 - pos - neg, 0)
    fig = go.Figure(
        go.Pie(
            labels=["Positive", "Neutral", "Negative"],
            values=[pos, neu, neg],
            hole=0.68,
            sort=False,
            marker=dict(colors=[theme.POSITIVE, theme.NEUTRAL, theme.NEGATIVE], line=dict(color=theme.CARD, width=2)),
            textinfo="none",
        )
    )
    fig.add_annotation(text=f"<b>{pos:.0f}%</b><br><span style='font-size:11px'>positive</span>", showarrow=False, font=dict(size=22))
    return _finish(fig, title, 260)


def donut(labels: list[str], values: list[float], title: str, height: int = 300) -> go.Figure:
    """Donut chart using the template colourway."""
    fig = go.Figure(
        go.Pie(labels=labels, values=values, hole=0.62, sort=False, textinfo="percent", textposition="inside",
               insidetextorientation="horizontal", marker=dict(colors=theme.COLORWAY, line=dict(color=theme.CARD, width=2)))
    )
    return _finish(fig, title, height)


def heatmap(df: pd.DataFrame, title: str, fmt: str = ".0f") -> go.Figure:
    """Annotated heatmap of a small matrix (e.g. star rating vs model label)."""
    fig = px.imshow(df, text_auto=fmt, aspect="auto", color_continuous_scale=[[0, theme.CARD], [1, theme.ACCENT]])
    fig.update_layout(coloraxis_showscale=False)
    return _finish(fig, title, 340)


def forecast_figure(hist: pd.DataFrame, fc: pd.DataFrame, title: str, history_weeks: int = 52) -> go.Figure:
    """Recent weekly history plus forecast line and its prediction interval."""
    h = hist.tail(history_weeks)
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=h["week"], y=h["y"], mode="lines", name="History", line=dict(color=theme.MUTED, width=2)))
    fig.add_trace(go.Scatter(x=fc["week"], y=fc["upper"], mode="lines", line=dict(width=0), showlegend=False, hoverinfo="skip"))
    fig.add_trace(
        go.Scatter(
            x=fc["week"], y=fc["lower"], mode="lines", line=dict(width=0), fill="tonexty",
            fillcolor="rgba(124,92,255,0.22)", name="80% interval", hoverinfo="skip",
        )
    )
    fig.add_trace(go.Scatter(x=fc["week"], y=fc["yhat"], mode="lines", name="Forecast", line=dict(color=theme.ACCENT, width=2.6, dash="dot")))
    fig.update_yaxes(title="Reviews / week (demand proxy)", rangemode="tozero")
    return _finish(fig, title, 360)


def auto_chart(df: pd.DataFrame) -> go.Figure | None:
    """Pick a sensible chart for a small query result, or None if nothing fits."""
    if df is None or df.empty or len(df.columns) < 2 or len(df) < 2:
        return None
    cols = list(df.columns)
    num = [c for c in cols if pd.api.types.is_numeric_dtype(df[c]) and not c.lower().endswith("asin")]
    non_num = [c for c in cols if c not in num]
    if not num or not non_num:
        return None
    x, y = non_num[0], num[0]
    timey = pd.api.types.is_datetime64_any_dtype(df[x]) or any(k in x.lower() for k in ("week", "date", "month", "year"))
    if timey:
        return volume_line(df.sort_values(x), x, y, f"{y} by {x}")
    top = df.head(20)
    return bar_h(top.assign(**{x: top[x].astype(str).str.slice(0, 40)}), y, x, f"{y} by {x}", height=max(300, 28 * len(top) + 100))
