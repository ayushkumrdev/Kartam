"""Which text model answers: the configured one, else the next one in line.

On 2026-12-11 `bharatgen-param` and `gpt-oss-120b` stopped answering on Mancha (no reply in 60 s,
even to "say hello") while `gemma-4-31b` and `Qwen3.8-27B` kept working; on Kartam's planner
benchmark that day gemma gave a sensible first action for 20/20 commands (median 1.1 s) and
Qwen 19/20 (median 1.8 s). So every text job (planner, chat, page summaries) tries its models in
order, and a model that failed is skipped for a while instead of costing a timeout every step.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence

import httpx
import structlog

from .metrics import MODEL_FAILURES, MODEL_SECONDS, failure_reason

log = structlog.get_logger()


class ModelChain:
    """Models in order of preference. One that failed goes to the back of the line for
    `cooldown` seconds (a circuit breaker), twice as long each time it fails again, up to
    `max_cooldown`: a model that stays down costs one slow request every few minutes, not every
    minute. If all have failed, all are tried anyway."""

    def __init__(self, models: Sequence[str], cooldown: float = 60.0,
                 max_cooldown: float = 600.0, clock: Callable[[], float] = time.monotonic):
        self.models = [m for m in dict.fromkeys(models) if m]
        if not self.models:
            raise ValueError("ModelChain needs at least one model")
        self.cooldown, self.max_cooldown = cooldown, max_cooldown
        self.clock = clock
        self._down_until: dict[str, float] = {}
        self._strikes: dict[str, int] = {}

    @property
    def primary(self) -> str:
        return self.models[0]

    def order(self) -> list[str]:
        now = self.clock()
        up = [m for m in self.models if self._down_until.get(m, 0.0) <= now]
        return up + [m for m in self.models if m not in up]

    def failed(self, model: str, why: str = "") -> None:
        if self._down_until.get(model, 0.0) > self.clock():
            return  # already skipped (a request sent before it was marked down)
        strikes = self._strikes.get(model, 0) + 1
        self._strikes[model] = strikes
        seconds = min(self.cooldown * 2 ** (strikes - 1), self.max_cooldown)
        self._down_until[model] = self.clock() + seconds
        log.warning("model_skipped", model=model, seconds=seconds, why=why[:120])

    def ok(self, model: str) -> None:
        self._down_until.pop(model, None)
        self._strikes.pop(model, None)


def mancha_client(base_url: str, api_key: str, timeout: float,
                  transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    """An HTTP client for Mancha's OpenAI-compatible API. The key goes in a header only."""
    return httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=timeout,
                             headers={"Authorization": f"Bearer {api_key}"}, transport=transport)


async def post_once(client: httpx.AsyncClient, path: str, model: str, **kw) -> httpx.Response:
    """One request to one model, timed and counted for /metrics. Raises what httpx raises."""
    t0 = time.perf_counter()
    try:
        r = await client.post(path, **kw)
    except httpx.TransportError as e:
        MODEL_FAILURES.labels(model, failure_reason(e)).inc()
        raise
    if r.status_code >= 400:
        MODEL_FAILURES.labels(model, str(r.status_code)).inc()
    else:
        MODEL_SECONDS.labels(model).observe(time.perf_counter() - t0)
    return r


def failed_reply(r: httpx.Response) -> bool:
    """A server error means the model is unwell; a 4xx is about the request and is returned."""
    return r.status_code >= 500


async def post_chat(client: httpx.AsyncClient, chain: ModelChain, body: dict,
                    try_timeout: float | None = None) -> httpx.Response:
    """POST /v1/chat/completions with each model in turn until one answers.

    A timeout, a connection error or a 5xx moves on to the next model. Every model but the
    last gets `try_timeout` (if set), so a dead first model costs seconds, not the full timeout.
    """
    order = chain.order()
    last: Exception | None = None
    for i, model in enumerate(order):
        extra = {"timeout": try_timeout} if try_timeout and i < len(order) - 1 else {}
        try:
            r = await post_once(client, "/v1/chat/completions", model,
                                json={**body, "model": model}, **extra)
        except httpx.TransportError as e:
            chain.failed(model, f"{type(e).__name__}: {e}")
            last = e
            continue
        if failed_reply(r):
            chain.failed(model, f"HTTP {r.status_code}")
            last = httpx.HTTPStatusError(f"HTTP {r.status_code} from {model}", request=r.request,
                                         response=r)
            continue
        chain.ok(model)
        return r
    assert last is not None
    raise last
