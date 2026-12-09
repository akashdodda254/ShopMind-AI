"""Overview: hero, KPI tiles, review volume, category split, top-rated products."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import streamlit as st  # noqa: E402

from app.components import cards, charts, data, ui  # noqa: E402

ui.setup("Overview", "🛍️")
ui.require_data()

cards.hero(
    "E-commerce intelligence platform",
    "ShopMind AI",
    "Explore Amazon Beauty and Fashion products, forecast demand, understand what customers really say, "
    "and ask questions in plain English.",
)

k = data.kpis()
cards.kpi_row(
    [
        ("Products", f"{int(k['products']):,}", cards.delta_chip(k["prod_cur"], k["prod_prev"], suffix="active vs prior 12 mo")),
        ("Reviews", f"{int(k['reviews']):,}", cards.delta_chip(k["rev_cur"], k["rev_prev"])),
        ("Average rating", f"{k['avg_rating']:.2f} ★", cards.delta_chip(k["rat_cur"], k["rat_prev"], pct=False, suffix="vs prior 12 mo")),
        ("Positive reviews", f"{k['pos']:.0f}%", cards.delta_chip(k["pos_cur"], k["pos_prev"], pct=False, suffix=f"· {k['pos_source']}")),
    ]
)

left, right = st.columns([2, 1])
with left:
    vol = data.monthly_volume().assign(category=lambda d: d["category"].str.replace("_", " "))
    ui.plot(charts.volume_line(vol, "month", "reviews", "Review volume per month", color="category"), key="home_volume")
with right:
    split = data.category_split()
    ui.plot(charts.donut(split["category"].str.replace("_", " ").tolist(), split["reviews"].tolist(), "Reviews by category"), key="home_split")

cards.section("Top-rated products", "among products with plenty of reviews")
cards.render_grid(data.top_rated(6))
