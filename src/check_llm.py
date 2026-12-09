"""Test the LLM key and choose the default model.

Usage:
    python -m src.check_llm            # test; pick a Gemini model if none is set
    python -m src.check_llm --repick   # choose the Gemini model again
"""

import os
import sys

from dotenv import set_key

from src import config, llm

PROMPT = "Reply with the single word: OK"


def pick_gemini_model() -> str:
    """Try Flash models best-first and return the first one that answers on this key."""
    candidates = llm.list_flash_models()
    if not candidates:
        raise RuntimeError("No Flash models are visible to this API key.")
    print(f"Flash models found: {', '.join(candidates)}")
    for name in candidates:
        try:
            llm.generate(PROMPT, model=name, retries=1)
            return name
        except Exception as error:
            print(f"  {name}: not usable ({str(error)[:120]})")
    raise RuntimeError("No Flash model answered. Check your key and quota in Google AI Studio.")


def main() -> None:
    """Check the key, save the chosen model to .env and print it."""
    if not config.ENV_FILE.exists():
        sys.exit("No .env file. Run: Copy-Item .env.example .env  then add your key.")
    try:
        provider = llm.get_provider()
        model = os.getenv("GEMINI_MODEL", "").strip()
        if provider == "gemini" and (not model or "--repick" in sys.argv):
            model = pick_gemini_model()
            set_key(config.ENV_FILE, "GEMINI_MODEL", model, quote_mode="never")
            os.environ["GEMINI_MODEL"] = model
            print("Saved GEMINI_MODEL to .env")
        reply = llm.generate(PROMPT)
        config.ensure_dirs()
        print(f"\nProvider : {provider}")
        print(f"Model    : {llm.get_model_name()}")
        print(f"Reply    : {reply.strip()}")
        print("LLM check passed.")
    except Exception as error:
        sys.exit(f"LLM check failed: {error}")


if __name__ == "__main__":
    main()
