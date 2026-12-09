"""Ten assistant test questions.

Offline tests check the tool plumbing with a scripted fake LLM (no API calls).
The live test sends the questions to the real agent; it is skipped unless RUN_LIVE_LLM=1.
"""

import os

import pytest

# (question, tool the router is expected to choose first)
QUESTIONS = [
    ("Top 5 beauty brands by avg rating with >500 reviews", "sql"),
    ("Forecast demand for Amazon Fashion next 8 weeks", "forecast"),
    ("What do people complain about in the most reviewed shampoo?", "lookup"),  # lookup, then rag
    ("How many products and reviews are in each category?", "sql"),
    ("Which brand has the most reviews in Amazon Fashion?", "sql"),
    ("Show monthly review volume for All_Beauty", "sql"),
    ("Find products by Maybelline", "lookup"),
    ("What is the average price of products that have a price?", "sql"),
    ("Will beauty demand go up or down over the next 12 weeks?", "forecast"),
    ("Hi, what can you do?", None),
]


def test_there_are_ten_questions() -> None:
    assert len(QUESTIONS) == 10


def test_router_plan_runs_through_the_tools(tiny_env, monkeypatch: pytest.MonkeyPatch) -> None:
    """Fake LLM: router answers with a lookup step; the tools node must resolve '$lookup' for the next step."""
    from src import agent, rag

    llm_calls: list[str] = []

    def fake_generate(prompt: str, **_: object) -> str:
        llm_calls.append(prompt)
        if "Tools:" in prompt:  # the router prompt
            return '```json\n{"steps": [{"tool": "lookup", "args": {"query": "product p1"}}, {"tool": "rag", "args": {"question": "complaints?", "asin": "$lookup"}}]}\n```'
        return "ok"

    seen: dict = {}
    monkeypatch.setattr(agent.llm, "generate", fake_generate)
    monkeypatch.setattr(rag, "ask_reviews", lambda q, asin=None, k=8: seen.update(asin=asin) or
                        {"answer": "Customers mention packaging.", "strength": "good", "sources": []})
    out = agent.ask("What do people complain about in product p1?", thread_id="t1")
    assert seen["asin"] == "P1"
    assert "packaging" in out["markdown"]
    assert out["asins"] == ["P1"]


def test_conversation_memory_is_passed_to_the_router(tiny_env, monkeypatch: pytest.MonkeyPatch) -> None:
    from src import agent

    prompts: list[str] = []

    def fake_generate(prompt: str, **_: object) -> str:
        prompts.append(prompt)
        return '{"steps": []}' if "Tools:" in prompt else "Hello!"

    monkeypatch.setattr(agent.llm, "generate", fake_generate)
    agent.ask("Hi there", thread_id="mem")
    agent.ask("And now?", thread_id="mem")
    router_prompts = [p for p in prompts if "Tools:" in p]
    assert "Hi there" in router_prompts[1]


@pytest.mark.skipif(os.getenv("RUN_LIVE_LLM") != "1", reason="live LLM test; set RUN_LIVE_LLM=1 to run")
@pytest.mark.parametrize("question,expected", QUESTIONS)
def test_live_questions(question: str, expected: str | None) -> None:
    from src import agent

    out = agent.ask(question, thread_id=f"live-{hash(question)}")
    assert out["markdown"]
    if expected == "sql":
        assert out["sql"]
    if expected == "forecast":
        assert out["chart"]
