"""Command matcher: recognises common commands with rules, in under a millisecond, no GPU.

Handles English, Hindi in Devanagari and Hinglish in Roman script. Anything it does not
recognise goes to saved plans, then to the planner.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from .lexicon import FILLERS


@dataclass(frozen=True)
class Match:
    intent: str
    slots: dict[str, str] = field(default_factory=dict)
    rule: str = ""


# ── Normalisation ───────────────────────────────────────────────────────────────────────────

_PUNCT = re.compile(r"[^\w\s\u0900-\u097f%.\-:/]", re.UNICODE)  # keep Devanagari marks, urls
_SPACES = re.compile(r"\s+")
_META = set("\\.+*?()|[]{}^$")


def _esc(word: str) -> str:
    """Escape regex metacharacters only. Unlike re.escape, the result is also valid in
    Rust's regex crate, which rejects escaped spaces and letters."""
    return "".join("\\" + c if c in _META else c for c in word)


_FILLER_ALT = "|".join(_esc(f) for f in sorted(FILLERS, key=len, reverse=True))
FILLER_PATTERN = rf"^(?:(?:{_FILLER_ALT})\s+)+|(?:\s+(?:{_FILLER_ALT}))+$"
_FILLER_RE = re.compile(FILLER_PATTERN)


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFC", text).lower().replace("।", " ")
    text = text.replace("'", "").replace("\u2019", "")  # "what's" -> "whats"
    text = _PUNCT.sub(" ", text)
    text = _SPACES.sub(" ", text).strip().rstrip(".")
    prev = None
    while prev != text:  # strip fillers from both ends, repeatedly
        prev = text
        text = _FILLER_RE.sub("", text).strip()
    return text


# ── Grammar building blocks ─────────────────────────────────────────────────────────────────


def alt(*words: str) -> str:
    return "(?:" + "|".join(sorted(words, key=len, reverse=True)) + ")"


KARO = alt("karo", "kro", "kar do", "kardo", "kariye", "kijiye", "करो", "कर दो", "कीजिए", "करिए")
OPEN_HI = alt("kholo", "khol do", "khol", "kholiye", "open karo", "open kro", "open kar do",
              "chalu karo", "start karo", "खोलो", "खोल दो", "खोलिए", "ओपन करो", "चालू करो")
PLAY_HI = alt("chalao", "chala do", "lagao", "laga do", "bajao", "baja do", "play karo",
              "play kar do", "चलाओ", "चला दो", "लगाओ", "लगा दो", "बजाओ", "बजा दो", "प्ले करो")
PE = alt("pe", "par", "mein", "me", "पे", "पर", "में")
IT = alt("it", "this", "that", "the video", "the song", "the music", "video", "song", "music",
         "ise", "isko", "ye", "yeh", "gaana", "gana", "इसे", "इसको", "ये", "गाना", "वीडियो")
NUM = r"(?P<n>\d+%?|[a-zऀ-ॿ]+(?: [a-zऀ-ॿ]+)?)"

