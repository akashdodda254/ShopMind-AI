"""The only module that talks to an LLM provider (Gemini or Claude)."""

import json
import os
import random
import re
import time
from collections.abc import Callable, Iterator
from functools import lru_cache
from itertools import zip_longest
from typing import Any, TypeVar

from src import config  # noqa: F401  (loads .env)

T = TypeVar("T")
REQUEST_TIMEOUT = 30  # seconds; without it an overloaded model can hang a page for minutes

# Stable ("gemini-3-flash") or preview ("gemini-3-flash-preview") general Flash models only.
# This leaves out lite, image, tts, live and audio variants.
_FLASH = re.compile(r"^gemini-(\d+(?:\.\d+)?)-flash(-preview(?:-[\d-]+)?)?$")
# Lighter models: used only as a fallback, they are often free when Flash is overloaded.
_LITE = re.compile(r"^gemini-(\d+(?:\.\d+)?)-flash-lite(-preview(?:-[\d-]+)?)?$")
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


def _list_text_models() -> list[str]:
    """Every model this key can see that generates text."""
    from google import genai

    client = genai.Client(api_key=_require("GEMINI_API_KEY"))
    return [
        model.name
        for model in client.models.list()
        if model.name and "generateContent" in (model.supported_actions or [])
    ]


def list_flash_models() -> list[str]:
    """Ask the Gemini API which Flash models this key can see, best first."""
    return rank_flash_models(_list_text_models())


def list_fallback_models() -> list[str]:
    """Backup models, alternating Flash and Flash-Lite so an overloaded tier is skipped quickly."""
    names = _list_text_models()
    flash = rank_flash_models(names)[:3]
    lite = sorted(
        (n.removeprefix("models/") for n in names if _LITE.match(n.removeprefix("models/"))), reverse=True
    )[:2]
    mixed = [m for pair in zip_longest(flash, lite) for m in pair if m]
    return mixed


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
            timeout=REQUEST_TIMEOUT,
        )
    from langchain_google_genai import ChatGoogleGenerativeAI

    return ChatGoogleGenerativeAI(
        model=model or get_model_name(),
        api_key=_require("GEMINI_API_KEY"),
        max_retries=1,  # one attempt in total
        timeout=REQUEST_TIMEOUT,
    )


# Errors where another Gemini model is likely to work: overloaded, out of quota, retired or too slow.
_SWITCH = ("404", "NOT_FOUND", "DEADLINE_EXCEEDED", "timed out", "Timeout")
_working_model: str | None = None  # last fallback that answered; tried first next time


def should_switch_model(error: Exception) -> bool:
    """True if a different model is worth trying after this error."""
    text = f"{type(error).__name__} {error}"
    return is_retryable(error) or any(marker in text for marker in _SWITCH)


def _candidates() -> Iterator[str]:
    """Models to try in order: last one that worked, the configured one, then the backups."""
    first = [m for m in (_working_model, get_model_name()) if m]
    yield from dict.fromkeys(first)
    try:
        others = [m for m in list_fallback_models() if m not in first]
    except Exception:  # listing failed too: nothing more to try
        return
    yield from others


def generate(prompt: str, system: str | None = None, model: str | None = None, retries: int = 1) -> str:
    """Send one prompt and return the reply as plain text.

    With no explicit `model`, Gemini calls fall back to other Flash models when one is overloaded.
    """
    global _working_model
    messages = [("system", system)] if system else []
    messages.append(("human", prompt))

    def ask(name: str | None, tries: int) -> str:
        chat = get_chat_model(name)
        return str(with_backoff(lambda: chat.invoke(messages), retries=tries).text)

    if model or get_provider() != "gemini":
        return ask(model, retries)
    last_error: Exception | None = None
    for name in _candidates():
        try:
            reply = ask(name, retries if last_error is None else 0)
            _working_model = name
            return reply
        except Exception as error:
            if not should_switch_model(error):
                raise
            print(f"{name} unavailable, trying another model...")
            last_error = error
    raise RuntimeError(f"All Gemini models are busy right now. Try again in a minute. ({str(last_error)[:150]})")
