"""Seeing beyond the tree: the pointer's reply parsing, its request, and the session's
click-by-sight fallback (only with the user's vision switch on)."""

import asyncio
import json

import httpx

from kartam_server.models import ModelChain
from kartam_server.planner import NullPlanner
from kartam_server.protocol import Action, ActionMsg, Done, Observation, Prefs, Tool
from kartam_server.session import Session
from kartam_server.vision import ManchaPointer, parse_point


def test_points_are_read_on_the_0_1000_scale():
    assert parse_point('{"x": 400, "y": 700}') == (400, 700)
    assert parse_point('Sure. {"x": 12.6, "y": 0.4}') == (13, 0)
    assert parse_point('thinking {"x": 1, "y": 2} ... {"x": 500, "y": 63}') == (500, 63)
    for miss in ['{"x": -1, "y": -1}', '{"x": 0, "y": 0}', '{"x": 1200, "y": 5}',
                 "There is no purple elephant.", '{"x": "left"}', ""]:
        assert parse_point(miss) is None, miss


async def test_the_pointer_sends_the_picture_and_falls_back_to_the_next_model():
    seen = []

    def handle(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        if body["model"] == "Patram1.5-7B":
            return httpx.Response(503)
        return httpx.Response(200, json={"choices": [{"message": {"content":
                                                                  '{"x": 469, "y": 694}'}}]})

    p = ManchaPointer("http://mancha", "k", ModelChain(["Patram1.5-7B", "Qwen3.8-27B"]),
                      transport=httpx.MockTransport(handle))
    assert await p.point("iVBOR", "the Pay now button") == (469, 694)
    assert [b["model"] for b in seen] == ["Patram1.5-7B", "Qwen3.8-27B"]
    parts = seen[0]["messages"][0]["content"]
    assert parts[0]["image_url"]["url"] == "data:image/png;base64,iVBOR"
    assert "the Pay now button" in parts[1]["text"] and "0-1000" in parts[1]["text"]
    assert seen[0]["chat_template_kwargs"] == {"enable_thinking": False}


class Desktop:
    """Name lookups fail; a capture returns a picture; a click by point works."""

    def __init__(self):
        self.actions: list[Action] = []
        self.done: list[Done] = []
        self.session: Session | None = None

    async def send(self, msg):
        if isinstance(msg, ActionMsg):
            a = msg.action
            self.actions.append(a)
            target = a.args.get("target") or {}
            if a.tool == Tool.CAPTURE:
                ans = Observation(action_id=msg.action_id, ok=True,
                                  data={"image": "iVBOR", "width": 800, "height": 600})
            elif a.tool == Tool.CLICK and "point" not in target:
                ans = Observation(action_id=msg.action_id, ok=False, error="not_found")
            else:
                ans = Observation(action_id=msg.action_id, ok=True)
            asyncio.get_running_loop().call_soon(
                lambda: asyncio.ensure_future(self.session.on_message(ans)))
        elif isinstance(msg, Done):
            self.done.append(msg)


class Steps:
    def __init__(self, *steps):
        self.steps = list(steps)

    async def next_action(self, ctx):
        return self.steps.pop(0)


class FixedPointer:
    def __init__(self, point):
        self.point_at, self.asked = point, []

    async def point(self, image, what):
        self.asked.append((image, what))
        return self.point_at


def _session(pointer, vision):
    d = Desktop()
    gear = Action(tool=Tool.CLICK, args={"target": {"description": "the gear icon"}})
    d.session = Session(d.send, None, Steps(gear, Action(tool=Tool.DONE, args={"say": ""})),
                        action_timeout=1, pointer=pointer)
    d.session.vision = vision
    return d


async def test_not_found_by_name_is_found_by_sight_when_allowed():
    pointer = FixedPointer((910, 40))
    d = _session(pointer, vision=True)
    await d.session.on_message(_transcript("settings wala icon dabao"))
    await d.session.task
    assert [a.tool for a in d.actions] == [Tool.CLICK, Tool.CAPTURE, Tool.CLICK]
    assert d.actions[-1].args["target"] == {"point": [910, 40], "description": "the gear icon"}
    assert pointer.asked == [("iVBOR", "the gear icon")]
    assert d.done[-1].ok


async def test_no_picture_is_ever_taken_with_vision_off():
    pointer = FixedPointer((910, 40))
    d = _session(pointer, vision=False)
    await d.session.on_message(_transcript("settings wala icon dabao"))
    await d.session.task
    assert Tool.CAPTURE not in [a.tool for a in d.actions] and not pointer.asked


async def test_nothing_is_clicked_when_the_model_sees_nothing():
    d = _session(FixedPointer(None), vision=True)
    await d.session.on_message(_transcript("settings wala icon dabao"))
    await d.session.task
    assert [a.tool for a in d.actions] == [Tool.CLICK, Tool.CAPTURE]


async def test_the_vision_switch_comes_from_the_device():
    s = Session(lambda m: asyncio.sleep(0), None, NullPlanner())
    assert not s.vision
    await s.on_message(Prefs(vision=True))
    assert s.vision


def _transcript(text):
    from kartam_server.protocol import Transcript

    return Transcript(text=text)
