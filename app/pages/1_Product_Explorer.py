"""Product Explorer: search, filters, paginated card grid."""

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import streamlit as st  # noqa: E402

from app.components import cards, data, ui  # noqa: E402

ui.setup("Product Explorer", "🔎")
ui.require_data()
cards.page_head("Product Explorer", "Search the catalog, filter, and open any product for the full picture.")

f = data.facets()
has_sent = data.has_sentiment()

with st.sidebar:
    st.markdown("#### Filters")
    cats = st.multiselect("Category", f["categories"], format_func=lambda c: c.replace("_", " "))
    brands = st.multiselect("Brand", f["brands"])
    price = st.slider("Price range ($)", f["price_lo"], f["price_hi"], (f["price_lo"], f["price_hi"]))
    include_no_price = st.checkbox("Include products without a price", value=True)
    min_rating = st.slider("Minimum rating", 0.0, 5.0, 0.0, 0.5)
    sentiment = st.selectbox("Sentiment", list(data.SENTIMENTS), disabled=not has_sent,
                             help=None if has_sent else "Run the sentiment step to enable this filter.")
    sort = st.selectbox("Sort by", list(data.SORTS))

search = st.text_input("Search", value=st.query_params.get("q", ""), placeholder="Search by product name or brand…",
                       label_visibility="collapsed")

signature = (search, tuple(cats), tuple(brands), price, include_no_price, min_rating, sentiment, sort)
if st.session_state.get("_sig") != signature:  # any filter change goes back to page 1
    st.session_state["_sig"], st.session_state["page"] = signature, 1

page = st.session_state.get("page", 1)
df, total = data.search_products(search, tuple(cats), tuple(brands), tuple(price), (f["price_lo"], f["price_hi"]),
                                 include_no_price, min_rating, sentiment, sort, page)
pages = max(1, math.ceil(total / data.PAGE_SIZE))
if page > pages:
    st.session_state["page"] = page = pages

st.caption(f"{total:,} products" + (f" · page {page} of {pages}" if total else ""))
cards.render_grid(df)

if pages > 1:
    prev_col, mid_col, next_col = st.columns([1, 2, 1])
    if prev_col.button("← Previous", disabled=page <= 1, width="stretch"):
        st.session_state["page"] = page - 1
        st.rerun()
    mid_col.markdown(f"<div style='text-align:center;color:#8A94A8;padding-top:.5rem'>Page {page} of {pages}</div>", unsafe_allow_html=True)
    if next_col.button("Next →", disabled=page >= pages, width="stretch"):
        st.session_state["page"] = page + 1
        st.rerun()
