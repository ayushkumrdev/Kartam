"""Decides what the user wants: chat, a computer task, live information, the time, or nothing.

A model ensemble, not rules (measured 2026-12-10 on tests/router_cases.json, 72 held-out
phrasings in English, Hinglish and Hindi):

    nearest examples, param2-embedding      63/72   ~340 ms
    nearest examples, cache-embedding       60/72    ~65 ms
    Param classifying, 12 retrieved examples 67/72  ~650 ms (embedding + LLM)
    all three voting                         69/72  ~650 ms (run in parallel)

What it learns from is data: kartam_server/data/intents.json. Add phrasings there to teach it.
"""

from __future__ import annotations

import asyncio
import json
import math
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import httpx
import structlog

from .models import ModelChain, post_chat

log = structlog.get_logger()

INTENTS = ("chat", "task", "live", "clock", "dismiss")
EXAMPLES_FILE = Path(__file__).parent / "data" / "intents.json"

_PROMPT = """You route what a user said to their Windows voice assistant. Pick exactly one intent.
task = they want the computer to DO something, however short or casual: open, close, play, \
stop, louder, quieter, volume, back, forward, refresh, scroll, click, type, write, save, print, \
send, message, email, call, search for something, find, describe/read/explain what is on the \
screen or page, settings, wifi, bluetooth, files. Short imperative commands ("go back", \
"make it louder", "awaaz kam karo") are ALWAYS task.
live = they want current information that changes: weather, temperature, rain, news, \
headlines, scores, who is winning, stock indices (nifty, sensex), prices, rates, currency \
pairs, traffic, train status.
clock = the current time, date or day.
dismiss = declining or closing the exchange with nothing new to do: no, ok, it's okay, \
that's it, that's all, never mind, nothing, leave it.
chat = everything else said TO the assistant: greetings, thanks, questions it can answer \
from general knowledge, explanations, maths, advice, jokes, feelings, follow-up questions \
about the conversation.
Most similar known examples (follow them closely):
"""
_SCHEMA = {"type": "object", "properties": {"intent": {"type": "string", "enum": list(INTENTS)}},
           "required": ["intent"]}


@dataclass
class Routed:
    intent: str
    votes: dict[str, str] = field(default_factory=dict)
    ms: int = 0


class Router(Protocol):
    async def route(self, text: str) -> Routed: ...


class FixedRouter:
    """No models configured (or tests): everything goes to the planner, which can do it all."""

    def __init__(self, intent: str = "task", table: dict[str, str] | None = None):
        self.intent, self.table = intent, table or {}

    async def route(self, text: str) -> Routed:
        return Routed(self.table.get(text, self.intent))


