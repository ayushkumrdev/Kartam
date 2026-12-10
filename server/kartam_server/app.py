"""Gateway: one WebSocket per desktop session.

Run:  uv run uvicorn kartam_server.app:app --host 0.0.0.0 --port 8765
"""

from __future__ import annotations

import orjson
import structlog
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, status
from pydantic import BaseModel, ValidationError

from . import __version__
from .asr import NoAsr, OpenAICompatibleAsr
from .config import settings
from .planner import NullPlanner, OpenAIPlanner
from .protocol import client_message
from .session import Session

log = structlog.get_logger()
app = FastAPI(title="Kartam gateway", version=__version__)

asr = (OpenAICompatibleAsr(settings.asr_url, settings.asr_model, settings.asr_api_key,
                           language=settings.asr_language or None)
       if settings.asr_url else NoAsr())
planner = (OpenAIPlanner(settings.planner_url, settings.planner_model,
                         settings.planner_api_key) if settings.planner_url
           else NullPlanner())


@app.get("/healthz")
async def healthz() -> dict:
    return {"ok": True, "version": __version__, "asr": type(asr).__name__,
            "planner": type(planner).__name__}


@app.websocket("/v1/session")
async def session_ws(ws: WebSocket, token: str | None = None) -> None:
    if settings.auth_token and token != settings.auth_token:
        await ws.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    await ws.accept()

    async def send(msg: BaseModel) -> None:
        await ws.send_text(msg.model_dump_json(exclude_none=True))

    session = Session(send, asr, planner, action_timeout=settings.action_timeout_s,
                      confirm_timeout=settings.confirm_timeout_s,
                      max_planner_steps=settings.max_planner_steps)
    try:
        while True:
            frame = await ws.receive()
            if frame["type"] == "websocket.disconnect":
                break
            if frame.get("bytes") is not None:
                session.on_audio(frame["bytes"])
                continue
            try:
                msg = client_message.validate_python(orjson.loads(frame["text"]))
            except (ValidationError, orjson.JSONDecodeError) as e:
                log.warning("bad_message", error=str(e)[:200])
                continue
            await session.on_message(msg)
    except WebSocketDisconnect:
        pass
    finally:
        await session._cancel_task()
