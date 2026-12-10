
"""One user session: listens, routes each command down the cheapest route, runs the actions.

Route order: command matcher → saved plan → planner. Every action passes the safety check,
and every action waits for the desktop's observation before the next one runs.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
import uuid
from collections import deque
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from urllib.parse import quote_plus

import structlog

from . import plans, safety
from .asr import AsrEngine
from .lexicon import phrase
from .matcher import match
from .planner import Planner, PlannerContext, Step
from .protocol import (
    LOCAL_ROUTING,
    Action,
    ActionMsg,
    AudioEnd,
    AudioStart,
    Cancel,
    Done,
    Heard,
    Hello,
    Observation,
    Say,
    ScreenSummary,
    State,
    Status,
    Tool,
    Transcript,
    UserReply,
)
from .readout import RawText, Summarizer
from .router import FixedRouter, Router
from .talker import NoTalker, Talker

log = structlog.get_logger()
IST = timezone(timedelta(hours=5, minutes=30))
Send = Callable[[object], Awaitable[None]]


class TaskFailed(Exception):
    pass


class Session:
    def __init__(self, send: Send, asr: AsrEngine, planner: Planner, *,
                 action_timeout: float = 10.0, confirm_timeout: float = 20.0,
                 max_planner_steps: int = 15, summarizer: Summarizer | None = None,
                 talker: Talker | None = None, router: Router | None = None,
                 route_timeout: float = 3.0, speculate: bool = True):
        self.send = send
        self.talker = talker or NoTalker()
        self.router = router or FixedRouter()
        self.route_timeout = route_timeout
        self.speculate = speculate  # start the planner's first step while routing
        self.summarizer = summarizer or RawText()
        self.asr = asr
        self.planner = planner
        self.action_timeout = action_timeout
        self.confirm_timeout = confirm_timeout
        self.max_planner_steps = max_planner_steps

        self.lang = "en"
        self.local_routing = False  # the desktop routes its own transcripts
        self.task: asyncio.Task | None = None
        self.pending: dict[str, asyncio.Future] = {}
        self.audio = bytearray()
        self.audio_fmt: AudioStart | None = None
        self.last_said: str | None = None
        self.screen: ScreenSummary | None = None
        self.asking_id: str | None = None  # set while a question waits for a spoken answer
        # The last few exchanges, so follow-ups ("aur uska?", "why?") make sense.
        self.conversation: deque[tuple[str, str]] = deque(maxlen=6)

    # ── Incoming ────────────────────────────────────────────────────────────────────────────

    async def on_message(self, msg) -> None:
        match msg:
            case Hello():
                self.lang = msg.reply_language
                self.local_routing = LOCAL_ROUTING in msg.capabilities
                await self.send(Status(state=State.IDLE))
            case AudioStart():
                self.audio.clear()
                self.audio_fmt = msg
                await self.send(Status(state=State.LISTENING))
            case AudioEnd():
                await self._on_audio_end()
            case Transcript():
                await self.on_command(msg.text)
            case Observation() | UserReply():
                fut = self.pending.pop(msg.action_id, None)
                if fut and not fut.done():
                    fut.set_result(msg)
            case Cancel(quiet=quiet):
                await self.stop(quiet=quiet)

    def on_audio(self, chunk: bytes) -> None:
        if self.audio_fmt is not None:
            self.audio.extend(chunk)

    async def _on_audio_end(self) -> None:
        fmt, audio = self.audio_fmt, bytes(self.audio)
        self.audio_fmt = None
        self.audio.clear()
        if fmt is None or not audio:
            await self.send(Status(state=State.IDLE))  # never leave the overlay on "Listening"
            return
        await self.send(Status(state=State.THINKING))
        try:
            text = await self.asr.transcribe(audio, fmt.codec, fmt.sample_rate)
        except Exception as e:  # noqa: BLE001 — any ASR failure is reported, never fatal
            log.warning("asr_failed", error=str(e))
            await self.send(Status(state=State.ERROR, text="Couldn't hear that"))
            return
        if not text.strip():  # silence, or nothing the recogniser could make out
            await self.send(Status(state=State.IDLE))
            return
        await self.send(Heard(text=text, final=True))
        if self.local_routing and not self.asking_id:
            # The desktop decides: it acts on its own, or sends the text back for the planner.
            return
        await self.on_command(text)

    # ── Commands ────────────────────────────────────────────────────────────────────────────

    async def on_command(self, text: str) -> None:
        m = match(text)
        # While Kartam is waiting for an answer, what the user says IS the answer,
        # unless it is "stop".
        if self.asking_id and not (m and m.intent == "stop"):
            fut = self.pending.get(self.asking_id)
            if fut and not fut.done():
                fut.set_result(UserReply(action_id=self.asking_id, text=text))
                return
        if m and m.intent in plans.CONTROL_INTENTS:
            await self._control(m.intent)
            return
        # A new command replaces whatever was running.
        await self._cancel_task()
        self.task = asyncio.create_task(self._run(text, m))

    async def _control(self, intent: str) -> None:
        if intent == "stop":
            await self.stop()
        elif intent == "repeat" and self.last_said:
            await self.send(Say(text=self.last_said))
        elif intent == "slower":
            await self.send(Say(text=self.last_said or "", clip="rate_slower"))

    async def stop(self, quiet: bool = False) -> None:
        was_running = await self._cancel_task()
        if was_running and not quiet:
            await self._say(phrase("stopped", self.lang))
        await self.send(Status(state=State.IDLE))

    async def _cancel_task(self) -> bool:
        task, self.task = self.task, None
        for fut in self.pending.values():
            fut.cancel()
        self.pending.clear()
        if task and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            return True
        return False

    async def _run(self, text: str, m) -> None:
        t0 = time.perf_counter()
        plan = plans.build(m, self.lang) if m else None
        route = plan.route if plan else "router"  # the router picks the real route
        log.info("command", text=text, intent=m.intent if m else None, route=route)
        try:
            if not plan:
                route = await self._understand(text)
            else:
                summary = None
                for action in plan.actions:
                    obs = await self._do(action)
                    summary = (obs.data or {}).get("summary") or summary
                # A finished task is silent: the user hears only what they asked to hear.
                shown = next((a.say for a in reversed(plan.actions) if a.say), None)
                await self._finish(True, summary or "", route, shown=shown)
        except safety.Blocked as e:
            await self._finish(False, str(e), route)
        except TaskFailed as e:
            await self._finish(False, str(e) or phrase("failed", self.lang), route)
        finally:
            log.info("command_done", route=route, ms=round((time.perf_counter() - t0) * 1000))

    def _planner_context(self, text: str) -> PlannerContext:
        return PlannerContext(command=text, reply_language=self.lang, screen=self.screen,
                              conversation=list(self.conversation), now=_now())

    async def _understand(self, text: str) -> str:
        """Route by the model ensemble. The talker and the planner's first step start at the
        same time as the router (speculation: neither has side effects until chosen), so
        routing adds no waiting. Returns the route taken."""
        await self.send(Status(state=State.THINKING))
        ctx = self._planner_context(text)
        talk = asyncio.create_task(
            self.talker.respond(text, list(self.conversation), _now(), self.lang))
        first = (asyncio.create_task(self.planner.next_action(ctx))
                 if self.speculate else None)
        try:
            try:
                intent = (await asyncio.wait_for(self.router.route(text),
                                                 self.route_timeout)).intent
            except TimeoutError:
                log.warning("route_timeout", text=text)
                intent = "task"  # the planner can do or say anything
            if intent == "chat":
                said = await talk
                if said is not None:
                    await self._finish(True, said, "chat", follow_up=True)
                    self.conversation.append((text, said))
                    return "chat"
                intent = "task"  # no chat model, or it failed: the planner can answer too
            if intent == "dismiss":
                await self._finish(True, "", "dismiss")
                return "dismiss"
            if intent == "clock":
                said = _clock_answer()
                await self._finish(True, said, "clock", follow_up=True)
                self.conversation.append((text, said))
                return "clock"
            if intent == "live":
                # Weather, news, scores, prices change: show the live answer, never guess.
                url = f"https://www.google.com/search?q={quote_plus(text)}"
                await self._do(Action(tool=Tool.OPEN_URL, args={"url": url}))
                await self._finish(True, "", "live", shown=phrase("live", self.lang))
                return "live"
            await self._plan_loop(text, ctx, first)
            return "planner"
        finally:
            for t in (talk, first):
                if t is None:
                    continue
                if not t.done():
                    t.cancel()
                elif not t.cancelled() and t.exception():  # read it, so it isn't logged
                    log.info("speculation_unused_failed", error=str(t.exception())[:200])

    async def _plan_loop(self, text: str, ctx: PlannerContext | None = None,
                         first: asyncio.Task | None = None) -> None:
        ctx = ctx or self._planner_context(text)
        for _ in range(self.max_planner_steps):
            await self.send(Status(state=State.THINKING))
            if first is not None:
                action, first = await first, None
            else:
                action = await self.planner.next_action(ctx)
            if action.tool == Tool.DONE:
                ok = action.args.get("ok", True)
                # Success says nothing unless the planner has an answer the user asked for.
                said = action.args.get("say") or action.say
                said = said or ("" if ok else phrase("failed", self.lang))
                # An answer with no computer step is conversation: the desktop listens again
                # after speaking it, so the user can just carry on talking.
                chat = not ctx.history and bool(ok)
                await self._finish(bool(ok), said, "chat" if chat else "planner",
                                   follow_up=chat)
                self.conversation.append((text, said))
                return
            recent = [s.action for s in ctx.history[-2:]]
            if len(recent) == 2 and all(a.tool == action.tool and a.args == action.args
                                        for a in recent):
                break  # the same step a third time: the planner is stuck, stop now
            step = Step(action)
            try:
                obs = await self._do(action)
                step.ok = True
                if summary := (obs.data or {}).get("summary"):
                    await self._say(summary)
            except TaskFailed as e:
                step.ok, step.error = False, str(e)
            ctx.history.append(step)
            ctx.screen = self.screen
        raise TaskFailed(phrase("failed", self.lang))

    # ── Actions ─────────────────────────────────────────────────────────────────────────────

    async def _do(self, action: Action) -> Observation:
        action = safety.check(action, self.screen.text if self.screen else None)
        if action.needs_confirmation and not await self._confirm(action):
            raise TaskFailed(phrase("cancelled", self.lang))
        if action.tool == Tool.ASK_USER:
            reply = await self._ask(action.args.get("question", ""), action.args.get("kind"))
            return Observation(action_id="", ok=True, data={"reply": reply})
        await self.send(Status(state=State.ACTING, text=action.say))
        obs = await self._roundtrip(action, self.action_timeout)
        if not isinstance(obs, Observation):
            raise TaskFailed()
        if obs.screen:
            self.screen = obs.screen
        if not obs.ok:
            raise TaskFailed(obs.error or "")
        if action.tool == Tool.READ_SCREEN and obs.data and obs.data.get("text"):
            # Spoken as the command's result (see _run), not as raw accessibility text.
            await self.send(Status(state=State.THINKING))
            obs.data["summary"] = await self.summarizer.summarize(obs.data["text"], self.lang)
        return obs

    async def _confirm(self, action: Action) -> bool:
        what = action.say or _describe(action)
        reply = await self._ask(phrase("confirm", self.lang, what=what), "confirm")
        return safety.is_yes(reply)

    async def _ask(self, question: str, kind: str | None) -> str:
        await self.send(Status(state=State.WAITING_FOR_USER, text=question))
        self.last_said = question
        ask = Action(tool=Tool.ASK_USER, args={"question": question, "kind": kind or "free"},
                     say=question)
        reply = await self._roundtrip(ask, self.confirm_timeout)
        return reply.text if isinstance(reply, UserReply) else ""

    async def _roundtrip(self, action: Action, timeout: float):
        action_id = uuid.uuid4().hex[:12]
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self.pending[action_id] = fut
        if action.tool == Tool.ASK_USER:
            self.asking_id = action_id
        await self.send(ActionMsg(action_id=action_id, action=action))
        try:
            return await asyncio.wait_for(fut, timeout)
        except TimeoutError as e:
            raise TaskFailed(phrase("failed", self.lang)) from e
        finally:
            self.pending.pop(action_id, None)
            if self.asking_id == action_id:
                self.asking_id = None

    async def _say(self, text: str) -> None:
        self.last_said = text
        await self.send(Say(text=text))

    async def _finish(self, ok: bool, text: str, route: str, follow_up: bool = False,
                      shown: str | None = None) -> None:
        """End a command. `text` is spoken (empty: silent); `shown` only appears on the pill."""
        if text:
            self.last_said = text
        await self.send(Done(ok=ok, text=text, route=route, follow_up=follow_up and bool(text)))
        await self.send(Status(state=State.DONE if ok else State.ERROR, text=text or shown))


def _now() -> str:
    # The user's clock, not the server's: Kartam's users are in India.
    t = datetime.now(IST)
    return t.strftime("%A %d %B %Y, %I:%M %p IST")


def _clock_answer() -> str:
    # The answer comes from the clock, not a model: Param said "December twenty sixth" on
    # 10 December with the correct date in its prompt (2026-12-10).
    t = datetime.now(IST)
    hour = t.strftime("%I:%M %p").lstrip("0")
    return f"It's {hour} on {t.strftime('%A')}, {t.day} {t.strftime('%B %Y')}."


def _describe(action: Action) -> str:
    t = action.args.get("target") or {}
    return f"{action.tool.value} {t.get('name') or t.get('name_contains') or ''}".strip()
