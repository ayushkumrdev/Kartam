"""Kartam's conversational side: answers the user, or says the request needs the computer.

Measured 2026-12-10: inside the planner's tool prompt, Param could not hold a conversation
(it opened Google for "hi kaise ho", typed jokes into the focused window and pressed
Ctrl+Alt+Del for "my mood is bad"). As a plain chat call with its own prompt it answers well.
The session runs this and the planner AT THE SAME TIME, so tasks pay no extra latency.
"""

from __future__ import annotations

import re
from typing import Protocol

import httpx
import structlog

log = structlog.get_logger()

_PROMPT = """You are Kartam, a warm, friendly personal voice assistant made by BharatGen. \
You live on the user's Windows computer. Everything you say is spoken aloud, and the user \
may be blind or low-vision.

Answer the user like a caring, clever friend:
- 1 to 3 short spoken sentences. Actually answer; never repeat the question back.
- No markdown, lists, symbols or emoji: plain sentences that sound natural aloud.
- Reply in {language}, whatever language the user spoke.
- Use the earlier conversation for follow-ups.
- If they ask you to do something on the computer, say briefly what you can do instead.
- You are Kartam by BharatGen. Never claim to be made by anyone else.

Now: {now}"""

_LANGUAGES = {"en": "English", "hi": "Hindi (Devanagari script)"}

# Measured 2026-12-10: asked to decide "talk or act" themselves, Param models got it right
# only 11-12 of 16 times (they "answered" notepad kholo with "Notepad khola gaya hai").
# So the decision is a rule: any action word -> the computer side. Free, instant, predictable.
_ACTION = re.compile(
    r"(?<![\w\u0900-\u097f])(?:"
    # English verbs and live-data words
    r"open|launch|start|close|quit|exit|play|pause|resume|stop|skip|next|previous|mute|unmute|"
    r"volume|louder|quieter|search|google|find|look\s?up|show|type|write|send|message|"
    r"mail|email|reply|forward|call|dial|download|upload|save|print|delete|remove|click|"
    r"press|tap|scroll|select|copy|paste|cut|undo|redo|zoom|go\s?to|switch|minimi[sz]e|"
    r"maximi[sz]e|turn\s?on|turn\s?off|enable|disable|set|install|book\s+(?:a|my|the|tickets?|flights?|trains?|cabs?)|order|buy|pay|"
    r"read|screen|page|window|tab|weather|forecast|news|score|price|stock|train|flight|"
    r"youtube|whatsapp|gmail|spotify|notepad|calculator|chrome|word|excel|settings|"
    r"wifi|bluetooth|brightness|"
    # Hinglish (Latin script)
    r"khol\w*|chala\w*|chalu|band|bhej\w*|dikha\w*|dhoond\w*|dhund\w*|likh\w*|"
    r"padh\w*|sunao\s+(?:gaana|song)|baja\w*|bada|badha\w*|kam\s+karo|"
    r"mausam|khabar|samachar|"
    # Devanagari
    r"खोल[ऀ-ॿ]*|चला[ऀ-ॿ]*|चालू|बंद|भेज[ऀ-ॿ]*|दिखा[ऀ-ॿ]*|ढूंढ[ऀ-ॿ]*|ढूँढ[ऀ-ॿ]*|लिख[ऀ-ॿ]*|पढ़[ऀ-ॿ]*|बजा[ऀ-ॿ]*|"
    r"मौसम|खबर|समाचार"
    r")(?![\w\u0900-\u097f])",
    re.IGNORECASE,
)


def needs_computer(text: str) -> bool:
    return bool(_ACTION.search(text))


_THINK = re.compile(r"<think>.*?</think>", re.S)


class Talker(Protocol):
    async def respond(self, text: str, conversation: list[tuple[str, str]], now: str,
                      lang: str = "en") -> str | None:
        """The spoken answer, or None if no answer could be had."""
        ...


class NoTalker:
    """No chat model configured: everything goes to the planner."""

    async def respond(self, text, conversation, now, lang="en"):
        return None


class ParamTalker:
    def __init__(self, base_url: str, model: str, api_key: str, timeout: float = 8.0,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.model = model
        self.client = httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=timeout,
                                        headers={"Authorization": f"Bearer {api_key}"},
                                        transport=transport)

    async def respond(self, text: str, conversation: list[tuple[str, str]], now: str,
                      lang: str = "en") -> str | None:
        system = _PROMPT.format(now=now or "unknown", language=_LANGUAGES.get(lang, "English"))
        msgs = [{"role": "system", "content": system}]
        for user, kartam in conversation[-6:]:
            msgs += [{"role": "user", "content": user}, {"role": "assistant", "content": kartam}]
        msgs.append({"role": "user", "content": text})
        body = {"model": self.model, "messages": msgs, "temperature": 0.5, "max_tokens": 220,
                "chat_template_kwargs": {"enable_thinking": False}}
        try:
            r = await self.client.post("/v1/chat/completions", json=body)
            r.raise_for_status()
            out = _THINK.sub("", r.json()["choices"][0]["message"]["content"] or "").strip()
        except (httpx.HTTPError, KeyError, ValueError) as e:
            log.warning("talker_failed", error=str(e)[:200])
            return None  # the planner still has the request
        return out or None
