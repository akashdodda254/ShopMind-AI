"""Sentiment Insights: model vs stars, most loved / criticised products, aspect breakdown."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import streamlit as st  # noqa: E402

from app.components import cards, charts, data, ui  # noqa: E402
from src import config  # noqa: E402

ui.setup("Sentiment Insights", "💬")
ui.require_data()
cards.page_head("Sentiment insights", "A small transformer (DistilBERT) reads review text; we compare it with star ratings.")

if not config.SENTIMENT_SCORES_PQ.exists():
    st.warning("Sentiment has not been scored yet. Run `python -m src.sentiment` (about 10-20 minutes on CPU), then refresh.")
    st.stop()

t = data.sentiment_tables()
cards.kpi_row([
    ("Reviews scored", f"{t['n']:,}", ""),
    ("Agreement with stars", f"{t['agreement']:.1f}%", '<span class="delta flat">4-5★ positive, 1-2★ negative</span>'),
])

c1, c2 = st.columns(2, gap="large")
with c1:
    ui.plot(charts.heatmap(t["confusion"], "Star rating vs model label (% of each star level)"), key="cm")
with c2:
    ui.plot(charts.bar_v(t["by_star"], "rating", "avg_sentiment", "Average sentiment score by star rating"), key="bystar")

cards.section("Most loved products", "highest share of positive reviews, with enough evidence")
cards.render_grid(data.sentiment_extremes("loved"))
cards.section("Most criticised products", "lowest sentiment among well-reviewed products")
cards.render_grid(data.sentiment_extremes("criticized"))

cards.section("What reviewers talk about", "average sentiment of reviews that mention each aspect")
f = data.facets()
choice = st.selectbox("Category", ["All"] + f["categories"], format_func=lambda c: c.replace("_", " "))
asp = data.aspects(None if choice == "All" else choice)
asp["label"] = asp["aspect"].str.replace("_", " / ")
ui.plot(charts.bar_v(asp.dropna(), "label", "sentiment", "Aspect sentiment (−1 negative … +1 positive)"), key="aspects")
st.caption("Aspects are matched by keywords (e.g. 'size', 'fit' for fit/size) in the scored sample, not by the LLM.")
