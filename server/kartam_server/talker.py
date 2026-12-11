"""Kartam's conversational side: answers the user, or says the request needs the computer.

Measured 2026-12-10: inside the planner's tool prompt, Param could not hold a conversation
(it opened Google for "hi kaise ho", typed jokes into the focused window and pressed
Ctrl+Alt+Del for "my mood is bad"). As a plain chat call with its own prompt it answers well.
The router (router.py) decides when this is used; the session starts it speculatively.
"""

from __future__ import annotations

import asyncio
import re
from typing import Protocol

import httpx
import structlog

from .models import ModelChain, failed_reply

log = structlog.get_logger()

_PROMPT = """You are Kartam, a warm, friendly personal voice assistant made by BharatGen. \
You live on the user's Windows computer. Everything you say is spoken aloud, so keep it \
easy to follow by ear.

Answer the user like a caring, clever friend:
- 1 to 3 short spoken sentences. Actually answer; never repeat the question back.
- Do what they ask in the answer itself: asked for a joke, tell the joke; asked for a fact,
  state it; asked for advice, give it. Never just promise to.
- Arithmetic: never work it out yourself. Write the calculation inside double brackets and
  it will be computed, e.g. "15 percent of 2400 is [[2400*15/100]]." or
  "That's [[37*200]] rupees." Use only numbers and + - * / ( ).
- No markdown, lists, symbols or emoji: plain sentences that sound natural aloud.
- Reply in {language}, whatever language the user spoke.
- Use the earlier conversation for follow-ups.
- If they ask you to do something on the computer, say briefly what you can do instead.
- You are Kartam by BharatGen. Never claim to be made by anyone else.

Now: {now}"""

_LANGUAGES = {"en": "English", "hi": "Hindi (Devanagari script)"}

_CALC = re.compile(r"\[\[([^\[\]]{1,80})\]\]")


def _evaluate(expr: str) -> str | None:
    """Safely evaluate + - * / ( ) on numbers. Never eval(): this text came from a model."""
    import ast
    import operator as op

    ops = {ast.Add: op.add, ast.Sub: op.sub, ast.Mult: op.mul, ast.Div: op.truediv,
           ast.USub: op.neg, ast.UAdd: op.pos}

    def walk(n):
        if isinstance(n, ast.Constant) and isinstance(n.value, int | float):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in ops:
            return ops[type(n.op)](walk(n.left), walk(n.right))
        if isinstance(n, ast.UnaryOp) and type(n.op) in ops:
            return ops[type(n.op)](walk(n.operand))
        raise ValueError("not arithmetic")

    try:
        value = walk(ast.parse(expr.replace(",", "").replace("x", "*"), mode="eval").body)
    except (ValueError, SyntaxError, ZeroDivisionError, TypeError):
        return None
    value = round(value, 4)
    return f"{int(value):,}" if value == int(value) else f"{value:,}"


def fill_calculations(text: str) -> str:
    return _CALC.sub(lambda m: _evaluate(m.group(1)) or m.group(1), text)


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
                 transport: httpx.AsyncBaseTransport | None = None, hedge_after: float = 2.5,
                 chain: ModelChain | None = None):
        self.model = model
        self.chain = chain or ModelChain([model])
        self.hedge_after = hedge_after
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
        body = {"messages": msgs, "temperature": 0.5, "max_tokens": 220,
                "chat_template_kwargs": {"enable_thinking": False}}
        try:
            r = await self._hedged(body)
            r.raise_for_status()
            out = _THINK.sub("", r.json()["choices"][0]["message"]["content"] or "").strip()
        except (httpx.HTTPError, KeyError, ValueError, TimeoutError) as e:
            log.warning("talker_failed", error=f"{type(e).__name__}: {str(e)[:200]}")
            return None  # the planner still has the request
        return fill_calculations(out) or None

    async def _hedged(self, body: dict) -> httpx.Response:
        """Mancha sometimes takes 4-5 s for a reply that usually takes 0.4 s (2026-12-10), and a
        model can stop answering altogether (Param, 2026-12-11). If the first request is slow or
        fails, ask the next model in line too and use whichever answers first."""
        order = self.chain.order()
        backup = order[1] if len(order) > 1 else order[0]
        tasks: dict[asyncio.Task, str] = {}

        def post(model: str) -> None:
            req = self.client.post("/v1/chat/completions", json={**body, "model": model})
            tasks[asyncio.create_task(req)] = model

        post(order[0])
        try:
            done, _ = await asyncio.wait(set(tasks), timeout=self.hedge_after)
            hedged = False
            while True:
                for t in done:
                    if t.exception() is None and not failed_reply(t.result()):
                        self.chain.ok(tasks[t])
                        return t.result()
                    err = t.exception()
                    why = str(err) if err else f"HTTP {t.result().status_code}"
                    self.chain.failed(tasks[t], why)
                if not hedged:
                    post(backup)
                    hedged = True
                pending = {t for t in tasks if not t.done()}
                if not pending:
                    break
                done, _ = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            return next(iter(tasks)).result()  # all failed: the first one's error or 5xx reply
        finally:
            # Also when we are cancelled (the kill switch): stop the requests still in flight
            # and read their outcome, so no error is left unretrieved.
            for t in tasks:
                if not t.done():
                    t.cancel()
                t.add_done_callback(lambda t: t.cancelled() or t.exception())
