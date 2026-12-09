"""Colours and the single plotly template used by every chart (notebook and dashboard)."""

import plotly.graph_objects as go
import plotly.io as pio

BG = "#0B0F19"
CARD = "#131A2A"
BORDER = "#222C42"
TEXT = "#E6EAF2"
MUTED = "#8A94A8"
ACCENT = "#7C5CFF"  # the one accent colour
POSITIVE = "#34D399"
NEGATIVE = "#F87171"
NEUTRAL = "#64748B"
COLORWAY = [ACCENT, "#22D3EE", "#F59E0B", "#34D399", "#F472B6", "#94A3B8"]
FONT = "Inter, Segoe UI, system-ui, sans-serif"
TEMPLATE_NAME = "shopmind"


def register_template() -> str:
    """Register the 'shopmind' plotly template and make it the default. Returns its name."""
    axis = dict(gridcolor=BORDER, zerolinecolor=BORDER, linecolor=BORDER, tickfont=dict(color=MUTED), title_font=dict(color=MUTED))
    layout = go.Layout(
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family=FONT, color=TEXT, size=13),
        colorway=COLORWAY,
        margin=dict(l=40, r=20, t=50, b=40),
        title=dict(font=dict(size=16, color=TEXT), x=0.0, xanchor="left"),
        xaxis=axis,
        yaxis=axis,
        legend=dict(bgcolor="rgba(0,0,0,0)", font=dict(color=MUTED)),
        hoverlabel=dict(bgcolor=CARD, bordercolor=BORDER, font=dict(family=FONT, color=TEXT)),
        colorscale=dict(sequential=[[0, CARD], [1, ACCENT]]),
    )
    pio.templates[TEMPLATE_NAME] = go.layout.Template(layout=layout)
    pio.templates.default = TEMPLATE_NAME
    return TEMPLATE_NAME
