"""Tests for the LLM helper logic (no network calls)."""

import pytest

from src import llm


def test_rank_flash_models_prefers_newest_stable() -> None:
    names = [
        "models/gemini-2.5-flash",
        "models/gemini-3.5-flash-preview",
        "models/gemini-3-flash",
        "models/gemini-3-flash-lite",
        "models/gemini-3-flash-image",
        "models/gemini-3-pro",
    ]
    assert llm.rank_flash_models(names) == [
        "gemini-3-flash",
        "gemini-2.5-flash",
        "gemini-3.5-flash-preview",
    ]


def test_with_backoff_retries_on_429(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm.time, "sleep", lambda _: None)
    calls: list[int] = []

    def flaky() -> str:
        calls.append(1)
        if len(calls) < 3:
            raise RuntimeError("429 RESOURCE_EXHAUSTED")
        return "ok"

    assert llm.with_backoff(flaky) == "ok"
    assert len(calls) == 3


def test_with_backoff_does_not_retry_other_errors() -> None:
    def broken() -> None:
        raise ValueError("bad request")

    with pytest.raises(ValueError):
        llm.with_backoff(broken)


def test_empty_gemini_model_falls_back_to_best_flash(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_MODEL", "")
    monkeypatch.setattr(llm, "list_flash_models", lambda: ["gemini-9-flash", "gemini-8-flash"])
    llm.default_flash_model.cache_clear()
    assert llm.get_model_name() == "gemini-9-flash"
    llm.default_flash_model.cache_clear()


def test_generate_switches_model_when_overloaded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_MODEL", "busy-flash")
    monkeypatch.setattr(llm, "_working_model", None)
    monkeypatch.setattr(llm, "list_fallback_models", lambda: ["busy-flash", "free-flash"])
    monkeypatch.setattr(llm.time, "sleep", lambda _: None)
    used: list[str] = []

    class Chat:
        def __init__(self, name: str) -> None:
            self.name = name

        def invoke(self, _: object) -> object:
            used.append(self.name)
            if self.name == "busy-flash":
                raise RuntimeError("503 UNAVAILABLE")
            return type("Reply", (), {"text": "hello"})()

    monkeypatch.setattr(llm, "get_chat_model", lambda name=None: Chat(name))
    assert llm.generate("hi", retries=1) == "hello"
    assert used == ["busy-flash", "busy-flash", "free-flash"]
    used.clear()
    assert llm.generate("again") == "hello"
    assert used == ["free-flash"]  # remembers the model that worked

