import asyncio

from kartam_server.asr import NoAsr
from kartam_server.planner import NullPlanner
from kartam_server.protocol import (
    ActionMsg,
    Done,
    Observation,
    Tool,
    Transcript,
    UserReply,
)
from kartam_server.session import Session


class FakeDesktop:
    """Answers every action like the real desktop would."""

    def __init__(self, ok=True, reply="haan"):
        self.ok, self.reply = ok, reply
        self.actions: list = []
        self.done: list[Done] = []
        self.session: Session | None = None

    async def send(self, msg):
        if isinstance(msg, ActionMsg):
            self.actions.append(msg.action)
            if msg.action.tool == Tool.ASK_USER:
                ans = UserReply(action_id=msg.action_id, text=self.reply)
            else:
                ans = Observation(action_id=msg.action_id, ok=self.ok, error=None if self.ok
                                  else "not found")
            asyncio.get_running_loop().call_soon(
                lambda: asyncio.ensure_future(self.session.on_message(ans)))
        elif isinstance(msg, Done):
            self.done.append(msg)


def make(**kw):
    d = FakeDesktop(**kw)
    d.session = Session(d.send, NoAsr(), NullPlanner(), action_timeout=1, confirm_timeout=1)
    return d


async def run(d, text):
    await d.session.on_message(Transcript(text=text))
    await d.session.task


async def test_simple_command_uses_matcher():
    d = make()
    await run(d, "pause")
    assert [a.tool for a in d.actions] == [Tool.PRESS_KEYS]
    assert d.done[-1].ok and d.done[-1].route == "matcher"


async def test_youtube_saved_plan():
    d = make()
    await run(d, "youtube pe kesariya chalao")
    assert [a.tool for a in d.actions] == [Tool.OPEN_URL, Tool.WAIT_FOR, Tool.CLICK]
    assert d.done[-1].route == "saved_plan"


async def test_unknown_goes_to_planner_and_says_so():
    d = make()
    await run(d, "download my electricity bill")
    assert d.done[-1].route == "planner" and not d.done[-1].ok


async def test_send_button_needs_confirmation():
    d = make(reply="nahi")
    await run(d, "click send")
    assert d.actions[0].tool == Tool.ASK_USER  # asked first
    assert len(d.actions) == 1  # and did not click after "no"
    assert not d.done[-1].ok


async def test_send_button_runs_after_yes():
    d = make(reply="haan")
    await run(d, "click send")
    assert [a.tool for a in d.actions] == [Tool.ASK_USER, Tool.CLICK]
    assert d.done[-1].ok


async def test_failed_action_reports_failure():
    d = make(ok=False)
    await run(d, "click submit")
    assert not d.done[-1].ok


async def test_spoken_answer_resolves_question():
    """The desktop sends the answer as a new transcript, not as a user_reply."""
    sent = []
    s = None

    async def send(msg):
        sent.append(msg)
        if isinstance(msg, ActionMsg):
            if msg.action.tool == Tool.ASK_USER:
                asyncio.get_running_loop().call_soon(
                    lambda: asyncio.ensure_future(s.on_message(Transcript(text="हाँ"))))
            else:
                ans = Observation(action_id=msg.action_id, ok=True)
                asyncio.get_running_loop().call_soon(
                    lambda: asyncio.ensure_future(s.on_message(ans)))

    s = Session(send, NoAsr(), NullPlanner(), action_timeout=1, confirm_timeout=1)
    await s.on_message(Transcript(text="click send"))
    await s.task
    done = [m for m in sent if isinstance(m, Done)]
    assert done[-1].ok
