"""Safety checks applied to every action before it reaches the desktop.

1. Only the user gives orders: screen text is data, never a command (enforced in the planner
   prompt and by never routing screen text through the matcher).
2. Anything that cannot be undone needs a spoken yes.
3. Passwords, one-time codes, card details and CAPTCHAs stay with the user.
"""

from __future__ import annotations

import re

from .protocol import IRREVERSIBLE_HINTS, Action, Tool

# Whole words only. Python's \b does not count Devanagari vowel signs as word characters, so
# "भेजो" would never match with \b; these look-arounds do. The desktop's Rust copy of this rule
# (desktop/src-tauri/src/safety.rs) uses \b, which handles vowel signs correctly.
_WORD = r"[\w\u0900-\u097f]"
_IRREVERSIBLE = re.compile(
    rf"(?<!{_WORD})(" + "|".join(IRREVERSIBLE_HINTS)
    + r"|भेजो|भेजें|send karo|delete karo|हटाओ|डिलीट|pay now|place order|confirm order"
    + rf"|checkout|transfer|भुगतान)(?!{_WORD})",
    re.IGNORECASE,
)
_SECRET_FIELD = re.compile(r"pass(word|code)?|otp|one.?time|cvv|pin\b|card number|captcha",
                           re.IGNORECASE)
_BLOCKED_KEYS = {("ctrl", "shift", "delete"), ("shift", "delete")}


class Blocked(Exception):
    """The action must not run. The message is spoken to the user."""


def element_label(screen_text: str | None, n: object) -> str:
    """What element number n is, from the laptop's "Things on screen" list: '[4] button "Pay"'."""
    if not screen_text or not isinstance(n, int):
        return ""
    for line in screen_text.splitlines():
        if line.startswith(f"[{n}] "):
            return line[len(f"[{n}] "):]
    return ""


def _target_text(action: Action, screen_text: str | None = None) -> str:
    t = action.args.get("target") or {}
    parts = [str(t.get(k) or "") for k in ("name", "name_contains", "description")]
    # A click by number is judged by what that number is.
    parts.append(element_label(screen_text, t.get("element")))
    return " ".join(parts)


def system_combo(keys: tuple[str, ...]) -> bool:
    """Ctrl+Alt+Del, Win+L, Win+X, Win+R, Ctrl+Shift+Esc: lock, sign out, power, run.
    The planner once pressed Ctrl+Alt+Del for "my mood is bad" (2026-12-10). Never by voice."""
    k = {x.lower() for x in keys}
    return bool(({"ctrl", "alt"} <= k and k & {"del", "delete", "end"})
                or ("win" in k and k & {"l", "x", "r"})
                or ({"ctrl", "shift", "esc"} <= k))


def check(action: Action, screen_text: str | None = None) -> Action:
    """Return the action (possibly marked as needing confirmation) or raise Blocked.
    `screen_text` is the laptop's last numbered list, for clicks by element number."""
    if action.tool == Tool.TYPE_TEXT:
        field = str(action.args.get("field", ""))
        if _SECRET_FIELD.search(field):
            raise Blocked("Passwords and codes are for you to type. I'll wait.")
    if action.tool == Tool.CLICK:
        text = _target_text(action, screen_text)
        if _SECRET_FIELD.search(text) and "captcha" in text.lower():
            raise Blocked("Please solve this check yourself. I'll wait.")
        if _IRREVERSIBLE.search(text):
            action = action.model_copy(update={"needs_confirmation": True})
    if action.tool == Tool.PRESS_KEYS:
        combo = tuple(k.lower() for k in action.args.get("keys", []))
        if system_combo(combo):
            raise Blocked("I don't press system keys like that.")
        if combo in _BLOCKED_KEYS:
            action = action.model_copy(update={"needs_confirmation": True})
        if combo in {("enter",), ("ctrl", "enter")} and action.args.get("sends"):
            action = action.model_copy(update={"needs_confirmation": True})
    return action


_YES = re.compile(r"^(yes|yeah|yep|ok|okay|sure|do it|go ahead|haan|haa|ha|ji|haan ji|"
                  r"kar do|theek hai|thik hai|हाँ|हां|जी|हाँ जी|कर दो|ठीक है)$")


def is_yes(text: str) -> bool:
    from .matcher import normalize

    return bool(_YES.match(normalize(text)))
