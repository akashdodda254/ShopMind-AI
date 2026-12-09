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
