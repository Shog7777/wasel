"""One OpenAI-compatible client for every agent (Groq, Gemini, Ollama, OpenAI...)."""
import logging
import time
from functools import lru_cache

from openai import OpenAI

from ..config import settings

log = logging.getLogger("uvicorn.error")


class LLMUnavailable(RuntimeError):
    pass


@lru_cache(maxsize=1)
def client() -> OpenAI:
    if not settings.llm_api_key:
        raise LLMUnavailable("LLM_API_KEY is empty")
    return OpenAI(base_url=settings.llm_base_url, api_key=settings.llm_api_key, timeout=40, max_retries=2)


def chat(messages, tools=None, temperature=0.2, json_mode=False, model=None):
    kwargs = dict(model=model or settings.llm_model, messages=messages, temperature=temperature)
    if tools:
        kwargs["tools"] = tools
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}
    for attempt in range(2):
        try:
            return client().chat.completions.create(**kwargs).choices[0].message
        except LLMUnavailable:
            raise
        except Exception as exc:
            busy = any(code in str(exc) for code in ("500", "502", "503", "504"))
            if busy and attempt == 0:  # the provider was busy for a moment: one more try
                time.sleep(2)
                continue
            log.warning("LLM call failed (%s): %s", kwargs["model"], str(exc)[:300])
            raise LLMUnavailable(str(exc)[:200]) from exc
