"""Gateway: one WebSocket per desktop session.

Run:  uv run uvicorn kartam_server.app:app --host 0.0.0.0 --port 8765
"""

from __future__ import annotations

import contextlib
import secrets
import sys
from pathlib import Path

import orjson
import structlog
from fastapi import FastAPI, Header, HTTPException, Response, WebSocket, WebSocketDisconnect, status
from pydantic import BaseModel, ValidationError

from . import __version__
from .asr import build_asr
from .config import settings
from .devices import DeviceRegistry, TokenSigner, bearer
from .metrics import SESSIONS, render
from .models import ModelChain
from .planner import NullPlanner, OpenAIPlanner
from .protocol import client_message
from .readout import ParamSummarizer, RawText
from .router import EnsembleRouter, FixedRouter
from .session import Session
from .talker import NoTalker, ParamTalker
from .translate import ManchaTranslator, NoTranslator
from .vision import ManchaPointer, NoPointer

# Logs carry Hindi command text. On a Windows console (cp1252) printing it raised
# UnicodeEncodeError and killed the command, so always write logs as UTF-8.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

log = structlog.get_logger()


asr = build_asr(settings.asr_url, settings.asr_api_key, settings.asr_model,
                settings.asr_languages, settings.asr_fallback_model, settings.asr_timeout_s)
# One chain per primary model, shared, so a model that failed for the planner is skipped by
# chat and summaries too.
def _names(csv: str) -> list[str]:
    """"gemma-4-31b, Qwen3.8-27B" → ["gemma-4-31b", "Qwen3.8-27B"]."""
    return [m.strip() for m in csv.split(",") if m.strip()]


_fallbacks = _names(settings.text_fallback_models)
_chat_model = settings.chat_model or settings.planner_model
text_models = ModelChain([settings.planner_model, *_fallbacks])
chat_models = (text_models if _chat_model == settings.planner_model
               else ModelChain([_chat_model, *_fallbacks]))
planner = (OpenAIPlanner(settings.planner_url, settings.planner_model,
                         settings.planner_api_key, thinking=settings.planner_thinking,
                         chain=text_models)
           if settings.planner_url else NullPlanner())
talker = (ParamTalker(settings.planner_url, _chat_model, settings.planner_api_key,
                      chain=chat_models) if settings.planner_url else NoTalker())
_router_model = settings.router_model or settings.planner_model
router = (EnsembleRouter(settings.planner_url, settings.planner_api_key, _router_model,
                         chain=(text_models if _router_model == settings.planner_model
                                else ModelChain([_router_model, *_fallbacks])))
          if settings.planner_url else FixedRouter())
pointer = (ManchaPointer(settings.planner_url, settings.planner_api_key,
                         ModelChain([settings.vision_model,
                                     *_names(settings.vision_fallback_models)]))
           if settings.planner_url else NoPointer())
translator = (ManchaTranslator(settings.planner_url, settings.planner_api_key,
                               ModelChain([settings.translate_model, *_fallbacks]))
              if settings.planner_url else NoTranslator())
summarizer = (ParamSummarizer(settings.planner_url, settings.planner_model,
                              settings.planner_api_key, chain=text_models)
              if settings.planner_url else RawText())

devices = DeviceRegistry(Path(settings.devices_file)) if settings.devices_file else None
signer = TokenSigner(
    settings.token_secret.encode() if settings.token_secret else secrets.token_bytes(32),
    settings.token_ttl_s,
)
if devices is None:
    log.warning("auth_disabled", hint="set KARTAM_DEVICES_FILE outside local development")


class TokenReply(BaseModel):
    token: str
    expires_in: int


@contextlib.asynccontextmanager
async def lifespan(_: FastAPI):
    # Embed the router's examples before the first user speaks, not during their command.
    if isinstance(router, EnsembleRouter):
        try:
            await router.warm()
        except Exception as e:  # noqa: BLE001 — the router warms itself again on first use
            log.warning("router_warm_failed", error=str(e)[:200])
    yield


app = FastAPI(title="Kartam gateway", version=__version__, lifespan=lifespan)


@app.post("/v1/token")
async def issue_token(authorization: str | None = Header(None),
                      x_kartam_device: str | None = Header(None)) -> TokenReply:
    """Trade a device key for a short-lived session token."""
    if devices is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "auth is not enabled on this server")
    key = bearer(authorization)
    if not (x_kartam_device and key and devices.verify(x_kartam_device, key)):
        log.warning("token_denied", device=x_kartam_device)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "unknown or revoked device")
    token, ttl = signer.issue(x_kartam_device)
    return TokenReply(token=token, expires_in=ttl)


@app.get("/metrics")
async def metrics() -> Response:
    """For Prometheus, from inside the network only (see metrics.py)."""
    body, content_type = render()
    return Response(body, media_type=content_type)


@app.get("/healthz")
async def healthz() -> dict:
    return {"ok": True, "version": __version__, "asr": type(asr).__name__,
            "planner": type(planner).__name__, "auth": devices is not None}


@app.websocket("/v1/session")
async def session_ws(ws: WebSocket) -> None:
    device = None
    if devices is not None:
        tok = signer.verify(bearer(ws.headers.get("authorization")) or "")
        if tok is None:
            await ws.close(code=status.WS_1008_POLICY_VIOLATION)
            return
        device = tok.device
    await ws.accept()
    log.info("session_open", device=device)
    SESSIONS.inc()

    async def send(msg: BaseModel) -> None:
        await ws.send_text(msg.model_dump_json(exclude_none=True))

    session = Session(send, asr, planner, action_timeout=settings.action_timeout_s,
                      confirm_timeout=settings.confirm_timeout_s,
                      max_planner_steps=settings.max_planner_steps, summarizer=summarizer,
                      talker=talker, router=router,
                      route_timeout=settings.route_timeout_s,
                      speculate=settings.speculate_planner, pointer=pointer,
                      translator=translator)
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
        SESSIONS.dec()
        await session._cancel_task()
