import asyncio

import httpx

from kartam_server.asr import NoAsr
from kartam_server.planner import NullPlanner
from kartam_server.protocol import (
    Action,
    ActionMsg,
    Done,
    Observation,
    Tool,
    Transcript,
    UserReply,
)
from kartam_server.router import FixedRouter, _vote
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
    assert not d.done[-1].ok and d.done[-1].text  # a failure is spoken


async def test_finished_tasks_are_silent():
    # "Done, done, done" after every command is noise: success speaks nothing.
    for cmd in ("pause", "youtube pe kesariya chalao", "open chrome"):
        d = make()
        await run(d, cmd)
        assert d.done[-1].ok and d.done[-1].text == "" and not d.done[-1].follow_up, cmd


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


def test_devanagari_send_needs_confirmation():
    from kartam_server import safety
    from kartam_server.protocol import Action

    def click(name):
        return safety.check(Action(tool=Tool.CLICK, args={"target": {"name_contains": name}}))

    for name in ["भेजो", "Send", "send karo", "Pay now"]:
        assert click(name).needs_confirmation, name
    for name in ["Sender name", "Inbox", "भेजोगे"]:
        assert not click(name).needs_confirmation, name


class FakeAsr:
    def __init__(self, text):
        self.text = text

    async def transcribe(self, audio, codec, sample_rate, languages=None):
        return self.text


async def test_local_routing_client_gets_the_transcript_back():
    """A desktop that routes on its own gets only `heard`; the server does not act."""
    from kartam_server.protocol import AudioEnd, AudioStart, Heard, Hello

    sent = []

    async def send(msg):
        sent.append(msg)

    s = Session(send, FakeAsr("pause"), NullPlanner())
    await s.on_message(Hello(client_version="t", capabilities=["local_routing"]))
    await s.on_message(AudioStart(codec="pcm16"))
    s.on_audio(b"\0\0" * 160)
    await s.on_message(AudioEnd())
    assert any(isinstance(m, Heard) and m.final and m.text == "pause" for m in sent)
    assert not any(isinstance(m, ActionMsg) for m in sent)
    assert s.task is None


async def test_old_clients_still_get_server_routing():
    from kartam_server.protocol import AudioEnd, AudioStart, Hello

    d = FakeDesktop()
    d.session = Session(d.send, FakeAsr("pause"), NullPlanner(), action_timeout=1)
    await d.session.on_message(Hello(client_version="t"))
    await d.session.on_message(AudioStart(codec="pcm16"))
    d.session.on_audio(b"\0\0" * 160)
    await d.session.on_message(AudioEnd())
    await d.session.task
    assert [a.tool for a in d.actions] == [Tool.PRESS_KEYS]


class FakeSummarizer:
    async def summarize(self, screen_text, lang):
        return f"summary[{lang}]: {screen_text[:5]}"


async def test_read_screen_is_spoken_as_a_summary():
    sent = []
    s = None

    async def send(msg):
        sent.append(msg)
        if isinstance(msg, ActionMsg):
            ans = Observation(action_id=msg.action_id, ok=True,
                              data={"text": "Inbox Compose Settings ... 6000 chars"})
            asyncio.get_running_loop().call_soon(lambda: asyncio.ensure_future(s.on_message(ans)))

    s = Session(send, NoAsr(), NullPlanner(), action_timeout=1, summarizer=FakeSummarizer())
    await s.on_message(Transcript(text="read this page"))
    await s.task
    done = [m for m in sent if isinstance(m, Done)]
    assert done[-1].ok and done[-1].text == "summary[en]: Inbox"


class ChatPlanner:
    """Answers directly, and records what context it was given."""

    def __init__(self):
        self.contexts = []

    async def next_action(self, ctx):
        self.contexts.append(ctx)
        return Action(tool=Tool.DONE, args={"say": f"answer to {ctx.command}", "ok": True})


async def test_conversation_answers_follow_up_and_remember():
    d = FakeDesktop()
    planner = ChatPlanner()
    d.session = Session(d.send, NoAsr(), planner, action_timeout=1)
    await run(d, "capital of australia kya hai")
    await run(d, "aur uski population?")
    assert d.actions == []  # talking never touches the computer
    assert d.done[-1].route == "chat" and d.done[-1].follow_up
    assert planner.contexts[1].conversation == [
        ("capital of australia kya hai", "answer to capital of australia kya hai")]
    assert "IST" in planner.contexts[0].now


