"""AI Assistant: chat with the LangGraph agent (SQL, forecasts, review Q&A)."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import plotly.graph_objects as go  # noqa: E402
import streamlit as st  # noqa: E402

from app.components import cards, data, ui  # noqa: E402

ui.setup("AI Assistant", "🤖")
ui.require_data()
cards.page_head("AI assistant", "Ask about the data in plain English. It writes SQL, runs forecasts and reads reviews for you.")

SUGGESTIONS = [
    "Top 5 beauty brands by average rating with over 500 reviews",
    "Forecast demand for Amazon Fashion for the next 8 weeks",
    "How did monthly review volume change in the last 3 years?",
    "Which products have the most reviews but a rating below 4?",
]

if "chat" not in st.session_state:
    from src import agent

    st.session_state.chat, st.session_state.thread = [], agent.new_thread_id()


def render(msg: dict) -> None:
    """Draw one assistant message: markdown, chart, product cards, SQL/sources panel."""
    st.markdown(msg["markdown"])
    if msg.get("chart"):
        ui.plot(go.Figure(json.loads(msg["chart"])), key=f"chart_{id(msg)}")
    if msg.get("asins"):
        cards.render_grid(data.products_by_asin(tuple(msg["asins"])))
    if msg.get("sql") or msg.get("sources"):
        with st.expander("Show SQL / sources"):
            for s in msg.get("sql", []):
                st.code(s, language="sql")
            for s in msg.get("sources", []):
                st.markdown(f'<div class="source">[{s["ref"]}] {s["rating"]:.0f}★ — {cards.esc(s["snippet"])}</div>', unsafe_allow_html=True)


for m in st.session_state.chat:
    with st.chat_message(m["role"], avatar="🧑" if m["role"] == "user" else "🤖"):
        st.markdown(m["markdown"]) if m["role"] == "user" else render(m)

picked = None
if not st.session_state.chat:
    st.markdown("<div style='color:#8A94A8;margin:.4rem 0'>Try one of these:</div>", unsafe_allow_html=True)
    cols = st.columns(2)
    for i, s in enumerate(SUGGESTIONS):
        if cols[i % 2].button(s, key=f"sug{i}", width="stretch"):
            picked = s

prompt = st.chat_input("Ask about products, trends, forecasts or reviews…") or picked
if prompt:
    st.session_state.chat.append({"role": "user", "markdown": prompt})
    with st.chat_message("user", avatar="🧑"):
        st.markdown(prompt)
    with st.chat_message("assistant", avatar="🤖"):
        with st.spinner("Thinking…"):
            try:
                from src import agent

                result = agent.ask(prompt, st.session_state.thread)
                msg = {"role": "assistant", **result}
            except Exception as e:  # missing key, quota, network…
                msg = {"role": "assistant", "markdown": f"Sorry, I could not answer that: `{e}`"}
        render(msg)
    st.session_state.chat.append(msg)

if st.session_state.chat and st.sidebar.button("New conversation"):
    del st.session_state["chat"]
    st.rerun()
