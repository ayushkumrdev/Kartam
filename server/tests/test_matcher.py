import pytest

from kartam_server.matcher import match, normalize
from kartam_server.plans import build
from kartam_server.protocol import Tool

CASES = [
    # English
    ("Pause", "media_play_pause", {}),
    ("play", "media_play_pause", {}),
    ("pause the video", "media_play_pause", {}),
    ("next song", "media_next", {}),
    ("volume up by 20", "volume_up", {"n": "20"}),
    ("volume down", "volume_down", {}),
    ("mute", "mute", {}),
    ("open WhatsApp", "open_app", {"app": "whatsapp"}),
    ("open a new tab", "new_tab", {}),
    ("close this tab", "close_tab", {}),
    ("close this", "close_window", {}),
    ("go back", "go_back", {}),
    ("go to Chrome", "focus_app", {"app": "chrome"}),
    ("scroll down", "scroll", {"dir": "down"}),
    ("play Kesariya on YouTube", "play_youtube", {"q": "kesariya"}),
    ("play kesariya", "play_youtube", {"q": "kesariya"}),
    ("search train times to Pune", "search", {"q": "train times to pune"}),
    ("read this page", "read_screen", {}),
    ("what's on the screen?", "read_screen", {}),
    ("click Submit", "click", {"target": "submit"}),
    ("type hello world", "type_text", {"t": "hello world"}),
    ("stop", "stop", {}),
    ("Hey Kartam, please open Notepad", "open_app", {"app": "notepad"}),
    # Hinglish (Roman)
    ("ruko", "stop", {}),
    ("gaana roko", "media_play_pause", {}),
    ("agla gaana", "media_next", {}),
    ("awaaz badhao", "volume_up", {}),
    ("volume bees kam karo", "volume_down", {"n": "bees"}),
    ("whatsapp kholo", "open_app", {"app": "whatsapp"}),
    ("google chrome kholo", "open_app", {"app": "google chrome"}),
    ("youtube pe kesariya chalao", "play_youtube", {"q": "kesariya"}),
    ("kesariya youtube par lagao", "play_youtube", {"q": "kesariya"}),
    ("pune ki train dhundo", "search", {"q": "pune ki train"}),
    ("chrome pe jao", "focus_app", {"app": "chrome"}),
    ("peeche jao", "go_back", {}),
    ("naya tab kholo", "new_tab", {}),
    ("submit pe click karo", "click", {"target": "submit"}),
    ("isko band karo", "close_window", {}),
    ("niche scroll karo", "scroll", {"dir": "niche"}),
    # Hindi (Devanagari)
    ("रुको", "stop", {}),
    ("व्हाट्सएप खोलो।", "open_app", {"app": "व्हाट्सएप"}),
    ("यूट्यूब पर केसरिया चलाओ", "play_youtube", {"q": "केसरिया"}),
    ("आवाज़ बढ़ाओ", "volume_up", {}),
    ("अगला गाना", "media_next", {}),
    ("स्क्रीन पर क्या है", "read_screen", {}),
    ("पीछे जाओ", "go_back", {}),
]


@pytest.mark.parametrize(("text", "intent", "slots"), CASES)
def test_match(text, intent, slots):
    m = match(text)
    assert m is not None, f"no match for {text!r}"
    assert m.intent == intent, f"{text!r} → {m.intent} ({m.rule})"
    for k, v in slots.items():
        assert m.slots.get(k) == v


def test_unknown_goes_to_planner():
    assert match("download my electricity bill and save it to documents") is None or \
        match("download my electricity bill and save it to documents").intent not in {
            "media_play_pause", "volume_up"}


def test_normalize_strips_fillers_and_punctuation():
    assert normalize("  Hey Kartam, PLEASE open Chrome!! ") == "open chrome"


def test_every_case_builds_a_plan():
    for text, intent, _ in CASES:
        if intent in {"stop", "repeat", "slower"}:
            continue
        plan = build(match(text), "hi")
        assert plan and plan.actions, text


def test_youtube_is_a_website():
    plan = build(match("open youtube"))
    assert plan.actions[0].tool == Tool.OPEN_URL


def test_volume_steps():
    plan = build(match("volume up by 20"))
    assert plan.actions[0].args == {"keys": ["volume_up"], "repeat": 10}


def test_whatsapp_devanagari_resolves():
    plan = build(match("व्हाट्सएप खोलो"))
    assert plan.actions[0].args["name"] == "whatsapp:"