async def test_silence_returns_the_overlay_to_idle():
    from kartam_server.protocol import AudioEnd, AudioStart, State, Status

    sent = []

    async def send(msg):
        sent.append(msg)

    s = Session(send, FakeAsr("  "), NullPlanner())
    await s.on_message(AudioStart(codec="pcm16", sample_rate=16000))
    s.on_audio(b"\x00\x00" * 1600)
    await s.on_message(AudioEnd())
    assert isinstance(sent[-1], Status) and sent[-1].state == State.IDLE
    await s.on_message(AudioStart(codec="pcm16", sample_rate=16000))
    await s.on_message(AudioEnd())  # no audio at all
    assert sent[-1].state == State.IDLE


async def test_dismiss_with_nothing_pending_does_nothing():
    for word in ("nahi", "no", "नहीं", "okay", "never mind"):
        d = FakeDesktop()
        d.session = Session(d.send, NoAsr(), ChatPlanner(), router=FixedRouter("dismiss"))
        await run(d, word)
        assert d.actions == [] and d.done[-1].route == "dismiss" and d.done[-1].text == "", word


class FakeTalker:
    async def respond(self, text, conversation, now, lang="en"):
        return f"chat: {text}"


async def test_talk_goes_to_the_talker_and_tasks_to_the_planner():
    d = FakeDesktop()
    planner = ChatPlanner()
    router = FixedRouter("task", {"tell me a joke": "chat"})
    d.session = Session(d.send, NoAsr(), planner, action_timeout=1, talker=FakeTalker(),
                        router=router)
    await run(d, "tell me a joke")
    assert d.done[-1].text == "chat: tell me a joke" and d.done[-1].follow_up
    # The planner's first step was started speculatively, but nothing it planned ran.
    assert d.actions == []
    await run(d, "download my electricity bill")
    assert planner.contexts[-1].conversation == [("tell me a joke", "chat: tell me a joke")]
    assert d.done[-1].route == "chat"  # ChatPlanner answers with done and no computer step


async def test_date_and_time_come_from_the_clock_not_a_model():
    for q in ("what's the date today", "aaj kya date hai", "what time is it", "kitne baje hain"):
        d = FakeDesktop()
        d.session = Session(d.send, NoAsr(), ChatPlanner(), talker=FakeTalker(),
                            router=FixedRouter("clock"))
        await run(d, q)
        assert d.done[-1].route == "clock", q
        assert d.done[-1].text.startswith("It's") and "2026" in d.done[-1].text, q


class OpenUrlPlanner:
    async def next_action(self, ctx):
        return Action(tool=Tool.OPEN_URL, args={"url": "https://example.com"})


async def test_live_info_opens_a_search_and_speculative_plan_never_runs():
    d = FakeDesktop()
    d.session = Session(d.send, NoAsr(), OpenUrlPlanner(), router=FixedRouter("live"))
    await run(d, "will it rain tomorrow")
    assert [a.args["url"] for a in d.actions] == [
        "https://www.google.com/search?q=will+it+rain+tomorrow"]
    assert d.done[-1].route == "live" and d.done[-1].text == ""


def test_vote_majority_and_tie_break():
    assert _vote({"knn:a": "chat", "knn:b": "chat", "llm": "task"}) == "chat"
    assert _vote({"knn:a": "chat", "knn:b": "live", "llm": "live"}) == "live"
    assert _vote({"knn:a": "chat", "llm": "task"}) == "task"  # tie: the LLM decides
    assert _vote({}) == "task"  # nothing answered: the planner can do or say anything


class SlowRouter:
    async def route(self, text):
        await asyncio.sleep(5)


async def test_a_stuck_router_falls_back_to_the_planner():
    d = FakeDesktop()
    planner = ChatPlanner()
    d.session = Session(d.send, NoAsr(), planner, router=SlowRouter(), route_timeout=0.05)
    await run(d, "anything")
    assert d.done[-1].text == "answer to anything"