def _cos(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (na * nb)


class EnsembleRouter:
    def __init__(self, base_url: str, api_key: str, llm_model: str,
                 embed_models: tuple[str, str] = ("param2-embedding", "cache-embedding"),
                 examples_file: Path = EXAMPLES_FILE, timeout: float = 4.0, k: int = 3,
                 shots: int = 12, transport: httpx.AsyncBaseTransport | None = None,
                 budget: float = 1.5, chain: ModelChain | None = None):
        self.llm_model, self.embed_models = llm_model, embed_models
        # Shared with the planner: once it found a model down, the router asks the next one.
        self.chain = chain or ModelChain([llm_model])
        self.budget = budget  # seconds to wait for members before voting with what's in
        self.examples_file, self.k, self.shots = examples_file, k, shots
        self.client = httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=timeout,
                                        headers={"Authorization": f"Bearer {api_key}"},
                                        transport=transport)
        self.labels: list[tuple[str, str]] = []
        self.vectors: dict[str, list[list[float]]] = {}
        self._ready: asyncio.Lock = asyncio.Lock()
        self._mtime = 0.0
        self._tried = 0.0

    async def _embed(self, model: str, texts: list[str],
                     timeout: float | None = None) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), 16):  # cache-embedding rejects large batches
            r = await self.client.post("/v1/embeddings", json={"model": model,
                                                               "input": texts[i:i + 16]},
                                       **({"timeout": timeout} if timeout else {}))
            r.raise_for_status()
            out += [d["embedding"] for d in r.json()["data"]]
        return out

    def _complete(self) -> bool:
        return len(self.vectors) == len(self.embed_models)

    async def warm(self) -> None:
        """Embed the examples: once, again whenever intents.json changes, and again (at most
        once a minute) for any model that failed. A cold model on Mancha can take well over
        the per-request timeout: param2-embedding did at startup on 2026-12-10."""
        mtime = self.examples_file.stat().st_mtime
        fresh = self.labels and mtime == self._mtime
        if fresh and (self._complete() or time.monotonic() - self._tried < 60):
            return
        async with self._ready:
            fresh = self.labels and mtime == self._mtime
            if fresh and (self._complete() or time.monotonic() - self._tried < 60):
                return
            self._tried = time.monotonic()
            data = json.loads(self.examples_file.read_text(encoding="utf-8"))["intents"]
            labels = [(intent, t) for intent, texts in data.items() for t in texts]
            vectors = dict(self.vectors) if fresh else {}
            for m in self.embed_models:
                if m in vectors:
                    continue
                try:
                    vectors[m] = await self._embed(m, [t for _, t in labels], timeout=60)
                except (httpx.HTTPError, KeyError, ValueError) as e:
                    log.warning("router_embed_examples_failed", model=m,
                                error=f"{type(e).__name__}: {str(e)[:200]}")
            self.labels, self.vectors, self._mtime = labels, vectors, mtime
            log.info("router_ready", examples=len(labels), models=list(vectors))

    async def _warm_quietly(self) -> None:
        try:
            await self.warm()
        except (OSError, ValueError, httpx.HTTPError) as e:
            log.warning("router_warm_failed", error=f"{type(e).__name__}: {str(e)[:200]}")

    def _knn(self, model: str, q: list[float]) -> tuple[str, list[int]]:
        scored = sorted(((_cos(q, v), j) for j, v in enumerate(self.vectors[model])),
                        reverse=True)
        votes: dict[str, float] = {}
        for s, j in scored[:self.k]:
            votes[self.labels[j][0]] = votes.get(self.labels[j][0], 0.0) + s
        return max(votes, key=votes.__getitem__), [j for _, j in scored[:self.shots]]

    async def _llm(self, text: str, nearest: list[int]) -> str:
        shots = "\n".join(f'"{self.labels[j][1]}" -> {self.labels[j][0]}'
                          for j in reversed(nearest))
        body = {"temperature": 0, "max_tokens": 20,
                "chat_template_kwargs": {"enable_thinking": False},
                "response_format": {"type": "json_schema",
                                    "json_schema": {"name": "intent", "schema": _SCHEMA}},
                "messages": [{"role": "system", "content": _PROMPT + shots},
                             {"role": "user", "content": text}]}
        r = await post_chat(self.client, self.chain, body)
        r.raise_for_status()
        content = r.json()["choices"][0]["message"]["content"] or ""
        intent = json.loads(content[content.find("{"):content.rfind("}") + 1])["intent"]
        if intent not in INTENTS:
            raise ValueError(f"unknown intent {intent!r}")
        return intent

    async def route(self, text: str) -> Routed:
        t0 = time.perf_counter()
        votes: dict[str, str] = {}
        if self.labels and not self._complete():
            # Retry a failed model in the background: never make the user wait for it.
            asyncio.create_task(self._warm_quietly())
        else:
            await self._warm_quietly()

        # The LLM's examples come from the better embedding, or whichever one is up.
        retrieval = next((m for m in self.embed_models if m in self.vectors), None)

        async def by_model(m: str) -> None:
            q = (await self._embed(m, [text]))[0]
            intent, nearest = self._knn(m, q)
            votes[f"knn:{m}"] = intent
            if m == retrieval:
                votes["llm"] = await self._llm(text, nearest)

        # Vote with whoever has answered by the deadline: a cold or slow member must never
        # sink the decision (the first query to param2-embedding took >3 s on 2026-12-10).
        tasks = {asyncio.create_task(by_model(m)): m for m in self.vectors}
        done, pending = (await asyncio.wait(tasks, timeout=self.budget)) if tasks else ((), ())
        for t in pending:
            t.cancel()
            log.info("router_member_late", model=tasks[t])
        for t in done:
            if t.exception():
                log.warning("router_member_failed", model=tasks[t],
                            error=f"{type(t.exception()).__name__}: {str(t.exception())[:200]}")
        intent = _vote(votes)
        ms = round((time.perf_counter() - t0) * 1000)
        log.info("routed", intent=intent, votes=votes, ms=ms)
        return Routed(intent, votes, ms)


def _vote(votes: dict[str, str]) -> str:
    if not votes:
        return "task"  # nothing answered: the planner can still do (or say) anything
    counts: dict[str, int] = {}
    for v in votes.values():
        counts[v] = counts.get(v, 0) + 1
    best = max(counts.values())
    leaders = [i for i, c in counts.items() if c == best]
    if len(leaders) == 1:
        return leaders[0]
    # A tie: trust the LLM, which saw the closest examples AND understands the sentence.
    return votes.get("llm") if votes.get("llm") in leaders else leaders[0]
