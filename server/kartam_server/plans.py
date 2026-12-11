"""Turns a matched command into a fixed list of actions. No model involved.

Rule of thumb: a link, a shortcut or an app command beats a click, because it never misses.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import quote_plus

from .lexicon import LANGUAGES, find_app, parse_number, phrase
from .matcher import Match
from .protocol import Action, Target, Tool

# Intents the session handles itself (no desktop action).
CONTROL_INTENTS = frozenset({"stop", "repeat", "slower"})

# Windows volume keys move the level by 2 points per press.
VOLUME_STEP = 2

_URLISH = re.compile(r"^[\w\-]+(\.[\w\-]+)+(/\S*)?$")


@dataclass
class Plan:
    actions: list[Action]
    route: str = "matcher"


def keys(*k: str, repeat: int = 1, say: str | None = None) -> Action:
    return Action(tool=Tool.PRESS_KEYS, args={"keys": list(k), "repeat": repeat}, say=say)


def build(m: Match, lang: str = "hi") -> Plan | None:
    """Return the plan for a matched command, or None if it needs the planner."""
    s = m.slots
    match m.intent:
        case "media_play_pause":
            return Plan([keys("media_play_pause")])
        case "media_next":
            return Plan([keys("media_next_track")])
        case "media_prev":
            return Plan([keys("media_prev_track")])
        case "volume_up" | "volume_down":
            pct = parse_number(s.get("n"), default=10)
            presses = max(1, min(50, round(pct / VOLUME_STEP)))
            key = "volume_up" if m.intent == "volume_up" else "volume_down"
            return Plan([keys(key, repeat=presses)])
        case "set_volume":
            level = parse_number(s.get("n"), default=-1)
            if not 0 <= level <= 100:
                return None  # not a level the speaker has: let the planner ask
            return Plan([Action(tool=Tool.SET_VOLUME, args={"level": level})])
        case "mute":
            return Plan([keys("volume_mute")])
        case "undo":
            return Plan([keys("ctrl", "z")])
        case "new_tab":
            return Plan([keys("ctrl", "t")])
        case "close_tab":
            return Plan([keys("ctrl", "w")])
        case "close_window":
            return Plan([keys("alt", "f4")])
        case "minimize":
            return Plan([keys("win", "down")])
        case "maximize":
            return Plan([keys("win", "up")])
        case "show_desktop":
            return Plan([keys("win", "d")])
        case "go_back":
            return Plan([keys("alt", "left")])
        case "go_forward":
            return Plan([keys("alt", "right")])
        case "refresh":
            return Plan([keys("f5")])
        case "scroll":
            direction = {"upar": "up", "ऊपर": "up", "neeche": "down", "niche": "down",
                         "नीचे": "down"}.get(s.get("dir", "down"), s.get("dir", "down"))
            amount = parse_number(s.get("n"), default=5)
            return Plan([Action(tool=Tool.SCROLL, args={"direction": direction,
                                                         "amount": amount})])
        case "read_screen":
            return Plan([Action(tool=Tool.READ_SCREEN, args={"scope": "window"})])
        case "translate":
            to = LANGUAGES.get(s.get("lang", ""), "hi")
            scope = "window" if s.get("what") in ("this page", "the page") else "selection"
            return Plan([Action(tool=Tool.READ_SCREEN, args={"scope": scope,
                                                              "translate_to": to})])
        case "open_app":
            return _open(s["app"], lang)
        case "focus_app":
            app = find_app(s["app"])
            name = app.key if app else s["app"]
            return Plan([Action(tool=Tool.FOCUS_APP, args={"name": name})])
        case "play_youtube":
            q = s["q"]
            url = f"https://www.youtube.com/results?search_query={quote_plus(q)}"
            first_video = Target(automation_id="video-title", role="hyperlink", index=0,
                                 description="first video in the search results")
            return Plan(
                [
                    Action(tool=Tool.OPEN_URL, args={"url": url}),
                    Action(tool=Tool.WAIT_FOR, args={"target": first_video.model_dump(),
                                                     "timeout_ms": 6000}),
                    Action(tool=Tool.CLICK, args={"target": first_video.model_dump()},
                           say=phrase("playing", lang, q=q)),
                ],
                route="saved_plan",
            )
        case "search":
            q = s["q"]
            url = f"https://www.google.com/search?q={quote_plus(q)}"
            return Plan([Action(tool=Tool.OPEN_URL, args={"url": url},
                                say=phrase("searching", lang, q=q))])
        case "type_text":
            return Plan([Action(tool=Tool.TYPE_TEXT, args={"text": s["t"]})])
        case "click":
            return Plan([Action(tool=Tool.CLICK,
                                args={"target": Target(name_contains=s["target"],
                                                       description=s["target"]).model_dump(
                                                           exclude_none=True)})])
    return None


def _open(spoken: str, lang: str) -> Plan:
    app = find_app(spoken)
    if app and app.url:
        return Plan([Action(tool=Tool.OPEN_URL, args={"url": app.url},
                            say=phrase("opening", lang, app=app.display))])
    if app:
        return Plan([Action(tool=Tool.OPEN_APP, args={"name": app.launch or app.key},
                            say=phrase("opening", lang, app=app.display))])
    if _URLISH.match(spoken):
        url = spoken if spoken.startswith("http") else f"https://{spoken}"
        return Plan([Action(tool=Tool.OPEN_URL, args={"url": url})])
    # Unknown app: the desktop searches the Start menu for it.
    return Plan([Action(tool=Tool.OPEN_APP, args={"name": spoken},
                        say=phrase("opening", lang, app=spoken))])