async def test_kill_switch_stops_silently_but_spoken_stop_confirms():
    from kartam_server.protocol import Cancel, Say, State, Status

    for quiet, expect_words in ((True, False), (False, True)):
        sent = []

        async def send(msg, sent=sent):
            sent.append(msg)

        s = Session(send, NoAsr(), NullPlanner(), action_timeout=5, confirm_timeout=5)
        s.task = asyncio.create_task(asyncio.sleep(10))  # something running
        await s.on_message(Cancel(quiet=quiet))
        assert any(isinstance(m, Say) for m in sent) is expect_words
        assert isinstance(sent[-1], Status) and sent[-1].state == State.IDLE


async def test_the_users_languages_reach_speech_recognition():
    from kartam_server.protocol import AudioEnd, AudioStart, Hello, Prefs

    heard_with = []

    class RecordingAsr:
        async def transcribe(self, audio, codec, sample_rate, languages=None):
            heard_with.append(languages)
            return "pause"

    async def send(msg):
        pass

    s = Session(send, RecordingAsr(), NullPlanner())

    async def speak():
        await s.on_message(AudioStart(codec="pcm16"))
        s.on_audio(b"\0\0" * 160)
        await s.on_message(AudioEnd())
        if s.task:
            await s.task

    await s.on_message(Hello(client_version="t", capabilities=["local_routing"],
                             speech_languages=["ta"], reply_language="en"))
    await speak()
    await s.on_message(Prefs(speech_languages=["bn"], reply_language="hi"))
    await speak()
    await s.on_message(Prefs(vision=True))  # fields not given stay as they were
    assert heard_with == [["ta"], ["bn"]]
    assert s.lang == "hi" and s.speech_languages == ["bn"] and s.vision


class StepsPlanner:
    """Gives several steps per call, like the real planner can, and records what it saw."""

    def __init__(self, *calls):
        self.calls = list(calls)
        self.seen: list = []

    async def next_actions(self, ctx):
        self.seen.append([(s.action.tool, s.ok, s.reply) for s in ctx.history])
        return self.calls.pop(0)

    async def next_action(self, ctx):
        return (await self.next_actions(ctx))[0]


def _a(tool, **args):
    return Action(tool=tool, args=args)


async def test_several_steps_from_one_planner_call():
    d = FakeDesktop()
    planner = StepsPlanner([_a(Tool.OPEN_APP, name="notepad"), _a(Tool.TYPE_TEXT, text="hi"),
                            _a(Tool.DONE, say="")])
    d.session = Session(d.send, NoAsr(), planner, action_timeout=1)
    await run(d, "make a note that says hi")
    assert [a.tool for a in d.actions] == [Tool.OPEN_APP, Tool.TYPE_TEXT]
    assert d.done[-1].ok and len(planner.seen) == 1  # one call did it all


async def test_a_failed_step_goes_back_to_the_planner():
    d = FakeDesktop(ok=False)
    planner = StepsPlanner([_a(Tool.OPEN_APP, name="x"), _a(Tool.TYPE_TEXT, text="never")],
                           [_a(Tool.DONE, say="Couldn't", ok=False)])
    d.session = Session(d.send, NoAsr(), planner, action_timeout=1)
    await run(d, "x kholo aur likho")
    assert [a.tool for a in d.actions] == [Tool.OPEN_APP]
    assert planner.seen[1] == [(Tool.OPEN_APP, False, None)]


async def test_a_numbered_click_after_another_step_waits_for_a_fresh_list():
    d = FakeDesktop()
    planner = StepsPlanner([_a(Tool.PRESS_KEYS, keys=["ctrl", "l"]),
                            _a(Tool.CLICK, target={"element": 3})],
                           [_a(Tool.DONE, say="")])
    d.session = Session(d.send, NoAsr(), planner, action_timeout=1)
    await run(d, "go")
    assert [a.tool for a in d.actions] == [Tool.PRESS_KEYS]
    assert len(planner.seen) == 2


