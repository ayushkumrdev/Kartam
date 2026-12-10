import asyncio

import httpx

from kartam_server.talker import ParamTalker, fill_calculations


def test_calculations_are_computed_not_guessed():
    got = fill_calculations("15 percent of 2400 is [[2400*15/100]].")
    assert got == "15 percent of 2400 is 360."
    assert fill_calculations("That's [[37*200]] rupees.") == "That's 7,400 rupees."
    assert fill_calculations("About [[10/3]].") == "About 3.3333."


def test_calculations_never_run_code():
    for evil in ("__import__('os').system('calc')", "open('x')", "2**999999999", "a+b"):
        assert fill_calculations(f"[[{evil}]]") == evil  # left as text, never evaluated


def answering(delays):
    calls = []

    async def handler(request):
        calls.append(1)
        await asyncio.sleep(delays[min(len(calls), len(delays)) - 1])
        reply = {"message": {"content": f"answer {len(calls)}"}}
        return httpx.Response(200, json={"choices": [reply]})

    return calls, httpx.MockTransport(handler)


async def test_a_slow_reply_is_hedged_with_a_second_request():
    calls, transport = answering([2.0, 0.01])
    t = ParamTalker("http://x", "m", "k", transport=transport, hedge_after=0.05)
    assert await t.respond("hi", [], "now") == "answer 2"
    assert len(calls) == 2


async def test_a_fast_reply_is_not_hedged():
    calls, transport = answering([0.0])
    t = ParamTalker("http://x", "m", "k", transport=transport, hedge_after=0.5)
    assert await t.respond("hi", [], "now") == "answer 1"
    assert len(calls) == 1
