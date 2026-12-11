"""Seeing beyond the accessibility tree: a vision model on Mancha points at what the user
named, in a picture of the window the device sends (only with the user's vision switch on).

Measured 2026-12-11 on a real File Explorer window (1918x1018): Patram1.5-7B hit 5/5 targets,
two icon-only buttons included, in 1.2-2.2 s, when its answer is read as 0-1000 coordinates
(read as pixels it looked broken). Qwen3.8-27B also 5/5 (~2.4 s): the backup.
The wording matters (2026-12-11, synthetic bill screen, 5 targets and one that isn't there):
"Find: X ... normalised to 0-1000" gave Patram 2/5 (it answers {"x": 0, "y": 0} when unsure);
"Where is X? ... the centre of it, on a 0-1000 scale" 5/5, and with "if it is not there, reply
-1" both models also said so for the missing one (without it Patram pointed at the middle).
Thinking off: Qwen returns no content with it on. 0.5-1.1 s.
The picture is used for this one call: never stored, never logged.
"""

from __future__ import annotations

import json
import re
from typing import Protocol

import httpx
import structlog

from .models import ModelChain, post_chat

log = structlog.get_logger()

_PROMPT = ('Where is {what} in this screenshot? Reply only JSON {{"x": <int>, "y": <int>}}: '
           "the centre of it, on a 0-1000 scale of the image width (x) and height (y). If it is "
           'not there, reply {{"x": -1, "y": -1}}.')
_JSON = re.compile(r"\{[^{}]*\}")


class Pointer(Protocol):
    async def point(self, image_png_b64: str, what: str) -> tuple[int, int] | None: ...


class NoPointer:
    """No vision model configured: nothing is ever found by sight."""

    async def point(self, image_png_b64: str, what: str) -> tuple[int, int] | None:
        return None


def parse_point(content: str) -> tuple[int, int] | None:
    """x, y on the 0-1000 scale from a model reply, or None if it gave none or said not found.
    Takes the last JSON object: some models think out loud first."""
    found = _JSON.findall(content or "")
    if not found:
        return None
    try:
        data = json.loads(found[-1])
        x, y = round(float(data["x"])), round(float(data["y"]))
    except (ValueError, KeyError, TypeError):
        return None
    # (0, 0) is how Patram says "no idea" with a weaker prompt; nothing is clicked there.
    if not (0 <= x <= 1000 and 0 <= y <= 1000) or (x, y) == (0, 0):
        return None
    return x, y


class ManchaPointer:
    def __init__(self, base_url: str, api_key: str, chain: ModelChain, timeout: float = 15.0,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.chain = chain
        self.client = httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=timeout,
                                        headers={"Authorization": f"Bearer {api_key}"},
                                        transport=transport)

    async def point(self, image_png_b64: str, what: str) -> tuple[int, int] | None:
        body = {
            "temperature": 0,
            "max_tokens": 60,
            "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "user", "content": [
                {"type": "image_url",
                 "image_url": {"url": "data:image/png;base64," + image_png_b64}},
                {"type": "text", "text": _PROMPT.format(what=what[:200])},
            ]}],
        }
        try:
            r = await post_chat(self.client, self.chain, body, try_timeout=6.0)
            r.raise_for_status()
            content = r.json()["choices"][0]["message"]["content"] or ""
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as e:
            log.warning("vision_failed", error=type(e).__name__)
            return None
        return parse_point(content)
