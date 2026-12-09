"""Forecasting: category or product demand forecast with intervals, and the model comparison table."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import streamlit as st  # noqa: E402

from app.components import cards, charts, data, ui  # noqa: E402

ui.setup("Forecasting", "📈")
ui.require_data()
cards.page_head("Demand forecasting", "There are no sales numbers in this dataset, so weekly review count is the demand proxy.")

f = data.facets()
mode = st.radio("Forecast for", ["Category", "Product"], horizontal=True)
weeks = st.slider("Weeks ahead", 4, 26, 8)

target, name = None, ""
if mode == "Category":
    target = st.selectbox("Category", f["categories"], format_func=lambda c: c.replace("_", " "))
    name = str(target).replace("_", " ")
else:
    text = st.text_input("Find a product", placeholder="Type a name or brand, then pick a result")
    opts = data.product_options(text) if text else data.top_rated(15)
    if opts.empty:
        st.info("No matching products.")
    else:
        pick = st.selectbox("Product", opts["parent_asin"].tolist(),
                            format_func=lambda a: opts.set_index("parent_asin").loc[a, "title"][:90])
        target, name = pick, opts.set_index("parent_asin").loc[pick, "title"][:60]

if target:
    try:
        with st.spinner("Forecasting… (the first run trains the model, about a minute)"):
            hist, fc = data.forecast_for(target, weeks)
        ui.plot(charts.forecast_figure(hist, fc, f"{name}: {weeks}-week forecast"), key="fc_main")
        total, recent = fc["yhat"].sum(), hist["y"].tail(weeks).sum()
        cards.kpi_row([
            (f"Expected reviews, next {weeks} wk", f"{total:,.0f}", cards.delta_chip(total, recent, suffix=f"vs previous {weeks} wk")),
            ("Weekly range (80%)", f"{fc['lower'].mean():,.0f} – {fc['upper'].mean():,.0f}", ""),
        ])
        with st.expander("Forecast table"):
            st.dataframe(fc.assign(week=fc["week"].dt.date).round(1), hide_index=True, width="stretch")
    except Exception as e:
        st.error(f"Could not forecast: {e}")

cards.section("Model comparison", "one-step-ahead, last 26 weeks held out (time-based split)")
try:
    table, res = data.model_table()
    st.dataframe(table, hide_index=True, width="stretch")
    best, gain = res["best_model"], res["mae_improvement_vs_naive_%"]
    st.markdown(
        f"**Best models:** {best['category']} for categories, {best['products']} for products. "
        f"MAE vs the naive 'same as last week' baseline: category **{gain['category']:+.1f}%**, products **{gain['products']:+.1f}%** "
        "(positive = better). MAPE ignores weeks with zero reviews, so it is only meaningful for category series. "
        "Intervals are 80% bands from held-out residuals, widening with the horizon."
    )
except Exception as e:
    st.info(f"Model results not available yet: {e}")
