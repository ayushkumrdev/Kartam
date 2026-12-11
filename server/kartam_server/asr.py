"""Speech recognition: Indic Conformer on Mancha, pinned to the user's language and to English.

Why two pinned calls (measured 2026-12-11, 40 clips: two Indian-English Windows voices saying
English and Hinglish commands, Sooktam saying Hindi; scored by the command the matcher gets):

    Shrutam on auto-detect (the old default)        22/40   wrote Telugu, Kannada, Gujarati...
    Indic Conformer pinned to Hindi                 24/40   English comes back as Devanagari
                                                            ("ओपन जीमेल"), which no rule reads
    Indic Conformer pinned to English               31/40   Hindi comes back romanised, at
                                                            times wrongly ("Aa agla gaana chalao")
    both at once, the matcher picks (this module)   35/40

Both calls run in parallel, so the wait is the slower of the two, and it ends early when the
user's own language already gives a command the matcher knows.
"""

from __future__ import annotations

import asyncio
import io
import time
import wave
from collections.abc import Callable, Sequence
from typing import Protocol

import httpx
import structlog

from .matcher import match, normalize
from .metrics import MODEL_FAILURES, MODEL_SECONDS, failure_reason

log = structlog.get_logger()


# The languages Indic Conformer is pinned to (its 22 Indian languages and English).
INDIC_CONFORMER_LANGUAGES = frozenset({
    "as", "bn", "brx", "doi", "en", "gu", "hi", "kn", "kok", "ks", "mai", "ml", "mni", "mr",
    "ne", "or", "pa", "sa", "sat", "sd", "ta", "te", "ur"})


class AsrEngine(Protocol):
    async def transcribe(self, audio: bytes, codec: str, sample_rate: int,
                         languages: Sequence[str] | None = None) -> str:
        """`languages`: the user's, theirs first (from the device); None = the server's."""
        ...


class NoAsr:
    async def transcribe(self, audio: bytes, codec: str, sample_rate: int,
                         languages: Sequence[str] | None = None) -> str:
        raise RuntimeError("Speech recognition is not configured on this server")


def pcm16_to_wav(pcm: bytes, sample_rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm)
    return buf.getvalue()


# Mancha's Indic Conformer answers some clips with the literal text "REDACTED": near-silence,
# and once a clear "awaaz kam karo" pinned to English (2026-12-11). It is never what was said.
NOT_SPEECH = {"redacted"}


class OpenAICompatibleAsr:
    """One model behind /v1/audio/transcriptions (Mancha: indic-transcribe-flex, shrutam-2.5)."""

    def __init__(self, base_url: str, model: str, api_key: str = "EMPTY", timeout: float = 10.0,
                 language: str | None = None, transport: httpx.AsyncBaseTransport | None = None):
        self.model = model
        self.language = language  # e.g. "hi"; None lets the model detect it
        self.client = httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=timeout,
                                        headers={"Authorization": f"Bearer {api_key}"},
                                        transport=transport)

    async def transcribe(self, audio: bytes, codec: str, sample_rate: int,
                         languages: Sequence[str] | None = None) -> str:
        if codec == "pcm16":
            data, name, mime = pcm16_to_wav(audio, sample_rate), "audio.wav", "audio/wav"
        else:
            data, name, mime = audio, "audio.ogg", "audio/ogg"
        t0 = time.perf_counter()
        try:
            r = await self.client.post(
                "/v1/audio/transcriptions",
                files={"file": (name, data, mime)},
                data={"model": self.model, "temperature": "0",
                      **({"language": self.language} if self.language else {})},
            )
            r.raise_for_status()
        except httpx.HTTPError as e:
            MODEL_FAILURES.labels(self.model, failure_reason(e)).inc()
            raise
        MODEL_SECONDS.labels(self.model).observe(time.perf_counter() - t0)
        text = r.json()["text"].strip()
        return "" if text.casefold() in NOT_SPEECH else text


# ── Stray scripts ───────────────────────────────────────────────────────────────────────────

# Brahmic scripts share one layout (from ISCII): the same letter sits at the same offset in each
# Unicode block. Auto-detection writes Hindi speech in other scripts ("આવાસ કમ કરો" is Gujarati
# for "आवास कम करो"); moving each letter to the Devanagari block undoes that.
_BRAHMIC = {"bn": 0x0980, "pa": 0x0A00, "gu": 0x0A80, "or": 0x0B00, "ta": 0x0B80, "te": 0x0C00,
            "kn": 0x0C80, "ml": 0x0D00}
_DEVANAGARI_LANGS = {"hi", "mr", "ne", "sa", "kok", "mai", "doi"}


def stray_scripts_to_devanagari(text: str, keep: set[str] = frozenset()) -> str:
    """Rewrite letters of other Brahmic scripts in Devanagari, except languages in `keep`
    (a Tamil speaker's Tamil stays Tamil). Anything without a Devanagari twin is left as is."""
    starts = [b for lang, b in _BRAHMIC.items() if lang not in keep]
    out = []
    for ch in text:
        cp = ord(ch)
        for base in starts:
            if base <= cp < base + 0x80:
                twin = chr(cp - base + 0x0900)
                if twin.isprintable():
                    ch = twin
                break
        out.append(ch)
    return "".join(out)


