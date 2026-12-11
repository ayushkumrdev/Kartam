"""Words Kartam needs to know without a model: app names, numbers, filler words, replies.

The data lives in ``data/lexicon.json``, which the desktop app also compiles in, so the
laptop and the server always understand the same words. Edit the JSON, not this file.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

DATA_DIR = Path(__file__).parent / "data"
_LEX = json.loads((DATA_DIR / "lexicon.json").read_text(encoding="utf-8"))


@dataclass(frozen=True)
class App:
    key: str
    display: str
    aliases: tuple[str, ...]
    launch: str | None = None  # exe, URI or shell name the desktop can start
    url: str | None = None  # if set, the "app" is a website: open it in the browser


APPS: tuple[App, ...] = tuple(
    App(a["key"], a["display"], tuple(a["aliases"]), a.get("launch"), a.get("url"))
    for a in _LEX["apps"]
)

_ALIAS_INDEX: dict[str, App] = {a: app for app in APPS for a in app.aliases}


def find_app(spoken: str) -> App | None:
    spoken = spoken.strip().removeprefix("the ").removesuffix(" app").strip()
    return _ALIAS_INDEX.get(spoken)


# Words people add that change nothing. Stripped from both ends of a command.
FILLERS: tuple[str, ...] = tuple(_LEX["fillers"])

NUMBERS: dict[str, int] = dict(_LEX["numbers"])

# Language names people say ("hindi", "अंग्रेज़ी", "tamil") → language code.
LANGUAGES: dict[str, str] = dict(_LEX["languages"])

_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")


def parse_number(word: str | None, default: int) -> int:
    if not word:
        return default
    word = word.strip().removesuffix("%").removesuffix(" percent").removesuffix(" प्रतिशत")
    digits = word.translate(_DEVANAGARI_DIGITS)
    if digits.isascii() and digits.isdigit():
        return int(digits)
    return NUMBERS.get(word, default)


# Spoken replies. Short on purpose: users hear these many times a day.
PHRASES: dict[str, dict[str, str]] = _LEX["phrases"]


def phrase(key: str, lang: str, **kw: str) -> str:
    table = PHRASES[key]
    return table.get(lang, table["en"]).format(**kw)
