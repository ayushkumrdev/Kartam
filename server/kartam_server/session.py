"""One user session: listens, routes each command down the cheapest route, runs the actions.

Route order: command matcher → saved plan → planner. Every action passes the safety check,
and every action waits for the desktop's observation before the next one runs.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
import uuid
from collections.abc import Awaitable, Callable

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

log = structlog.get_logger()
Send = Callable[[object], Awaitable[None]]


class TaskFailed(Exception):
    pass


class Session:
    def __init__(self, send: Send, asr: AsrEngine, planner: Planner, *,
                 action_timeout: float = 10.0, confirm_timeout: float = 20.0,
                 max_planner_steps: int = 15, summarizer: Summarizer | None = None):
        self.send = send
        self.summarizer = summarizer or RawText()
        self.asr = asr
        self.planner = planner
        self.action_timeout = action_timeout
        self.confirm_timeout = confirm_timeout
        self.max_planner_steps = max_planner_steps

        self.lang = "hi"
        self.local_routing = False  # the desktop routes its own transcripts
        self.task: asyncio.Task | None = None
        self.pending: dict[str, asyncio.Future] = {}
        self.audio = bytearray()
        self.audio_fmt: AudioStart | None = None
        self.last_said: str | None = None
        self.screen: ScreenSummary | None = None
        self.asking_id: str | None = None  # set while a question waits for a spoken answer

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
            case Cancel():
                await self.stop()

    def on_audio(self, chunk: bytes) -> None:
        if self.audio_fmt is not None:
            self.audio.extend(chunk)

    async def _on_audio_end(self) -> None:
        fmt, audio = self.audio_fmt, bytes(self.audio)
        self.audio_fmt = None
        self.audio.clear()
        if fmt is None or not audio:
            return
        await self.send(Status(state=State.THINKING))
        try:
            text = await self.asr.transcribe(audio, fmt.codec, fmt.sample_rate)
        except Exception as e:  # noqa: BLE001 — any ASR failure is reported, never fatal
            log.warning("asr_failed", error=str(e))
            await self.send(Status(state=State.ERROR, text="Couldn't hear that"))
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

    async def stop(self) -> None:
        was_running = await self._cancel_task()
        if was_running:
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
        route = plan.route if plan else "planner"
        log.info("command", text=text, intent=m.intent if m else None, route=route)
        try:
            if plan:
                said = None
                for action in plan.actions:
                    obs = await self._do(action)
                    said = (obs.data or {}).get("summary") or said
                said = said or next((a.say for a in reversed(plan.actions) if a.say), None)
                await self._finish(True, said or phrase("done", self.lang), route)
            else:
                await self._plan_loop(text)
        except safety.Blocked as e:
            await self._finish(False, str(e), route)
        except TaskFailed as e:
            await self._finish(False, str(e) or phrase("failed", self.lang), route)
        finally:
            log.info("command_done", route=route, ms=round((time.perf_counter() - t0) * 1000))

    async def _plan_loop(self, text: str) -> None:
        ctx = PlannerContext(command=text, reply_language=self.lang, screen=self.screen)
        for _ in range(self.max_planner_steps):
            await self.send(Status(state=State.THINKING))
            action = await self.planner.next_action(ctx)
            if action.tool == Tool.DONE:
                ok = action.args.get("ok", True)
                await self._finish(bool(ok), action.args.get("say") or action.say
                                   or phrase("done", self.lang), "planner")
                return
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
        action = safety.check(action)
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

    async def _finish(self, ok: bool, text: str, route: str) -> None:
        self.last_said = text
        await self.send(Done(ok=ok, text=text, route=route))
        await self.send(Status(state=State.DONE if ok else State.ERROR, text=text))


def _describe(action: Action) -> str:
    t = action.args.get("target") or {}
    return f"{action.tool.value} {t.get('name') or t.get('name_contains') or ''}".strip()
