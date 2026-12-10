"""Words Kartam needs to know without a model: app names, numbers, filler words, replies."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class App:
    key: str
    display: str
    aliases: tuple[str, ...]
    launch: str | None = None  # exe, URI or shell name the desktop can start
    url: str | None = None  # if set, the "app" is a website: open it in the browser


APPS: tuple[App, ...] = (
    App("chrome", "Chrome", ("chrome", "google chrome", "क्रोम", "गूगल क्रोम"), launch="chrome"),
    App("edge", "Edge", ("edge", "microsoft edge", "एज"), launch="msedge"),
    App("browser", "Browser", ("browser", "web browser", "ब्राउज़र", "ब्राउजर"), launch="http:"),
    App(
        "whatsapp",
        "WhatsApp",
        ("whatsapp", "whats app", "watsapp", "व्हाट्सएप", "व्हाट्सऐप", "वॉट्सऐप"),
        launch="whatsapp:",
    ),
    App("youtube", "YouTube", ("youtube", "you tube", "यूट्यूब"), url="https://www.youtube.com"),
    App("gmail", "Gmail", ("gmail", "जीमेल"), url="https://mail.google.com"),
    App("claude", "Claude", ("claude", "क्लॉड"), launch="claude"),
    App("notepad", "Notepad", ("notepad", "नोटपैड"), launch="notepad"),
    App("calculator", "Calculator", ("calculator", "calc", "कैलकुलेटर"), launch="calc"),
    App("explorer", "File Explorer", ("file explorer", "files", "explorer", "my files",
                                      "फाइल", "फाइलें"), launch="explorer"),
    App("word", "Word", ("word", "microsoft word", "वर्ड"), launch="winword"),
    App("excel", "Excel", ("excel", "microsoft excel", "एक्सेल"), launch="excel"),
    App("settings", "Settings", ("settings", "सेटिंग्स", "सेटिंग"), launch="ms-settings:"),
    App("spotify", "Spotify", ("spotify", "स्पॉटिफाई"), launch="spotify:"),
)

_ALIAS_INDEX: dict[str, App] = {a: app for app in APPS for a in app.aliases}


def find_app(spoken: str) -> App | None:
    spoken = spoken.strip().removeprefix("the ").removesuffix(" app").strip()
    return _ALIAS_INDEX.get(spoken)


# Words people add that change nothing. Stripped from both ends of a command.
FILLERS: tuple[str, ...] = (
    "hey kartam", "ok kartam", "kartam", "कर्तम", "please", "plz", "pls", "kindly", "zara", "jara",
    "ज़रा", "जरा", "कृपया", "na", "ना", "yaar", "यार", "now", "abhi", "अभी", "jaldi", "toh", "to",
    "can you", "could you", "will you",
)

NUMBERS: dict[str, int] = {
    # English
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "fifteen": 15, "twenty": 20, "twenty five": 25, "thirty": 30,
    "forty": 40, "fifty": 50, "a little": 5, "a bit": 5, "a lot": 30,
    # Hindi, Roman
    "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5, "das": 10,
    "pandrah": 15, "bees": 20, "pachchis": 25, "tees": 30, "chalis": 40, "pachas": 50,
    "thoda": 5, "thodi": 5, "bahut": 30, "zyada": 30,
    # Hindi, Devanagari
    "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पांच": 5, "पाँच": 5, "दस": 10, "पंद्रह": 15,
    "बीस": 20, "पच्चीस": 25, "तीस": 30, "चालीस": 40, "पचास": 50, "थोड़ा": 5, "थोड़ी": 5,
    "बहुत": 30, "ज़्यादा": 30, "ज्यादा": 30,
}


def parse_number(word: str | None, default: int) -> int:
    if not word:
        return default
    word = word.strip().removesuffix("%").removesuffix(" percent").removesuffix(" प्रतिशत")
    if word.isdigit():
        return int(word)
    return NUMBERS.get(word, default)


# Spoken replies. Short on purpose: users hear these many times a day.
PHRASES: dict[str, dict[str, str]] = {
    "done": {"hi": "हो गया", "en": "Done"},
    "playing": {"hi": "{q} चला रहा हूँ", "en": "Playing {q}"},
    "paused": {"hi": "रोक दिया", "en": "Paused"},
    "opening": {"hi": "{app} खोल रहा हूँ", "en": "Opening {app}"},
    "searching": {"hi": "{q} खोज रहा हूँ", "en": "Searching {q}"},
    "stopped": {"hi": "रुक गया", "en": "Stopped"},
    "not_yet": {
        "hi": "माफ़ कीजिए, यह मैं अभी नहीं कर सकता",
        "en": "Sorry, I can't do that yet",
    },
    "confirm": {"hi": "{what}. करूँ?", "en": "{what}. Shall I?"},
    "cancelled": {"hi": "ठीक है, नहीं किया", "en": "Okay, cancelled"},
    "failed": {"hi": "यह नहीं हो पाया", "en": "That didn't work"},
}


def phrase(key: str, lang: str, **kw: str) -> str:
    table = PHRASES[key]
    return table.get(lang, table["en"]).format(**kw)