# (intent, pattern). Order matters: specific rules first. Patterns must match the whole text.
_RULES: list[tuple[str, str]] = [
    # ── Control: handled by the session, never by the desktop
    ("stop", alt("stop", "cancel", "stop it", "ruko", "ruk jao", "bas", "bas karo", "rehne do",
                 "रुको", "रुक जाओ", "बस", "बस करो", "रहने दो")),
    ("repeat", alt("repeat", "repeat that", "say again", "say that again", "phir se bolo",
                   "dobara bolo", "kya bola", "फिर से बोलो", "दोबारा बोलो", "क्या बोला")),
    ("slower", alt("slower", "speak slower", "slowly", "dheere bolo", "dhire bolo",
                   "धीरे बोलो")),
    ("undo", alt("undo", "undo that", "wapas karo", "pehle jaisa karo", "वापस करो",
                 "पहले जैसा करो")),
    # ── Media
    ("media_play_pause", alt("pause", "play", "resume", "continue")),
    ("media_play_pause", f"{alt('pause', 'play', 'resume')} {IT}"),
    ("media_play_pause", f"(?:{IT} )?{alt('roko', 'rok do', 'pause karo', 'pause kar do',
                                            'रोको', 'रोक दो', 'पॉज़ करो', 'पॉज करो')}"),
    ("media_play_pause", f"{IT} {alt('chalao', 'chala do', 'play karo', 'चलाओ', 'चला दो')}"),
    ("media_play_pause", f"{alt('phir se', 'fir se', 'फिर से')} {alt('chalao', 'चलाओ')}"),
    ("media_next", f"{alt('next', 'skip')}(?: {alt('song', 'track', 'video', 'one')})?"),
    ("media_next", f"{alt('agla', 'agle', 'अगला', 'अगले')} "
                   f"{alt('gaana', 'gana', 'song', 'video', 'गाना', 'वीडियो')}(?: {PLAY_HI})?"),
    ("media_prev", f"{alt('previous', 'last', 'back')} {alt('song', 'track', 'video')}"),
    ("media_prev", f"{alt('pichla', 'pichhla', 'पिछला')} "
                   f"{alt('gaana', 'gana', 'song', 'video', 'गाना', 'वीडियो')}(?: {PLAY_HI})?"),
    # ── Volume
    ("volume_up", rf"(?:{alt('volume up', 'turn up the volume', 'turn it up', 'louder',
                                'increase volume', 'increase the volume')})(?: by {NUM})?"),
    ("volume_up", rf"(?:volume|awaaz|aawaz|awaz|आवाज़|आवाज) (?:{NUM} )?"
                  rf"{alt('badhao', 'badha do', 'tez karo', 'up karo', 'बढ़ाओ', 'बढ़ा दो',
                          'बढाओ', 'तेज़ करो', 'तेज करो')}"),
    ("volume_down", rf"(?:{alt('volume down', 'turn down the volume', 'turn it down', 'quieter',
                                  'decrease volume', 'lower the volume', 'reduce volume')})"
                    rf"(?: by {NUM})?"),
    ("volume_down", rf"(?:volume|awaaz|aawaz|awaz|आवाज़|आवाज) (?:{NUM} )?"
                    rf"{alt('kam karo', 'ghatao', 'dheemi karo', 'down karo', 'कम करो',
                            'घटाओ', 'धीमी करो')}"),
    ("mute", alt("mute", "unmute", "mute it", "chup", "awaaz band karo", "आवाज़ बंद करो",
                 "आवाज बंद करो", "म्यूट करो", "mute karo")),
    # ── Windows and tabs
    ("new_tab", f"(?:open )?(?:a )?new tab|{alt('naya tab', 'नया टैब')}(?: {OPEN_HI})?"),
    ("close_tab", f"close (?:this |the )?tab|tab {alt('band karo', 'band kar do', 'बंद करो')}"
                  f"|टैब बंद करो"),
    ("close_window", f"close {alt('this', 'it', 'window', 'the window', 'this window', 'app',
                                  'this app')}"
                     f"|(?:{alt('ise', 'isko', 'ye', 'window', 'इसे', 'इसको', 'ये')} )?"
                     f"{alt('band karo', 'band kar do', 'बंद करो', 'बंद कर दो')}"),
    ("minimize", alt("minimize", "minimise", "minimize this", "minimize window",
                     "chhota karo", "छोटा करो")),
    ("maximize", alt("maximize", "maximise", "maximize this", "full screen", "bada karo",
                     "बड़ा करो")),
    ("show_desktop", alt("show desktop", "go to desktop", "desktop dikhao", "डेस्कटॉप दिखाओ")),
    ("go_back", alt("go back", "back", "previous page", "peeche jao", "piche jao",
                    "wapas jao", "पीछे जाओ", "वापस जाओ")),
    ("go_forward", alt("go forward", "forward", "next page", "aage jao", "आगे जाओ")),
    ("refresh", alt("refresh", "reload", "refresh the page", "reload the page",
                    "refresh karo", "रिफ्रेश करो")),
    ("scroll", r"scroll (?P<dir>up|down)(?: by " + NUM + r")?"),
    ("scroll", r"(?P<dir>upar|neeche|niche|ऊपर|नीचे) (?:scroll |स्क्रॉल )?"
               + alt("karo", "jao", "करो", "जाओ")),
    ("scroll", r"page (?P<dir>up|down)"),
    # ── Reading
    ("read_screen", alt("read this", "read it", "read this page", "read the page",
                        "read the screen", "read this out", "read it out", "read aloud",
                        "whats on the screen", "what is on the screen", "whats on my screen",
                        "what is on my screen", "padho", "ye padho", "padh ke sunao",
                        "padhkar sunao", "screen pe kya hai", "पढ़ो", "ये पढ़ो", "पढ़कर सुनाओ",
                        "स्क्रीन पर क्या है")),
    # ── Open and switch (before play/search, so "google chrome kholo" opens Chrome)
    ("focus_app", r"(?:go to|switch to) (?P<app>.+)"),
    ("focus_app", rf"(?P<app>.+?) {PE} {alt('jao', 'chalo', 'जाओ', 'चलो')}"),
    ("open_app", r"(?:open|launch|start|run) (?P<app>.+)"),
    ("open_app", rf"(?P<app>.+?) {OPEN_HI}"),
    # ── Play something (before generic search/open)
    ("play_youtube", r"play (?P<q>.+) on youtube"),
    ("play_youtube", rf"(?:youtube|यूट्यूब) {PE} (?P<q>.+?) {PLAY_HI}"),
    ("play_youtube", rf"(?P<q>.+?) (?:youtube|यूट्यूब) {PE} {PLAY_HI}"),
    ("play_youtube", r"play (?P<q>.+)"),
    ("play_youtube", rf"(?P<q>.+?) {PLAY_HI}"),
    # ── Search
    ("search", r"(?:search|google|look up)(?: for)? (?P<q>.+)"),
    ("search", rf"(?P<q>.+?) (?:{alt('search', 'google', 'सर्च', 'गूगल')} {KARO}"
               rf"|{alt('dhundo', 'dhoondo', 'khojo', 'ढूंढो', 'ढूँढो', 'खोजो')})"),
    # ── Type and click
    ("type_text", r"(?:type|write) (?P<t>.+)"),
    ("type_text", r"(?:likho|लिखो) (?P<t>.+)|(?P<t2>.+?) (?:likho|लिखो)"),
    ("click", r"(?:click|tap|press)(?: on)?(?: the)? (?P<target>.+?)(?: button| link)?"),
    ("click", rf"(?P<target>.+?) {PE} {alt('click', 'क्लिक')} {KARO}"),
    ("click", rf"(?P<target>.+?) {alt('dabao', 'daba do', 'दबाओ', 'दबा दो')}"),
]

