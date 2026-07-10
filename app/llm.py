"""LLM client with retry + graceful offline fallback.

Design goal: the agent must ALWAYS produce a document. If Groq is unavailable
(no key, rate limit, network error), we degrade to a deterministic local
generator instead of crashing. This keeps the demo resilient and is a concrete
example of retry & fallback logic.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Optional

from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger("autoscribe.llm")

_GROQ_KEY = os.getenv("GROQ_API_KEY", "").strip()
_GROQ_MODEL = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile").strip()
_GROQ_TIMEOUT = float(os.getenv("GROQ_TIMEOUT", "45"))  # seconds per LLM call

# Lazily import so the app runs even if `groq` isn't installed.
try:
    from groq import Groq  # type: ignore

    _client: Optional["Groq"] = Groq(api_key=_GROQ_KEY) if _GROQ_KEY else None
except Exception:  # pragma: no cover - defensive
    _client = None


class LLMResult:
    """Wraps a completion so callers know whether a real LLM was used."""

    def __init__(self, text: str, used_llm: bool):
        self.text = text
        self.used_llm = used_llm


def llm_available() -> bool:
    return _client is not None


def complete(
    prompt: str,
    *,
    system: str = "",
    max_retries: int = 2,
    temperature: float = 0.4,
    max_tokens: int = 1024,
) -> LLMResult:
    """Call the LLM with bounded retries; never raise to the caller.

    Returns LLMResult(text, used_llm). On total failure, used_llm is False and
    text is empty so the caller can fall back to local generation.
    """
    if _client is None:
        return LLMResult("", used_llm=False)

    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    last_err = None
    for attempt in range(max_retries + 1):
        try:
            resp = _client.chat.completions.create(
                model=_GROQ_MODEL,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
                timeout=_GROQ_TIMEOUT,
            )
            return LLMResult(resp.choices[0].message.content or "", used_llm=True)
        except Exception as err:  # rate limit, network, timeout, etc.
            last_err = err
            if attempt < max_retries:
                time.sleep(1.5 * (attempt + 1))  # simple backoff
            continue

    # All retries exhausted -> signal fallback.
    logger.warning("all retries failed, falling back to local generation: %s", last_err)
    return LLMResult("", used_llm=False)


def extract_json(text: str) -> Optional[dict]:
    """Best-effort JSON extraction from an LLM response.

    LLMs often wrap JSON in ```json fences or add prose. We strip that and
    parse the first balanced object. Returns None if nothing parses.
    """
    if not text:
        return None

    # Strip code fences.
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    candidate = fenced.group(1) if fenced else text

    # Grab the outermost {...}.
    start = candidate.find("{")
    end = candidate.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        return json.loads(candidate[start : end + 1])
    except json.JSONDecodeError:
        return None
