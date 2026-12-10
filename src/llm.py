"""The only module that talks to an LLM provider (Gemini or Claude)."""

import json
import os
import random
import re
import time
from collections.abc import Callable
from functools import lru_cache
from typing import Any, TypeVar

from src import config  # noqa: F401  (loads .env)

T = TypeVar("T")

# Stable ("gemini-3-flash") or preview ("gemini-3-flash-preview") general Flash models only.
# This leaves out lite, image, tts, live and audio variants.
_FLASH = re.compile(r"^gemini-(\d+(?:\.\d+)?)-flash(-preview(?:-[\d-]+)?)?$")
_RETRYABLE = ("429", "RESOURCE_EXHAUSTED", "503", "UNAVAILABLE", "rate_limit", "overloaded")


def get_provider() -> str:
    """Return the configured provider: 'gemini' or 'anthropic'."""
    provider = os.getenv("LLM_PROVIDER", "gemini").strip().lower()
    if provider not in ("gemini", "anthropic"):
        raise ValueError(f"LLM_PROVIDER must be 'gemini' or 'anthropic', got {provider!r}")
    return provider


def _require(name: str) -> str:
    """Read a required setting from the environment."""
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"{name} is not set. Add it to your .env file.")
    return value


def get_model_name() -> str:
    """Return the model id for the configured provider."""
    if get_provider() == "anthropic":
        return os.getenv("ANTHROPIC_MODEL", "").strip() or "claude-sonnet-5-5"
    return os.getenv("GEMINI_MODEL", "").strip() or default_flash_model()


@lru_cache(maxsize=1)
def default_flash_model() -> str:
    """Used when GEMINI_MODEL is empty: the best Flash model this key can see (looked up once)."""
    models = list_flash_models()
    if not models:
        raise RuntimeError("No Flash model is visible to this key. Set GEMINI_MODEL in .env.")
    return models[0]


def rank_flash_models(names: list[str]) -> list[str]:
    """Order Flash models: stable before preview, then newest version first."""
    ranked: list[tuple[bool, float, str]] = []
    for full_name in names:
        name = full_name.removeprefix("models/")
        match = _FLASH.match(name)
        if match:
            ranked.append((match.group(2) is None, float(match.group(1)), name))
    return [name for _, _, name in sorted(ranked, reverse=True)]


def list_flash_models() -> list[str]:
    """Ask the Gemini API which Flash models this key can see, best first."""
    from google import genai

    client = genai.Client(api_key=_require("GEMINI_API_KEY"))
    names = [
        model.name
        for model in client.models.list()
        if model.name and "generateContent" in (model.supported_actions or [])
    ]
    return rank_flash_models(names)


def is_retryable(error: Exception) -> bool:
    """True for rate-limit and temporary overload errors."""
    text = f"{type(error).__name__} {error}"
    return any(marker in text for marker in _RETRYABLE)


def with_backoff(call: Callable[[], T], retries: int = 5, base_delay: float = 2.0) -> T:
    """Run `call`, waiting 2s, 4s, 8s... (plus jitter) between retryable failures."""
    for attempt in range(retries):
        try:
            return call()
        except Exception as error:
            if not is_retryable(error):
                raise
            delay = base_delay * 2**attempt + random.random()
            print(f"LLM busy or rate limited, retrying in {delay:.0f}s...")
            time.sleep(delay)
    return call()


def extract_json(text: str) -> Any:
    """Parse a JSON object or array out of an LLM reply (handles ``` fences and extra prose)."""
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.IGNORECASE)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"[\[{].*[\]}]", cleaned, flags=re.DOTALL)
        if not match:
            raise ValueError(f"No JSON found in LLM reply: {text[:200]!r}")
        return json.loads(match.group(0))


def get_chat_model(model: str | None = None) -> Any:
    """Return a LangChain chat model. SDK retries are off; use `with_backoff`."""
    if get_provider() == "anthropic":
        from langchain_anthropic import ChatAnthropic

        return ChatAnthropic(
            model=model or get_model_name(),
            api_key=_require("ANTHROPIC_API_KEY"),
            max_tokens=4096,
            max_retries=0,
        )
    from langchain_google_genai import ChatGoogleGenerativeAI

    return ChatGoogleGenerativeAI(
        model=model or get_model_name(),
        api_key=_require("GEMINI_API_KEY"),
        max_retries=1,  # one attempt in total
    )


def generate(prompt: str, system: str | None = None, model: str | None = None, retries: int = 5) -> str:
    """Send one prompt and return the reply as plain text."""
    chat = get_chat_model(model)
    messages = [("system", system)] if system else []
    messages.append(("human", prompt))
    response = with_backoff(lambda: chat.invoke(messages), retries=retries)
    return str(response.text)