# ── Choosing between the transcripts ────────────────────────────────────────────────────────

# Only used when no transcript is a known command (it then goes to the router and planner):
# English speech keeps the English transcript, everything else the user's own language.


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


_HINGLISH = _words("""
kholo khol chalao chala lagao bajao karo kar kardo kro do de dena mein me pe par se ki ka ke ko
hai hain tha kya kyu kyun mujhe mera meri mere aur nahi nahin band dikhao batao banao bhejo bhej
wala wali ye yeh woh wo thoda thodi jyada zyada kam awaaz awaz agla agle pichla gaana gana ruko
ruk jao bas abhi kitna kaise kahan kab""")
_ENGLISH = _words("""
a an the to of for on in at by with from up down off and or my me i you it this that please
open close play pause stop resume next previous skip set turn mute unmute increase decrease
volume search find show go send read type write click select copy paste save new file folder
window tab page song music video email mail message weather news train ticket tickets what how
when where who is are can could would will settings app apps start launch screen brightness
louder quieter book call""")


def looks_english(text: str) -> bool:
    words = normalize(text).split()
    if not words or any(w in _HINGLISH for w in words):
        return False
    return sum(w in _ENGLISH for w in words) * 2 >= len(words)


def choose(texts: dict[str, str], primary: str, known: Callable[[str], object] = match) -> str:
    """The transcript to act on. `texts` maps language → transcript; `primary` is the user's."""
    own = texts.get(primary, "")
    if own and known(own):
        return own
    for text in texts.values():
        if text and known(text):
            return text
    english = texts.get("en", "")
    if english and looks_english(english):
        return english
    return own or english or next((t for t in texts.values() if t), "")


class MultiLanguageAsr:
    """One engine per language, called together; the matcher picks. A fallback engine (Shrutam)
    answers only if every engine failed; silence from them is an answer, not a failure.

    The device can name the user's languages per call; `make` builds (once) the engine for a
    language the server was not configured with. English is always heard too."""

    def __init__(self, engines: dict[str, AsrEngine], primary: str,
                 fallback: AsrEngine | None = None, known: Callable[[str], object] = match,
                 make: Callable[[str], AsrEngine] | None = None, max_languages: int = 3):
        self.engines = dict(engines)
        self.primary = primary if primary in engines else next(iter(engines))
        self.fallback = fallback
        self.known = known
        self.make = make
        self.max_languages = max_languages

    def _engines_for(self, languages: Sequence[str] | None) -> tuple[dict[str, AsrEngine], str]:
        # A language the model can't be pinned to: the server's own setting beats guessing.
        if not languages or self.make is None or languages[0] not in INDIC_CONFORMER_LANGUAGES:
            return self.engines, self.primary
        langs = [lang for lang in dict.fromkeys([*languages, "en"])
                 if lang in INDIC_CONFORMER_LANGUAGES][:self.max_languages]
        for lang in langs:
            if lang not in self.engines:
                self.engines[lang] = self.make(lang)
        return {lang: self.engines[lang] for lang in langs}, langs[0]

    @staticmethod
    def _tidy(text: str, langs: set[str]) -> str:
        # Stray scripts only make sense to undo when the user's script is Devanagari.
        return stray_scripts_to_devanagari(text, langs) if langs & _DEVANAGARI_LANGS else text

    async def transcribe(self, audio: bytes, codec: str, sample_rate: int,
                         languages: Sequence[str] | None = None) -> str:
        engines, primary = self._engines_for(languages)
        langs = set(engines) | {primary}
        tasks = {asyncio.create_task(e.transcribe(audio, codec, sample_rate)): lang
                 for lang, e in engines.items()}
        texts: dict[str, str] = {}
        try:
            pending = set(tasks)
            while pending:
                done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                for t in done:
                    if t.exception() is None:
                        texts[tasks[t]] = self._tidy(t.result(), langs)
                    else:
                        log.warning("asr_engine_failed", language=tasks[t],
                                    error=str(t.exception()))
                own = texts.get(primary)
                if own and self.known(own):
                    return own  # the user's own language already gave a known command
        finally:
            for t in tasks:
                t.cancel()
        if texts:
            return choose(texts, primary, self.known)
        if self.fallback is None:
            raise RuntimeError("every speech engine failed")
        log.warning("asr_fallback")
        return self._tidy(await self.fallback.transcribe(audio, codec, sample_rate), langs)


def build_asr(url: str | None, api_key: str, model: str, languages: str, fallback_model: str,
              timeout: float = 8.0) -> AsrEngine:
    """From settings: `languages` is "hi,en" (the user's first); empty means one call that lets
    the model detect the language."""
    if not url:
        return NoAsr()
    langs = [lang.strip() for lang in languages.split(",") if lang.strip()] or [""]

    def one(m: str, lang: str | None) -> OpenAICompatibleAsr:
        return OpenAICompatibleAsr(url, m, api_key, timeout=timeout, language=lang or None)

    fallback = one(fallback_model, None) if fallback_model and fallback_model != model else None
    return MultiLanguageAsr({lang: one(model, lang) for lang in langs}, primary=langs[0],
                            fallback=fallback, make=lambda lang: one(model, lang))
