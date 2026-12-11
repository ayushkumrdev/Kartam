"""Speech: Indic Conformer pinned to two languages at once, the matcher picking the transcript."""

import asyncio

import httpx
import pytest

from kartam_server.asr import (
    MultiLanguageAsr,
    NoAsr,
    OpenAICompatibleAsr,
    build_asr,
    choose,
    looks_english,
    stray_scripts_to_devanagari,
)

AUDIO = (b"\x00\x00" * 1600, "pcm16", 16000)


class Says:
    def __init__(self, text: str):
        self.text = text
        self.calls = 0

    async def transcribe(self, audio, codec, sample_rate, languages=None):
        self.calls += 1
        return self.text


class Fails:
    async def transcribe(self, audio, codec, sample_rate, languages=None):
        raise httpx.ConnectError("Mancha unreachable")


class NeverAnswers:
    def __init__(self):
        self.cancelled = False

    async def transcribe(self, audio, codec, sample_rate, languages=None):
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.cancelled = True
            raise


async def both(hi: str, en: str, fallback=None) -> str:
    asr = MultiLanguageAsr({"hi": Says(hi), "en": Says(en)}, primary="hi", fallback=fallback)
    return await asr.transcribe(*AUDIO)


# Transcript pairs below are what Mancha returned on 2026-12-11 for the same clip.

async def test_hindi_speech_keeps_the_devanagari_transcript():
    assert await both("अगला गाना चलाओ", "Aa agla gaana chalao") == "अगला गाना चलाओ"


async def test_english_speech_takes_the_english_transcript():
    # Pinned to Hindi, English comes back in Devanagari, which no rule reads.
    assert await both("ओपन जीमेल", "Open Gmail") == "Open Gmail"


async def test_unknown_english_request_keeps_english():
    assert await both("बुक अ कैब टू द एयरपोर्ट", "Book a cab to the airport") == \
        "Book a cab to the airport"


async def test_unknown_hindi_request_keeps_devanagari():
    assert await both("मुझे दिल्ली से मुंबई की ट्रेन दिखाओ",
                      "Mujhe Delhi se Mumbai ki train dikhao") == "मुझे दिल्ली से मुंबई की ट्रेन दिखाओ"


async def test_returns_as_soon_as_the_users_language_gives_a_known_command():
    slow = NeverAnswers()
    asr = MultiLanguageAsr({"hi": Says("जीमेल खोलो"), "en": slow}, primary="hi")
    assert await asyncio.wait_for(asr.transcribe(*AUDIO), 1) == "जीमेल खोलो"
    await asyncio.sleep(0)
    assert slow.cancelled


async def test_one_failed_language_is_not_fatal():
    asr = MultiLanguageAsr({"hi": Fails(), "en": Says("Open Gmail")}, primary="hi")
    assert await asr.transcribe(*AUDIO) == "Open Gmail"


async def test_fallback_only_when_every_call_failed_and_its_stray_script_is_fixed():
    shrutam = Says("આવાસ કમ કરો")  # Shrutam on auto-detect wrote Hindi in Gujarati
    asr = MultiLanguageAsr({"hi": Fails(), "en": Fails()}, primary="hi", fallback=shrutam)
    assert await asr.transcribe(*AUDIO) == "आवास कम करो"


async def test_silence_is_an_answer_not_a_failure():
    shrutam = Says("should not be asked")
    assert await both("", "", fallback=shrutam) == ""
    assert shrutam.calls == 0


async def test_every_call_failed_and_no_fallback_raises():
    asr = MultiLanguageAsr({"hi": Fails(), "en": Fails()}, primary="hi")
    with pytest.raises(RuntimeError):
        await asr.transcribe(*AUDIO)


async def test_redacted_from_mancha_means_no_speech():
    def handler(req: httpx.Request):
        return httpx.Response(200, json={"text": "REDACTED"})

    asr = OpenAICompatibleAsr("https://mancha.test", "indic-transcribe-flex", "k", language="en",
                              transport=httpx.MockTransport(handler))
    assert await asr.transcribe(*AUDIO) == ""


def test_stray_scripts_become_devanagari_but_a_kept_language_stays():
    assert stray_scripts_to_devanagari("స్టప") == "स्टप"  # Telugu, for "stop"
    assert stray_scripts_to_devanagari("ওপেন জিমেইল") == "ओपेन जिमेइल"  # Bengali
    assert stray_scripts_to_devanagari("Open Gmail") == "Open Gmail"
    assert stray_scripts_to_devanagari("வணக்கம்", keep={"ta"}) == "வணக்கம்"


def test_looks_english():
    assert looks_english("search for train tickets to Pune")
    assert looks_english("Turn the volume up")
    assert not looks_english("Mujhe Delhi se Mumbai ki train dikhao")
    assert not looks_english("Gaana band karo")
    assert not looks_english("")


def test_choose_prefers_the_users_language_when_both_are_known_commands():
    texts = {"hi": "जीमेल खोलो", "en": "Gmail kholo"}
    assert choose(texts, "hi") == "जीमेल खोलो"


def test_build_from_settings():
    assert isinstance(build_asr(None, "k", "m", "hi,en", "shrutam-2.5"), NoAsr)
    asr = build_asr("https://mancha.test", "k", "indic-transcribe-flex", "hi, en", "shrutam-2.5")
    assert isinstance(asr, MultiLanguageAsr)
    assert asr.primary == "hi" and set(asr.engines) == {"hi", "en"}
    assert [e.language for e in asr.engines.values()] == ["hi", "en"]
    assert asr.fallback.model == "shrutam-2.5" and asr.fallback.language is None
    auto = build_asr("https://mancha.test", "k", "indic-transcribe-flex", "", "")
    assert list(auto.engines) == [""] and auto.engines[""].language is None
    assert auto.fallback is None


async def test_the_device_names_the_users_language_and_english_is_heard_too():
    made: list[str] = []

    def make(lang):
        made.append(lang)
        return Says({"ta": "வணக்கம்", "en": "Vanakkam"}[lang])

    asr = MultiLanguageAsr({"hi": Says("नमस्ते"), "en": Says("Namaste")}, primary="hi", make=make)
    assert await asr.transcribe(*AUDIO, languages=["ta"]) == "வணக்கம்"  # Tamil kept as Tamil
    assert made == ["ta"]  # English was configured already; Tamil built once
    await asr.transcribe(*AUDIO, languages=["ta"])
    assert made == ["ta"]
    assert await asr.transcribe(*AUDIO) == "नमस्ते"  # no languages: the server's own


async def test_unknown_language_codes_are_ignored():
    asr = MultiLanguageAsr({"hi": Says("जीमेल खोलो"), "en": Says("Gmail kholo")}, primary="hi",
                           make=lambda lang: Says("never"))
    assert await asr.transcribe(*AUDIO, languages=["klingon"]) == "जीमेल खोलो"