async def test_the_planner_sees_the_users_answer():
    d = FakeDesktop(reply="Outlook")
    planner = StepsPlanner([_a(Tool.ASK_USER, question="Which app?", kind="choice")],
                           [_a(Tool.DONE, say="")])
    d.session = Session(d.send, NoAsr(), planner, action_timeout=1, confirm_timeout=1)
    await run(d, "email Ramesh")
    assert planner.seen[1] == [(Tool.ASK_USER, True, "Outlook")]


async def test_a_finished_task_stays_silent_even_if_the_model_says_so():
    d = FakeDesktop()
    planner = StepsPlanner([_a(Tool.OPEN_APP, name="notepad"),
                            _a(Tool.DONE, say="Maine Notepad mein shopping list bana di")])
    d.session = Session(d.send, NoAsr(), planner, action_timeout=1)
    await run(d, "make a shopping list")
    assert d.done[-1].ok and d.done[-1].text == ""


async def test_an_answer_the_user_asked_for_is_spoken():
    d = FakeDesktop()
    planner = StepsPlanner([_a(Tool.READ_SCREEN, scope="window"),
                            _a(Tool.DONE, say="The train leaves at 6:40")])
    d.session = Session(d.send, NoAsr(), planner, action_timeout=1)
    await run(d, "when does the train leave")
    assert d.done[-1].text == "The train leaves at 6:40"


def test_only_reports_of_a_finished_action_are_kept_quiet():
    from kartam_server.session import _is_confirmation

    for quiet in ["Done!", "Opened Notepad", "I have opened Notepad for you",
                  "Maine Notepad mein shopping list bana di", "मैंने नोटपैड खोल दिया", "हो गया"]:
        assert _is_confirmation(quiet), quiet
    for answer in ["Okay, your train leaves at 6:40", "Sure, it is sunny in Pune today",
                   "Which file should I open?", "The bill is ४५० rupees, already paid",
                   "I found it: the meeting moved to Friday afternoon, and Priya will send the "
                   "notes after it", ""]:
        assert not _is_confirmation(answer), answer


class CrashingPlanner:
    async def next_action(self, ctx):
        raise httpx.ConnectError("every model is down")


async def test_a_command_always_ends_even_when_every_model_is_down():
    d = FakeDesktop()
    d.session = Session(d.send, NoAsr(), CrashingPlanner(), action_timeout=1)
    await run(d, "make a shopping list")
    assert d.done and not d.done[-1].ok and d.done[-1].text


async def test_a_target_that_is_not_an_object_does_not_crash():
    d = FakeDesktop(ok=False)
    planner = StepsPlanner([_a(Tool.LOOK), _a(Tool.CLICK, target="the OK button")],
                           [_a(Tool.DONE, say="", ok=False)])
    d.session = Session(d.send, NoAsr(), planner, action_timeout=1)
    await run(d, "press ok")
    assert d.done[-1].text  # a failure is spoken, not a crash


class NotFoundDesktop(FakeDesktop):
    """Every action fails the way a click on something missing does."""

    async def send(self, msg):
        if isinstance(msg, ActionMsg):
            self.actions.append(msg.action)
            ans = Observation(action_id=msg.action_id, ok=False, error="not_found")
            asyncio.get_running_loop().call_soon(
                lambda: asyncio.ensure_future(self.session.on_message(ans)))
        elif isinstance(msg, Done):
            self.done.append(msg)


async def test_device_codes_are_spoken_as_sentences():
    d = NotFoundDesktop()
    d.session = Session(d.send, NoAsr(), NullPlanner(), action_timeout=1)
    await run(d, "click the OK button")
    assert d.done[-1].text == "I couldn't find that on the screen."


async def test_the_planner_hears_why_it_cannot_look():
    errors = []

    class Recording(StepsPlanner):
        async def next_actions(self, ctx):
            errors.extend(s.error for s in ctx.history)
            return await super().next_actions(ctx)

    d = NotFoundDesktop()
    planner = Recording([_a(Tool.CLICK, target={"description": "the gear icon"})],
                        [_a(Tool.DONE, say="", ok=False)])
    d.session = Session(d.send, NoAsr(), planner, action_timeout=1)  # vision off
    await run(d, "settings wala icon dabao")
    assert errors == ["not_found (looking at the screen is switched off by the user)"]
    assert Tool.CAPTURE not in [a.tool for a in d.actions]