_COMPILED = [(intent, re.compile(f"^(?:{pat})$")) for intent, pat in _RULES]

# Media words that must never be treated as a search query or a video title.
NOT_A_QUERY_PATTERN = f"^{IT}$"
_NOT_A_QUERY = re.compile(NOT_A_QUERY_PATTERN)


def export_grammar() -> dict:
    """Everything the desktop app needs to run this matcher itself (see data/rules.json)."""
    return {
        "_comment": "Generated by server/scripts/export_grammar.py from matcher.py. Do not edit.",
        "filler_pattern": FILLER_PATTERN,
        "not_a_query_pattern": NOT_A_QUERY_PATTERN,
        "rules": [{"intent": intent, "pattern": pat} for intent, pat in _RULES],
    }


def match(text: str) -> Match | None:
    """Return the first rule that matches the whole command, or None."""
    norm = normalize(text)
    if not norm:
        return None
    for i, (intent, rx) in enumerate(_COMPILED):
        m = rx.match(norm)
        if not m:
            continue
        slots = {k: v.strip() for k, v in m.groupdict().items() if v}
        if "t2" in slots:
            slots["t"] = slots.pop("t2")
        q = slots.get("q")
        if q is not None and _NOT_A_QUERY.match(q):
            return Match("media_play_pause", {}, f"rule{i}")
        return Match(intent, slots, f"rule{i}")
    return None
