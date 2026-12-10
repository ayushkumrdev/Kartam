import asyncio
import json

import httpx

from kartam_server.router import EnsembleRouter


def mancha(slow_model: str | None = None, delay: float = 1.0, llm: str = "chat"):
    """Fake Mancha: every text embeds near 'chat' examples; one model can be slow."""

    async def handler(request: httpx.Request):
        body = json.loads(request.content)
        if request.url.path.endswith("/embeddings"):
            if body["model"] == slow_model and len(body["input"]) == 1:
                await asyncio.sleep(delay)
            vecs = [[1.0, 0.0] if "hi" in t or "joke" in t else [0.0, 1.0] for t in body["input"]]
            return httpx.Response(200, json={"data": [{"embedding": v} for v in vecs]})
        reply = {"message": {"content": json.dumps({"intent": llm})}}
        return httpx.Response(200, json={"choices": [reply]})

    return httpx.MockTransport(handler)


def examples(tmp_path):
    f = tmp_path / "intents.json"
    f.write_text(json.dumps({"intents": {"chat": ["hi", "tell me a joke", "hi there"],
                                         "task": ["open notepad", "play music", "mute"]}}))
    return f


async def test_all_members_vote(tmp_path):
    r = EnsembleRouter("http://x", "k", "m", examples_file=examples(tmp_path),
                       transport=mancha())
    routed = await r.route("hi kartam")
    assert routed.intent == "chat" and len(routed.votes) == 3


async def test_a_slow_member_cannot_stall_the_route(tmp_path):
    r = EnsembleRouter("http://x", "k", "m", examples_file=examples(tmp_path),
                       transport=mancha(slow_model="param2-embedding", delay=2.0),
                       budget=0.2)
    routed = await r.route("hi kartam")
    assert routed.intent == "chat"
    assert list(routed.votes) == ["knn:cache-embedding"]  # the slow one was left out
    assert routed.ms < 1000
