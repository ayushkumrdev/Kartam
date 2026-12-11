"""Command matcher: recognises common commands with rules, in under a millisecond, no GPU.

Handles English, Hindi in Devanagari and Hinglish in Roman script. Anything it does not
recognise goes to saved plans, then to the planner.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from .lexicon import FILLERS, LANGUAGES, NUMBERS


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


LANG = alt(*(_esc(k) for k in LANGUAGES))
_THIS_EN = alt("this", "it", "that", "this text", "this page", "the page", "the selection",
               "the selected text", "selected text", "what i selected")
_THIS_HI = alt("ise", "isko", "iska", "isse", "ye", "yeh", "this", "इसे", "इसको", "इसका", "ये",
               "यह")
_MEIN = alt("mein", "me", "main", "में")
_TRANSLATE_HI = alt("translate", "anuvad", "anuvaad", "अनुवाद", "ट्रांसलेट")
_DO_HI = alt("karo", "kar do", "kijiye", "karke sunao", "kar ke sunao", "करो", "कर दो", "कीजिए",
             "करके सुनाओ")
KARO = alt("karo", "kro", "kar do", "kardo", "kariye", "kijiye", "करो", "कर दो", "कीजिए", "करिए")
# "kolo", "kollo", "कोलो": how speech recognition often writes "kholo" (2026-12-11).
OPEN_HI = alt("kholo", "khol do", "khol", "kholiye", "kolo", "kollo", "open karo", "open kro",
              "open kar do", "chalu karo", "start karo", "खोलो", "खोल दो", "खोलिए", "कोलो",
              "ओपन करो", "चालू करो")
PLAY_HI = alt("chalao", "chala do", "lagao", "laga do", "bajao", "baja do", "play karo",
              "play kar do", "चलाओ", "चला दो", "लगाओ", "लगा दो", "बजाओ", "बजा दो", "प्ले करो")
PE = alt("pe", "par", "mein", "me", "पे", "पर", "में")
IT = alt("it", "this", "that", "the video", "the song", "the music", "video", "song", "music",
         "ise", "isko", "ye", "yeh", "gaana", "gana", "इसे", "इसको", "ये", "गाना", "वीडियो")
NUM = r"(?P<n>\d+%?|[a-zऀ-ॿ]+(?: [a-zऀ-ॿ]+)?)"
# Only real numbers: "zyada" or "thoda" mean "more" or "a bit", never a volume level.
_VAGUE = {"a little", "a bit", "a lot", "thoda", "thodi", "bahut", "zyada", "थोड़ा", "थोड़ी",
          "बहुत", "ज़्यादा", "ज्यादा"}
NUMBER = r"(?P<n>\d+|" + alt(*(_esc(k) for k in NUMBERS if k not in _VAGUE))[3:]
PERCENT = alt("percent", "pratishat", "प्रतिशत", "%")
VOLUME = alt("volume", "awaaz", "aawaz", "awaz", "आवाज़", "आवाज", "वॉल्यूम", "वॉल्युम", "वोल्यूम")
# Songs and videos only: "ye band karo" closes the window, "gaana band karo" stops the music.
MEDIA = alt("the video", "the song", "the music", "video", "song", "music", "gaana", "gana",
            "गाना", "वीडियो", "म्यूजिक", "म्यूज़िक")
SERVICE = alt("spotify", "youtube", "youtube music", "स्पॉटिफाई", "यूट्यूब")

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
    # "pose": speech recognition's "pause" (2026-12-11), only before a media word.
    ("media_play_pause", f"{alt('pause', 'pose', 'play', 'resume')} {IT}"),
    ("media_play_pause", f"stop {MEDIA}|{MEDIA} {alt('band karo', 'band kar do', 'stop karo',
                                                      'बंद करो', 'बंद कर दो', 'स्टॉप करो')}"),
    ("media_play_pause", f"(?:{IT} )?{alt('roko', 'rok do', 'pause karo', 'pause kar do',
                                            'रोको', 'रोक दो', 'पॉज़ करो', 'पॉज करो')}"),
    ("media_play_pause", f"{IT} {alt('chalao', 'chala do', 'play karo', 'चलाओ', 'चला दो')}"),
    ("media_play_pause", f"{alt('phir se', 'fir se', 'फिर से')} {alt('chalao', 'चलाओ')}"),
    ("media_next", f"(?:{alt('play', 'skip to', 'go to')} )?(?:the )?{alt('next', 'skip')}"
                   f"(?: {alt('song', 'track', 'video', 'one')})?"
                   f"(?: {alt('on', 'in')} {SERVICE})?"),
    ("media_next", f"(?:{SERVICE} {PE} )?{alt('agla', 'agle', 'अगला', 'अगले')} "
                   f"{alt('gaana', 'gana', 'song', 'video', 'गाना', 'वीडियो')}(?: {PLAY_HI})?"),
    ("media_prev", f"(?:{alt('play', 'go to', 'go back to')} )?(?:the )?"
                   f"{alt('previous', 'last', 'back')} {alt('song', 'track', 'video')}"
                   f"(?: {alt('on', 'in')} {SERVICE})?"),
    ("media_prev", f"(?:{SERVICE} {PE} )?{alt('pichla', 'pichhla', 'पिछला')} "
                   f"{alt('gaana', 'gana', 'song', 'video', 'गाना', 'वीडियो')}(?: {PLAY_HI})?"),
    # ── Volume
    ("volume_up", rf"(?:{alt('volume up', 'turn up the volume', 'turn the volume up',
                                'turn volume up', 'turn up volume', 'turn it up', 'louder',
                                'make it louder', 'increase volume', 'increase the volume')})"
                  rf"(?: by {NUM})?"),
    ("volume_up", rf"{VOLUME} (?:{NUM} )?"
                  rf"{alt('badhao', 'badha do', 'tez karo', 'tez kar do', 'up karo',
                          'zyada karo', 'jyada karo', 'बढ़ाओ', 'बढ़ा दो', 'बढाओ', 'तेज़ करो',
                          'तेज करो', 'ज़्यादा करो', 'ज्यादा करो')}"),
    ("volume_down", rf"(?:{alt('volume down', 'turn down the volume', 'turn the volume down',
                                  'turn volume down', 'turn down volume', 'turn it down',
                                  'quieter', 'make it quieter', 'decrease volume',
                                  'decrease the volume', 'lower the volume', 'reduce volume',
                                  'reduce the volume')})"
                    rf"(?: by {NUM})?"),
    ("volume_down", rf"{VOLUME} (?:{NUM} )?"
                    rf"{alt('kam karo', 'kam kar do', 'ghatao', 'dheemi karo', 'down karo',
                            'कम करो', 'कम कर दो', 'घटाओ', 'धीमी करो')}"),
    # An exact level: "set volume to 30", "volume 30 kar do", "वॉल्यूम तीस कर दो".
    ("set_volume", rf"(?:{alt('set', 'change', 'put', 'make')} )?(?:the )?volume "
                   rf"{alt('to', 'at')} {NUMBER}(?: {PERCENT})?"),
    ("set_volume", rf"{VOLUME} {NUMBER}(?: {PERCENT})?(?: "
                   rf"{alt('karo', 'kro', 'kar do', 'kardo', 'pe karo', 'par karo', 'pe kar do',
                           'par kar do', 'pe rakho', 'par rakho', 'set karo', 'set kar do',
                           'करो', 'कर दो', 'पे करो', 'पर करो', 'पे कर दो', 'पर कर दो',
                           'पर रखो', 'सेट करो', 'सेट कर दो')})?"),
    ("mute", alt("mute", "unmute", "mute it", "chup", "awaaz band karo", "आवाज़ बंद करो",
                 "आवाज बंद करो", "म्यूट करो", "म्यूट कर दो", "mute karo", "mute kar do",
                 "volume mute karo", "mute the volume", "mute the sound")),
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
    # ── Translation of the selected text (or the page): read on the device, translated by
    # param-translate on the server, spoken back.
    ("translate", rf"translate(?: (?P<what>{_THIS_EN}))?(?: (?:to|into|in))? (?P<lang>{LANG})"),
    ("translate", rf"translate (?P<what>{_THIS_EN})"),
    ("translate", rf"(?:{_THIS_HI} )?(?P<lang>{LANG}) {_MEIN} {_TRANSLATE_HI}(?: {_DO_HI})?"),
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
    ("search", rf"(?:google|गूगल) {PE} (?P<q>.+?)(?: "
               rf"{alt('dekho', 'search karo', 'search kar do', 'dhundo', 'dhoondo', 'khojo',
                       'batao', 'देखो', 'सर्च करो', 'ढूंढो', 'ढूँढो', 'खोजो', 'बताओ')})?"),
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

# Two commands in one sentence ("YouTube kholo aur Arijit Singh search karo", "open Notepad
# and type hello"): a verb on both sides of "and/aur/phir". One rule would swallow both, so
# the planner gets the whole sentence. "play rock and roll" and "salt and pepper" have no verb
# after the "and" and stay with the rules.
_VERB = alt("open", "launch", "start", "play", "search", "google", "type", "write", "send",
            "click", "close", "go to", "switch to", "save", "download", "book", "call",
            "message", "kholo", "khol do", "kolo", "chalao", "lagao", "bajao", "likho", "bhejo",
            "dhundo", "dabao", "band karo", "search karo", "jao", "save karo", "खोलो",
            "खोल दो", "चलाओ", "लगाओ", "लिखो", "भेजो", "ढूंढो", "दबाओ", "बंद करो", "सर्च करो",
            "जाओ", "सेव करो", "डाउनलोड करो")
_AND = alt("and then", "and", "then", "aur phir", "aur fir", "aur", "phir", "fir", "uske baad",
           "after that", "और फिर", "और", "फिर", "उसके बाद")
PLANNER_FIRST_PATTERN = (rf"^(?:.* )?{_VERB}(?: .*)? {_AND} (?:.* )?{_VERB}(?: .*)?$")
_PLANNER_FIRST = re.compile(PLANNER_FIRST_PATTERN)

# A name that points at the screen ("open THIS new file", "click that button", "wo wala
# video chalao") is not an app, a query or a button name: the planner looks at the screen.
DEICTIC_SLOT_PATTERN = (
    r"^(?:this|that|these|those|ye|yeh|is|us|isko|usko|ise|use|wo|woh|vo|यह|ये|इस|उस|इसे|उसे"
    r"|इसको|उसको|वो|वह)(?: .*)?$"
    r"|(?:^| )(?:wala|wali|wale|vala|vali|vale|वाला|वाली|वाले)(?: |$)"
    r"|(?:on|in) (?:the|my) screen|screen (?:pe|par)|स्क्रीन (?:पे|पर)")
_DEICTIC = re.compile(DEICTIC_SLOT_PATTERN)
_NAME_SLOTS = ("app", "q", "target")

# Media words that must never be treated as a search query or a video title.
NOT_A_QUERY_PATTERN = f"^{IT}$"
_NOT_A_QUERY = re.compile(NOT_A_QUERY_PATTERN)


def export_grammar() -> dict:
    """Everything the desktop app needs to run this matcher itself (see data/rules.json)."""
    return {
        "_comment": "Generated by server/scripts/export_grammar.py from matcher.py. Do not edit.",
        "filler_pattern": FILLER_PATTERN,
        "not_a_query_pattern": NOT_A_QUERY_PATTERN,
        "planner_first_pattern": PLANNER_FIRST_PATTERN,
        "deictic_slot_pattern": DEICTIC_SLOT_PATTERN,
        "rules": [{"intent": intent, "pattern": pat} for intent, pat in _RULES],
    }


def match(text: str) -> Match | None:
    """Return the first rule that matches the whole command, or None."""
    norm = normalize(text)
    if not norm or _PLANNER_FIRST.match(norm):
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
        if any(_DEICTIC.search(slots[k]) for k in _NAME_SLOTS if k in slots):
            return None
        return Match(intent, slots, f"rule{i}")
    return None
