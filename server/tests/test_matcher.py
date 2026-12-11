import json
import subprocess
import sys
from pathlib import Path

import pytest

from kartam_server.matcher import match, normalize
from kartam_server.plans import build
from kartam_server.protocol import Tool

# Shared with the desktop app's Rust tests: the laptop must understand exactly the same.
CASES = [(c["text"], c["intent"], c["slots"]) for c in
         json.loads((Path(__file__).parent / "matcher_cases.json").read_text("utf-8"))["cases"]]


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


@pytest.mark.parametrize("text", [
    "YouTube kholo aur Arijit Singh search karo",
    "open notepad and type hello",
    "chrome kholo phir gmail kholo",
    "notepad खोलो और हैलो लिखो",
    "open this new CLAUDE.md file",
    "click that button",
    "wo wala video chalao",
    "is file ko kholo",
    "open the one on the screen",
])
def test_two_commands_or_pointing_at_the_screen_go_to_the_planner(text):
    assert match(text) is None


def test_exact_volume_needs_a_real_level():
    assert build(match("set volume to 30"), "en").actions[0].args == {"level": 30}
    assert build(match("वॉल्यूम तीस कर दो"), "hi").actions[0].tool == Tool.SET_VOLUME
    assert build(match("volume 150"), "en") is None  # no such level: the planner asks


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


def test_number_words_and_digits():
    from kartam_server.lexicon import parse_number

    assert parse_number("२०", 0) == 20
    assert parse_number("20%", 0) == 20
    assert parse_number("bees", 0) == 20
    assert parse_number("lots", 7) == 7


def test_desktop_grammar_files_are_current():
    """rules.json and plan_cases.json are generated; regenerate after changing the matcher."""
    script = Path(__file__).parent.parent / "scripts" / "export_grammar.py"
    r = subprocess.run([sys.executable, str(script), "--check"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
