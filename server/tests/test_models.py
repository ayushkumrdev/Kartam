"""A text model that stops answering must not stop Kartam: the next model in line answers."""

import asyncio
import json

import httpx
import pytest

from kartam_server.models import ModelChain, post_chat
from kartam_server.planner import OpenAIPlanner, PlannerContext
from kartam_server.protocol import Tool
from kartam_server.readout import ParamSummarizer
from kartam_server.talker import ParamTalker

MODELS = ["bharatgen-param", "gemma-4-31b", "Qwen3.8-27B"]


def reply(content: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


class Mancha:
    """Fake Mancha: `down` models time out (or return `status`); the rest answer."""

    def __init__(self, down=(), status=None, content="ok"):
        self.down, self.status, self.content = set(down), status, content
        self.asked: list[str] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        model = json.loads(req.content)["model"]
        self.asked.append(model)
        if model in self.down:
            if self.status:
                return httpx.Response(self.status, json={"error": "litellm.InternalServerError"})
            raise httpx.ReadTimeout("no reply", request=req)
        return reply(self.content)

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url="http://mancha", transport=httpx.MockTransport(self))


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_a_failed_model_waits_at_the_back_of_the_line_then_returns():
    clock = Clock()
    chain = ModelChain(MODELS, cooldown=60, clock=clock)
    assert chain.order() == MODELS
    chain.failed("bharatgen-param")
    assert chain.order() == ["gemma-4-31b", "Qwen3.8-27B", "bharatgen-param"]
    clock.now = 61
    assert chain.order() == MODELS


def test_a_model_that_stays_down_is_skipped_longer_each_time_until_it_answers():
    clock = Clock()
    chain = ModelChain(MODELS, cooldown=60, max_cooldown=600, clock=clock)
    waits = []
    for _ in range(6):
        chain.failed("bharatgen-param")
        chain.failed("bharatgen-param")  # a second late failure in the same window: no extra
        start = clock.now
        while chain.order()[0] != "bharatgen-param":
            clock.now += 1
        waits.append(clock.now - start)
    assert waits == [60, 120, 240, 480, 600, 600]
    chain.ok("bharatgen-param")
    chain.failed("bharatgen-param")
    assert chain._down_until["bharatgen-param"] - clock.now == 60


def test_when_every_model_failed_all_are_still_tried_in_order():
    chain = ModelChain(MODELS, clock=Clock())
    for m in MODELS:
        chain.failed(m)
    assert chain.order() == MODELS


def test_chain_drops_blanks_and_repeats():
    assert ModelChain(["a", "", "b", "a"]).models == ["a", "b"]
    with pytest.raises(ValueError):
        ModelChain(["", ""])


async def test_a_timeout_moves_on_to_the_next_model_and_is_remembered():
    mancha = Mancha(down={"bharatgen-param"})
    chain = ModelChain(MODELS, clock=Clock())
    r = await post_chat(mancha.client(), chain, {"messages": []})
    assert r.status_code == 200
    assert mancha.asked == ["bharatgen-param", "gemma-4-31b"]
    mancha.asked.clear()
    await post_chat(mancha.client(), chain, {"messages": []})
    assert mancha.asked == ["gemma-4-31b"]  # the dead model costs no second timeout


async def test_a_server_error_moves_on_but_a_bad_request_is_returned():
    mancha = Mancha(down={"bharatgen-param"}, status=500)
    r = await post_chat(mancha.client(), ModelChain(MODELS, clock=Clock()), {"messages": []})
    assert r.status_code == 200 and mancha.asked == ["bharatgen-param", "gemma-4-31b"]

    mancha = Mancha(down={"bharatgen-param"}, status=422)
    r = await post_chat(mancha.client(), ModelChain(MODELS, clock=Clock()), {"messages": []})
    assert r.status_code == 422 and mancha.asked == ["bharatgen-param"]


async def test_every_model_down_raises_the_last_error():
    mancha = Mancha(down=set(MODELS))
    with pytest.raises(httpx.ReadTimeout):
        await post_chat(mancha.client(), ModelChain(MODELS, clock=Clock()), {"messages": []})
    assert mancha.asked == MODELS


async def test_only_the_last_model_gets_the_full_timeout():
    seen: list[tuple[str, float]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((json.loads(req.content)["model"], req.extensions["timeout"]["read"]))
        raise httpx.ReadTimeout("no reply", request=req)

    client = httpx.AsyncClient(base_url="http://m", timeout=8,
                               transport=httpx.MockTransport(handler))
    with pytest.raises(httpx.ReadTimeout):
        await post_chat(client, ModelChain(["a", "b"], clock=Clock()), {}, try_timeout=4)
    assert seen == [("a", 4), ("b", 8)]


async def test_planner_falls_back_when_param_is_down():
    mancha = Mancha(down={"bharatgen-param"},
                    content='{"tool": "open_app", "args": {"name": "notepad"}}')
    planner = OpenAIPlanner("http://mancha", "bharatgen-param", "k",
                            transport=httpx.MockTransport(mancha), chain=ModelChain(MODELS))
    action = await planner.next_action(PlannerContext(command="Notepad kholo", reply_language="en"))
    assert action.tool == Tool.OPEN_APP
    assert mancha.asked == ["bharatgen-param", "gemma-4-31b"]


async def test_chat_asks_the_next_model_when_the_first_fails():
    mancha = Mancha(down={"bharatgen-param"}, status=500, content="Namaste!")
    talker = ParamTalker("http://mancha", "bharatgen-param", "k", hedge_after=5,
                         transport=httpx.MockTransport(mancha), chain=ModelChain(MODELS))
    assert await talker.respond("hi", [], "now") == "Namaste!"
    assert mancha.asked == ["bharatgen-param", "gemma-4-31b"]


async def test_chat_hedges_a_slow_model_with_the_next_one():
    async def handler(req: httpx.Request) -> httpx.Response:
        if json.loads(req.content)["model"] == "bharatgen-param":
            await asyncio.sleep(5)
        return reply("from " + json.loads(req.content)["model"])

    talker = ParamTalker("http://mancha", "bharatgen-param", "k", hedge_after=0.05,
                         transport=httpx.MockTransport(handler), chain=ModelChain(MODELS))
    assert await asyncio.wait_for(talker.respond("hi", [], "now"), 2) == "from gemma-4-31b"


async def test_page_summary_falls_back():
    mancha = Mancha(down={"bharatgen-param"}, content="Two unread emails from Ramesh.")
    s = ParamSummarizer("http://mancha", "bharatgen-param", "k",
                        transport=httpx.MockTransport(mancha), chain=ModelChain(MODELS))
    assert await s.summarize("Inbox ...", "en") == "Two unread emails from Ramesh."
