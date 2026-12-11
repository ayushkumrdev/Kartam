"""Translate the selection: the request param-translate needs, its reply cleaned, and the
session flow from "translate this to Hindi" to the spoken translation."""

import asyncio
import json

import httpx

from kartam_server.models import ModelChain
from kartam_server.planner import NullPlanner
from kartam_server.protocol import ActionMsg, Done, Observation, Tool, Transcript
from kartam_server.session import Session
from kartam_server.translate import ManchaTranslator, clean


def test_reply_is_cleaned():
    assert clean("<think>\n\n</think>\n\nनमस्ते दुनिया") == "नमस्ते दुनिया"
    assert clean("Translate to Hindi: नमस्ते") == "नमस्ते"
    assert clean("") == ""


async def test_the_language_is_named_up_front_and_a_failed_model_is_skipped():
    seen = []

    def handle(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        if body["model"] == "param-translate":
            return httpx.Response(502)
        return httpx.Response(200, json={"choices": [{"message": {"content": "नमस्ते"}}]})

    t = ManchaTranslator("http://mancha", "k", ModelChain(["param-translate", "gemma-4-31b"]),
                         transport=httpx.MockTransport(handle))
    assert await t.translate("  Hello\n  there ", "hi") == "नमस्ते"
    assert seen[0]["messages"][0]["content"] == "Translate to Hindi:\nHello there"
    assert [b["model"] for b in seen] == ["param-translate", "gemma-4-31b"]
    assert await t.translate("Hello", "xx") is None  # an unknown language is never sent


class Desktop:
    def __init__(self, selection):
        self.selection, self.actions, self.done = selection, [], []
        self.session: Session | None = None

    async def send(self, msg):
        if isinstance(msg, ActionMsg):
            self.actions.append(msg.action)
            if self.selection:
                ans = Observation(action_id=msg.action_id, ok=True, data={"text": self.selection})
            else:
                ans = Observation(action_id=msg.action_id, ok=False, error="no_selection")
            asyncio.get_running_loop().call_soon(
                lambda: asyncio.ensure_future(self.session.on_message(ans)))
        elif isinstance(msg, Done):
            self.done.append(msg)


class Echo:
    def __init__(self):
        self.asked = []

    async def translate(self, text, to):
        self.asked.append((text, to))
        return f"[{to}] {text}"


async def test_translate_this_speaks_the_translation():
    d, echo = Desktop("Pay before 18 December"), Echo()
    d.session = Session(d.send, None, NullPlanner(), action_timeout=1, translator=echo)
    await d.session.on_message(Transcript(text="ise hindi mein translate karo"))
    await d.session.task
    assert d.actions[0].tool == Tool.READ_SCREEN
    assert d.actions[0].args == {"scope": "selection", "translate_to": "hi"}
    assert echo.asked == [("Pay before 18 December", "hi")]
    assert d.done[-1].ok and d.done[-1].text == "[hi] Pay before 18 December"


async def test_nothing_selected_says_so():
    d = Desktop("")
    d.session = Session(d.send, None, NullPlanner(), action_timeout=1, translator=Echo())
    await d.session.on_message(Transcript(text="translate this to English"))
    await d.session.task
    assert not d.done[-1].ok and "Select the text first" in d.done[-1].text
