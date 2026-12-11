
"""Planner and ASR clients against a mock of Mancha's OpenAI-compatible API."""

import json

import httpx
import pytest

from kartam_server.asr import OpenAICompatibleAsr
from kartam_server.planner import OpenAIPlanner, PlannerContext, parse_action
from kartam_server.protocol import Tool


def chat_reply(content: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


def ctx(cmd="download my electricity bill"):
    return PlannerContext(command=cmd, reply_language="hi")


async def test_structured_output_used_when_supported():
    seen = []

    def handler(req: httpx.Request):
        body = json.loads(req.content)
        seen.append(body)
        assert req.headers["authorization"] == "Bearer k"
        return chat_reply('{"tool":"open_url","args":{"url":"https://example.com"}}')

    p = OpenAIPlanner("https://mancha.test", "bharatgen-param", "k",
                      transport=httpx.MockTransport(handler))
    a = await p.next_action(ctx())
    assert a.tool == Tool.OPEN_URL
    assert seen[0]["model"] == "bharatgen-param" and "response_format" in seen[0]
    # Param's reasoning mode never answered within the token budget; it must be off.
    assert seen[0]["chat_template_kwargs"] == {"enable_thinking": False}


async def test_falls_back_when_response_format_rejected():
    calls = []

    def handler(req: httpx.Request):
        body = json.loads(req.content)
        calls.append(body)
        if "response_format" in body:
            return httpx.Response(400, json={"error": "response_format not supported"})
        return chat_reply('Sure! ```json\n{"tool":"press_keys","args":{"keys":["ctrl","t"]}}\n```')

    p = OpenAIPlanner("https://mancha.test", "bharatgen-param", "k",
                      transport=httpx.MockTransport(handler))
    a = await p.next_action(ctx())
    assert a.tool == Tool.PRESS_KEYS and not p.structured
    await p.next_action(ctx())  # later calls skip response_format entirely
    assert "response_format" not in calls[-1]


async def test_invalid_reply_retried_then_asks_user():
    def handler(req: httpx.Request):
        return chat_reply('{"tool":"rm_rf","args":{}}')  # not in the tool set

    p = OpenAIPlanner("https://mancha.test", "bharatgen-param", "k",
                      transport=httpx.MockTransport(handler))
    a = await p.next_action(ctx())
    assert a.tool == Tool.ASK_USER


def test_parse_action_from_prose():
    a = parse_action('Here you go: {"tool":"done","args":{"say":"हो गया"}} thanks')
    assert a.tool == Tool.DONE


async def test_shrutam_transcription_sends_wav_and_language():
    seen = {}

    def handler(req: httpx.Request):
        seen["path"] = req.url.path
        seen["body"] = req.content
        return httpx.Response(200, json={"text": " youtube pe kesariya chalao "})

    asr = OpenAICompatibleAsr("https://mancha.test", "shrutam-2.5", "k", language="hi",
                              transport=httpx.MockTransport(handler))
    text = await asr.transcribe(b"\x00\x00" * 1600, "pcm16", 16000)
    assert text == "youtube pe kesariya chalao"
    assert seen["path"] == "/v1/audio/transcriptions"
    assert b"shrutam-2.5" in seen["body"] and b'name="language"' in seen["body"]
    assert b"RIFF" in seen["body"]  # PCM wrapped as WAV


def test_planner_reply_with_steps_or_one_action():
    from kartam_server.planner import parse_actions

    two = parse_actions('{"steps": [{"tool": "open_app", "args": {"name": "notepad"}},'
                        ' {"tool": "type_text", "args": {"text": "hi"}}]}')
    assert [a.tool.value for a in two] == ["open_app", "type_text"]
    assert parse_actions('{"tool": "look", "args": {}}')[0].tool.value == "look"
    cut = parse_actions('{"steps": [{"tool": "done", "args": {"say": ""}},'
                        ' {"tool": "open_app", "args": {"name": "x"}}]}')
    assert [a.tool.value for a in cut] == ["done"]  # nothing runs after done
    with pytest.raises(ValueError):
        parse_actions('{"steps": [{"tool": "capture", "args": {}}]}')  # never the planner's


def test_a_bare_domain_becomes_a_link():
    from kartam_server.planner import parse_actions

    a = parse_actions('{"steps": [{"tool": "open_url", "args": {"url": "mail.google.com"}}]}')[0]
    assert a.args["url"] == "https://mail.google.com"


def test_the_planner_can_never_click_a_point():
    from kartam_server.planner import parse_actions

    a = parse_actions('{"steps": [{"tool": "click", "args": {"target": '
                      '{"point": [500, 500], "description": "OK"}}}]}')[0]
    assert a.target() == {"description": "OK"}
