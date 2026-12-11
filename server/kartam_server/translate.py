"""Translate what the user selected (or the page) into the language they asked for.

`param-translate` on Mancha, measured 2026-12-10: 0.75-0.86 s, good Hindi, but only with an
explicit "Translate to Hindi:" prefix (without it, it mixes scripts), and its reply starts with
an empty <think> block to strip. The text models are the fallback.
"""

from __future__ import annotations

import re
from typing import Protocol

import httpx
import structlog

from .models import ModelChain, post_chat

log = structlog.get_logger()

# Enough for a selection or the start of a page; the answer is spoken, so it can't be long.
MAX_INPUT_CHARS = 2000

NAMES = {"hi": "Hindi", "en": "English", "ta": "Tamil", "te": "Telugu", "bn": "Bengali",
         "mr": "Marathi", "gu": "Gujarati", "kn": "Kannada", "ml": "Malayalam",
         "pa": "Punjabi", "or": "Odia", "ur": "Urdu"}
_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)


class Translator(Protocol):
    async def translate(self, text: str, to: str) -> str | None: ...


class NoTranslator:
    async def translate(self, text: str, to: str) -> str | None:
        return None


def clean(reply: str) -> str:
    """The translation alone: no <think> block, no echoed "Translate to Hindi:" prefix."""
    out = _THINK.sub("", reply or "")
    out = re.sub(r"^\s*(?:translation|translate to \w+)\s*:\s*", "", out, flags=re.IGNORECASE)
    return out.strip()


class ManchaTranslator:
    def __init__(self, base_url: str, api_key: str, chain: ModelChain, timeout: float = 15.0,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.chain = chain
        self.client = httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=timeout,
                                        headers={"Authorization": f"Bearer {api_key}"},
                                        transport=transport)

    async def translate(self, text: str, to: str) -> str | None:
        language = NAMES.get(to)
        text = " ".join(text.split())[:MAX_INPUT_CHARS]
        if not language or not text:
            return None
        body = {"temperature": 0, "max_tokens": 1200,
                "chat_template_kwargs": {"enable_thinking": False},
                "messages": [{"role": "user", "content": f"Translate to {language}:\n{text}"}]}
        try:
            r = await post_chat(self.client, self.chain, body, try_timeout=6.0)
            r.raise_for_status()
            out = clean(r.json()["choices"][0]["message"]["content"] or "")
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as e:
            log.warning("translate_failed", error=type(e).__name__)
            return None
        return out or None
