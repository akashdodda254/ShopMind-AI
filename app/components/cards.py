"""HTML building blocks: product cards, KPI tiles, chips, reviews. Output is single-line HTML (safe for st.markdown)."""

import html
import re
import re
from datetime import datetime

import pandas as pd
import streamlit as st

from pathlib import Path

ASSETS = Path(__file__).resolve().parents[1] / "assets"


def esc(value: object) -> str:
    """HTML-escape, and neutralise `$` so Streamlit does not treat it as LaTeX."""
    return html.escape(str(value), quote=True).replace("$", "&#36;")


def as_list(value: object) -> list:
    """DuckDB list columns arrive as numpy arrays (or None): always return a plain list."""
    return [] if value is None or (isinstance(value, float) and pd.isna(value)) else list(value)


def fmt_price(price: object) -> str:
    """'$12.99' or an em dash when the price is missing."""
    return "—" if price is None or pd.isna(price) else esc(f"${float(price):,.2f}")


def sentiment_label(pct_positive: object) -> tuple[str, str]:
    """(css class, text) for the sentiment badge."""
    if pct_positive is None or pd.isna(pct_positive):
        return "na", "No sentiment"
    p = float(pct_positive)
    if p >= 80:
        return "pos", f"Positive · {p:.0f}%"
    if p >= 60:
        return "mix", f"Mixed · {p:.0f}%"
    return "neg", f"Critical · {p:.0f}%"


def img_tag(url: object, css: str = "") -> str:
    """Lazy-loaded image; a failed load is swapped for a placeholder by the script in ui.py."""
    src = esc(url) if url and not (isinstance(url, float) and pd.isna(url)) else ""
    return f'<img class="{css}" loading="lazy" decoding="async" referrerpolicy="no-referrer" alt="" src="{src}">'


def product_card(row: pd.Series) -> str:
    """One clickable product card (links to the detail page)."""
    cls, label = sentiment_label(row.get("pct_positive"))
    rating = row.get("average_rating")
    stars = f"★ {float(rating):.1f}" if rating is not None and not pd.isna(rating) else "★ —"
    brand = esc(row.get("brand") or "Unknown brand")
    return (
        f'<a class="pcard" href="/Product_Detail?asin={esc(row["parent_asin"])}" target="_self">'
        f'<div class="pimg">{img_tag(row.get("main_image_url"))}</div>'
        f'<div class="pbody"><div class="pbrand">{brand}</div>'
        f'<div class="ptitle">{esc(row["title"])}</div>'
        f'<div class="pmeta"><span class="stars">{stars}</span><span>({int(row["review_count"]):,})</span>'
        f'<span class="price">{fmt_price(row.get("price"))}</span></div>'
        f'<span class="badge {cls}">{label}</span></div></a>'
    )


def product_grid(df: pd.DataFrame) -> str:
    """HTML for a responsive grid of product cards."""
    return '<div class="pgrid">' + "".join(product_card(r) for _, r in df.iterrows()) + "</div>"


def render_grid(df: pd.DataFrame) -> None:
    """Render a product grid, or a friendly empty state."""
    if df is None or df.empty:
        st.info("No products to show.")
        return
    st.markdown(product_grid(df), unsafe_allow_html=True)


def delta_chip(cur: float | None, prev: float | None, pct: bool = True, suffix: str = " vs prior 12 mo") -> str:
    """Coloured trend chip comparing two values."""
    if cur is None or prev is None or pd.isna(cur) or pd.isna(prev) or prev == 0:
        return '<span class="delta flat">—</span>'
    change = (cur / prev - 1) * 100 if pct else cur - prev
    css = "up" if change > 0.05 else "down" if change < -0.05 else "flat"
    arrow = "▲" if css == "up" else "▼" if css == "down" else "•"
    unit = "%" if pct else (" pp" if pct is False else "")
    return f'<span class="delta {css}">{arrow} {abs(change):.1f}{unit}</span><span class="sub">{suffix.strip()}</span>'


def kpi_row(tiles: list[tuple[str, str, str]]) -> None:
    """Render KPI tiles: (label, value, delta_html)."""
    inner = "".join(
        f'<div class="kpi"><div class="label">{esc(label)}</div><div class="value">{esc(value)}</div><div>{delta}</div></div>'
        for label, value, delta in tiles
    )
    st.markdown(f'<div class="kpi-row">{inner}</div>', unsafe_allow_html=True)


def hero(eyebrow: str, title: str, text: str) -> None:
    """Large header banner with the logo on the left."""
    logo = (ASSETS / "logo.svg").read_text(encoding="utf-8").replace("\n", "")
    logo = logo.replace('width="128" height="128"', 'width="88" height="88"', 1).replace('id="g"', 'id="g-hero"').replace("url(#g)", "url(#g-hero)")
    st.markdown(
        f'<div class="hero"><div class="hero-logo">{logo}</div><div class="hero-text">'
        f'<div class="eyebrow">{esc(eyebrow)}</div><h1>{esc(title)}</h1><p>{esc(text)}</p></div></div>',
        unsafe_allow_html=True,
    )


def page_head(title: str, text: str = "") -> None:
    """Compact page title."""
    st.markdown(f'<div class="page-head"><h1>{esc(title)}</h1><p>{esc(text)}</p></div>', unsafe_allow_html=True)


def section(title: str, sub: str = "") -> None:
    """Section heading with optional muted sub-text."""
    st.markdown(f'<div class="section-title">{esc(title)}<small>{esc(sub)}</small></div>', unsafe_allow_html=True)


def chips(items: list[str], kind: str = "") -> str:
    """HTML for a row of chips (kind: '', 'pro' or 'con')."""
    return '<div class="chips">' + "".join(f'<span class="chip {kind}">{esc(i)}</span>' for i in items) + "</div>"


def review_card(row: pd.Series) -> str:
    """One review."""
    stars = "★" * int(round(row["rating"])) + "☆" * (5 - int(round(row["rating"])))
    text = re.sub(r"<br\s*/?>", " ", str(row["text"]).replace("\n", " "))
    text = text[:420] + "…" if len(text) > 420 else text
    when = row["timestamp"].strftime("%b %Y") if isinstance(row["timestamp"], (pd.Timestamp, datetime)) else ""
    verified = " · ✓ Verified purchase" if row.get("verified_purchase") else ""
    return (
        f'<div class="review"><div class="stars">{stars}</div>'
        f'<div class="rtitle">{esc(row.get("title") or "")}</div><div class="rbody">{esc(text)}</div>'
        f'<div class="rmeta">{int(row["helpful_vote"])} found helpful · {when}{verified}</div></div>'
    )
