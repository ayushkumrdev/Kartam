"""/metrics: timings and outcomes for Prometheus, and never anything the user said or saw."""

import httpx
from fastapi.testclient import TestClient

from kartam_server.app import app
from kartam_server.metrics import MODEL_FAILURES, MODEL_SECONDS
from kartam_server.models import ModelChain, post_chat
from kartam_server.planner import NullPlanner
from kartam_server.protocol import Transcript
from kartam_server.session import Session


async def test_mancha_calls_are_timed_and_failures_counted():
    def handle(request):
        model = request.read().decode()
        return httpx.Response(503 if "down-model" in model else 200,
                              json={"choices": [{"message": {"content": "hi"}}]})

    client = httpx.AsyncClient(base_url="http://m", transport=httpx.MockTransport(handle))
    before = MODEL_FAILURES.labels("down-model", "503")._value.get()
    await post_chat(client, ModelChain(["down-model", "up-model"]), {"messages": []})
    assert MODEL_FAILURES.labels("down-model", "503")._value.get() == before + 1
    assert MODEL_SECONDS.labels("up-model")._sum.get() > 0


async def test_metrics_page_has_counts_but_no_words():
    sent = []

    async def send(msg):
        sent.append(msg)

    s = Session(send, None, NullPlanner(), action_timeout=0.1)
    await s.on_message(Transcript(text="pause"))
    await s.task  # finishes on the matcher; the desktop never answers, so it fails
    page = TestClient(app).get("/metrics")
    assert page.status_code == 200
    body = page.text
    assert "kartam_commands_total" in body and "kartam_command_seconds_bucket" in body
    assert "kartam_sessions" in body and "kartam_model_seconds" in body
    assert "pause" not in body.lower()  # commands are counted, never recorded
