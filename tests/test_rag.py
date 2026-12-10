import pandas as pd

from src import rag


def _hits(ratings: list[int], score: float) -> pd.DataFrame:
    n = len(ratings)
    return pd.DataFrame(
        {
            "review_id": range(n),
            "parent_asin": ["A"] * n,
            "rating": ratings,
            "text": [f"review {i}" for i in range(n)],
            "score": [score] * n,
        }
    )


def test_complaint_questions_use_low_rated_reviews(monkeypatch):
    monkeypatch.setattr(rag, "retrieve", lambda q, asin=None, k=8: _hits([5, 1, 5, 2, 3], 0.1))
    monkeypatch.setattr(rag.llm, "generate", lambda *a, **kw: "Strap breaks [1].")
    result = rag.ask_reviews("What do people complain about?", "A")
    assert [s["rating"] for s in result["sources"]] == [1, 2, 3]
    assert result["strength"] == "good"


def test_unrelated_question_does_not_call_llm(monkeypatch):
    monkeypatch.setattr(rag, "retrieve", lambda q, asin=None, k=8: _hits([5, 1], 0.1))
    monkeypatch.setattr(rag.llm, "generate", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("called")))
    assert rag.ask_reviews("Does it make coffee?", "A")["strength"] == "none"
