"""Wire protocol between the desktop app and the gateway.

One WebSocket per session. Text frames carry the JSON messages below, tagged by ``type``.
Binary frames carry Opus audio between ``audio_start`` and ``audio_end``.
The Rust side mirrors these types in ``desktop/src-tauri/src/protocol.rs``; keep them in step.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, TypeAdapter

PROTOCOL_VERSION = 1

LOCAL_ROUTING = "local_routing"


# ── Tools: the only actions the desktop will ever perform ──────────────────────────────────


class Tool(StrEnum):
    OPEN_APP = "open_app"  # args: {name}
    FOCUS_APP = "focus_app"  # args: {name}
    OPEN_URL = "open_url"  # args: {url}
    PRESS_KEYS = "press_keys"  # args: {keys: ["ctrl","t"]} pressed together
    CLICK = "click"  # args: {target: Target}
    TYPE_TEXT = "type_text"  # args: {text}
    SCROLL = "scroll"  # args: {direction: up|down|left|right, amount: int}
    DRAG = "drag"  # args: {from: Target, to: Target}
    READ_SCREEN = "read_screen"  # args: {scope: window|focused|selection}
    WAIT_FOR = "wait_for"  # args: {target: Target, timeout_ms}
    LOOK = "look"  # args: {}: wait a moment, then report what is on screen (numbered)
    SET_VOLUME = "set_volume"  # args: {level: 0-100}, exact, through Windows Core Audio
    # args: {}: picture of the foreground window -> data {image: base64 PNG, width, height}.
    # Server-only (the vision fallback), never chosen by the planner; the desktop refuses it
    # unless the user switched vision on.
    CAPTURE = "capture"
    ASK_USER = "ask_user"  # args: {question, kind: confirm|choice|free}
    DONE = "done"  # args: {say}


# Actions that cannot be undone. They always need a spoken "yes" first.
IRREVERSIBLE_HINTS = ("send", "delete", "submit", "pay", "buy", "purchase", "remove", "post")


class Target(BaseModel):
    """How the desktop finds a control. Checked in order: automation_id, name, then vision."""

    name: str | None = None  # accessible name, case-insensitive match
    name_contains: str | None = None
    role: str | None = None  # UIA control type: button, hyperlink, edit, tab, menuitem ...
    automation_id: str | None = None  # Chromium exposes HTML ids here (e.g. "video-title")
    index: int = 0  # nth match in reading order
    description: str | None = None  # free text for the vision model if the tree has no match
    element: int | None = None  # number from the last "Things on screen" list (1-based)
    # Where the vision model saw it: x, y on a 0-1000 scale of the last `capture`.
    point: list[int] | None = None


class Action(BaseModel):
    tool: Tool
    args: dict[str, Any] = Field(default_factory=dict)
    say: str | None = None  # short spoken line while/after acting
    needs_confirmation: bool = False

    def target(self) -> dict[str, Any]:
        """args["target"] as a dict; {} when absent or when a model wrote something else."""
        t = self.args.get("target")
        return t if isinstance(t, dict) else {}


# ── Client → server ─────────────────────────────────────────────────────────────────────────


class Hello(BaseModel):
    type: Literal["hello"] = "hello"
    protocol: int = PROTOCOL_VERSION
    client_version: str
    os: str = "windows"
    reply_language: str = "en"  # language Kartam speaks back in
    # "local_routing": the desktop runs the matcher and saved plans itself. After speech
    # recognition the server only sends `heard` (final); the desktop either acts on it or
    # sends the text back as a `transcript` for the planner.
    capabilities: list[str] = Field(default_factory=list)
    # Languages the user speaks, theirs first ("hi", "ta", ...); English is always heard too.
    speech_languages: list[str] = Field(default_factory=list)
    vision: bool = False  # the user allows a picture of the window when the list has no match


class Prefs(BaseModel):
    """The user changed a setting in the main window. Only the fields given change."""

    type: Literal["prefs"] = "prefs"
    reply_language: str | None = None
    speech_languages: list[str] | None = None
    vision: bool | None = None


class AudioStart(BaseModel):
    type: Literal["audio_start"] = "audio_start"
    codec: Literal["opus", "pcm16"] = "opus"
    sample_rate: int = 16_000


class AudioEnd(BaseModel):
    type: Literal["audio_end"] = "audio_end"


class Transcript(BaseModel):
    """Text command. Used in dev, by the typed-command box, and by tests."""

    type: Literal["transcript"] = "transcript"
    text: str


class ScreenSummary(BaseModel):
    app: str | None = None  # process name, e.g. "chrome.exe"
    title: str | None = None  # window title
    url: str | None = None  # for browsers, when known
    text: str | None = None  # short accessibility-tree summary


class Observation(BaseModel):
    type: Literal["observation"] = "observation"
    action_id: str
    ok: bool
    error: str | None = None
    screen: ScreenSummary | None = None
    data: dict[str, Any] | None = None  # e.g. read_screen text


class UserReply(BaseModel):
    """Answer to an ask_user question (already transcribed)."""

    type: Literal["user_reply"] = "user_reply"
    action_id: str
    text: str


class Cancel(BaseModel):
    type: Literal["cancel"] = "cancel"
    quiet: bool = False  # the kill switch: stop without saying anything


ClientMessage = Annotated[
    Hello | Prefs | AudioStart | AudioEnd | Transcript | Observation | UserReply | Cancel,
    Field(discriminator="type"),
]
client_message = TypeAdapter(ClientMessage)


# ── Server → client ─────────────────────────────────────────────────────────────────────────


class State(StrEnum):
    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    ACTING = "acting"
    WAITING_FOR_USER = "waiting_for_user"
    DONE = "done"
    ERROR = "error"


class Status(BaseModel):
    type: Literal["status"] = "status"
    state: State
    text: str | None = None  # shown in the overlay


class Heard(BaseModel):
    type: Literal["heard"] = "heard"
    text: str
    final: bool


class ActionMsg(BaseModel):
    type: Literal["action"] = "action"
    action_id: str
    action: Action


class Say(BaseModel):
    type: Literal["say"] = "say"
    text: str
    clip: str | None = None  # id of a pre-recorded clip / earcon, if one fits


class Done(BaseModel):
    type: Literal["done"] = "done"
    ok: bool
    text: str
    route: str  # matcher | saved_plan | planner | chat — for metrics
    follow_up: bool = False  # a conversational answer: listen again once it has been spoken


ServerMessage = Status | Heard | ActionMsg | Say | Done
