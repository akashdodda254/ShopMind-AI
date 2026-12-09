"""Product Detail: gallery, rating + sentiment, forecast, AI summary, reviews, review Q&A."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import streamlit as st  # noqa: E402

from app.components import cards, charts, data, ui  # noqa: E402

ui.setup("Product Detail", "📦")
ui.require_data()

asin = st.query_params.get("asin", "")
p = data.product(asin) if asin else None

if p is None:  # no product chosen: offer a picker
    cards.page_head("Product Detail", "Pick a product to see ratings, sentiment, a demand forecast and an AI summary.")
    text = st.text_input("Search products", placeholder="e.g. shampoo, Maybelline, leather wallet…")
    options = data.product_options(text) if text else data.top_rated(12)
    cards.render_grid(options)
    st.stop()

images = [u for u in cards.as_list(p.get("all_image_urls")) if u][:8] or [p.get("main_image_url")]
left, right = st.columns([5, 6], gap="large")

with left:
    idx_key = f"img_{asin}"
    idx = st.session_state.get(idx_key, 0)
    idx = idx if idx is not None and idx < len(images) else 0
    st.markdown(f'<div class="gallery-main">{cards.img_tag(images[idx])}</div>', unsafe_allow_html=True)
    if len(images) > 1:
        thumbs = "".join(f'<div class="thumb {"active" if i == idx else ""}">{cards.img_tag(u)}</div>' for i, u in enumerate(images))
        st.markdown(f'<div class="thumbs">{thumbs}</div>', unsafe_allow_html=True)
        st.pills("Image", list(range(len(images))), default=0, key=idx_key, format_func=lambda i: f"{i + 1}",
                 label_visibility="collapsed")

with right:
    cls, label = cards.sentiment_label(p.get("pct_pos"))
    rating = p.get("average_rating")
    st.markdown(
        f'<div class="pbrand">{cards.esc(p.get("brand") or "Unknown brand")} · {cards.esc(str(p["category"]).replace("_", " "))}</div>'
        f'<div class="detail-title">{cards.esc(p["title"])}</div>'
        f'<div class="pmeta"><span class="stars" style="font-size:1.1rem">★ {float(rating):.1f}</span>'
        f'<span>{int(p["review_count"]):,} reviews</span><span class="badge {cls}">{label}</span></div>'
        f'<div class="detail-price">{cards.fmt_price(p.get("price"))}</div>',
        unsafe_allow_html=True,
    )
    feats = [f for f in cards.as_list(p.get("features")) if f][:5]
    if feats:
        st.markdown("**Highlights**\n\n" + "\n".join(f"- {f[:140]}" for f in feats))
    elif p.get("description"):
        st.write(str(p["description"])[:400])

st.divider()
c1, c2 = st.columns(2, gap="large")
with c1:
    ui.plot(charts.rating_bar(data.rating_counts(asin)), key="rb")
with c2:
    pos, neg = p.get("pct_positive"), p.get("pct_negative")
    if pos is not None and neg is not None and pos == pos:
        ui.plot(charts.sentiment_donut(float(pos), float(neg)), key="sd")
        src = "transformer-scored reviews" if p.get("sent_source") == "model" else "star ratings (too few scored reviews)"
        st.caption(f"Based on {src}.")
    else:
        st.info("Sentiment not available yet. Run the pipeline's sentiment step.")

cards.section("Demand outlook", "weekly review count is used as a demand proxy")
try:
    with st.spinner("Forecasting…"):
        hist, fc = data.forecast_for(asin, 8)
    ui.plot(charts.forecast_figure(hist, fc, "Weekly reviews and 8-week forecast"), key="fc")
except Exception as e:  # missing model or no weekly data
    st.info(f"Forecast unavailable: {e}")

cards.section("AI review summary", "generated on demand with Gemini, then cached")
from src import sentiment  # noqa: E402

summary = None
if sentiment._summary_path(asin).exists():
    summary = sentiment.summarize_product_reviews(asin)  # cache hit, no API call
elif st.button("✨ Generate AI summary", type="primary"):
    with st.spinner("Reading the reviews…"):
        try:
            summary = sentiment.summarize_product_reviews(asin)
        except Exception as e:
            st.error(f"Could not generate the summary: {e}")
if summary:
    pc, cc = st.columns(2)
    pc.markdown("**What people like**" + cards.chips(summary["pros"], "pro"), unsafe_allow_html=True)
    cc.markdown("**What people dislike**" + cards.chips(summary["cons"], "con"), unsafe_allow_html=True)
    st.markdown(f'<div class="verdict"><b>Verdict.</b> {cards.esc(summary["verdict"])}</div>', unsafe_allow_html=True)
    tone = {"positive": "pro", "negative": "con"}
    st.markdown(
        '<div class="chips">' + "".join(
            f'<span class="chip aspect {tone.get(v["sentiment"], "")}"><b>{cards.esc(k.replace("_", " / "))}</b>{cards.esc(v["sentiment"].replace("_", " "))}</span>'
            for k, v in summary["aspects"].items()) + "</div>",
        unsafe_allow_html=True,
    )

cards.section("Most helpful reviews")
reviews = data.helpful_reviews(asin)
st.markdown("".join(cards.review_card(r) for _, r in reviews.iterrows()), unsafe_allow_html=True)

cards.section("Ask about this product", "answers come from this product's reviews")
with st.form(f"ask_{asin}", border=False):
    question = st.text_input("Your question", placeholder="Is it good for sensitive skin? Does the size run small?",
                             label_visibility="collapsed")
    asked = st.form_submit_button("Ask", type="primary")
if asked and question.strip():
    with st.spinner("Searching reviews and thinking…"):
        try:
            from src import rag

            st.session_state[f"qa_{asin}"] = rag.ask_reviews(question.strip(), asin)
        except Exception as e:
            st.error(f"Could not answer: {e}")
qa = st.session_state.get(f"qa_{asin}")
if qa:
    st.markdown(qa["answer"])
    with st.expander(f"Sources ({len(qa['sources'])}) · evidence: {qa['strength']}"):
        for s in qa["sources"]:
            st.markdown(f'<div class="source">[{s["ref"]}] {s["rating"]:.0f}★ — {cards.esc(s["snippet"])}</div>', unsafe_allow_html=True)
