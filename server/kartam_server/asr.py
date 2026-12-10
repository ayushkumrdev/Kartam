"""Speech recognition engines. The bake-off picks one; the rest of the server doesn't care."""

from __future__ import annotations

import io
import wave
from typing import Protocol

import httpx


class AsrEngine(Protocol):
    async def transcribe(self, audio: bytes, codec: str, sample_rate: int) -> str: ...


class NoAsr:
    async def transcribe(self, audio: bytes, codec: str, sample_rate: int) -> str:
        raise RuntimeError("Speech recognition is not configured on this server")


def pcm16_to_wav(pcm: bytes, sample_rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm)
    return buf.getvalue()


class OpenAICompatibleAsr:
    """Any server exposing /v1/audio/transcriptions: vLLM (Whisper), faster-whisper-server,
    Mancha (Shrutam), or our own wrapper around IndicConformer."""

    def __init__(self, base_url: str, model: str, api_key: str = "EMPTY", timeout: float = 10.0,
                 language: str | None = None, transport: httpx.AsyncBaseTransport | None = None):
        self.model = model
        self.language = language  # e.g. "hi"; None lets the model detect it
        self.client = httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=timeout,
                                        headers={"Authorization": f"Bearer {api_key}"},
                                        transport=transport)

    async def transcribe(self, audio: bytes, codec: str, sample_rate: int) -> str:
        if codec == "pcm16":
            data, name, mime = pcm16_to_wav(audio, sample_rate), "audio.wav", "audio/wav"
        else:
            data, name, mime = audio, "audio.ogg", "audio/ogg"
        r = await self.client.post(
            "/v1/audio/transcriptions",
            files={"file": (name, data, mime)},
            data={"model": self.model, "temperature": "0",
                  **({"language": self.language} if self.language else {})},
        )
        r.raise_for_status()
        return r.json()["text"].strip()
