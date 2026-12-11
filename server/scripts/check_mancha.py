"""Check that Kartam can reach Mancha with the keys in server/.env.

Run on a machine that can reach Mancha:
    cd server && uv run python scripts/check_mancha.py [path/to/command.wav]
"""

import asyncio
import sys
import time

import httpx

from kartam_server.asr import OpenAICompatibleAsr
from kartam_server.config import settings
from kartam_server.planner import OpenAIPlanner, PlannerContext

# The user's language: the first of KARTAM_ASR_LANGUAGES ("hi,en" -> "hi").
ASR_LANGUAGE = settings.asr_languages.split(",")[0].strip() or None


async def main() -> int:
    if not (settings.planner_url and settings.planner_api_key != "EMPTY"):
        print("Set KARTAM_PLANNER_URL and KARTAM_PLANNER_API_KEY in server/.env first.")
        return 1
    ok = True
    base = settings.planner_url.rstrip("/")
    headers = {"Authorization": f"Bearer {settings.planner_api_key}"}

    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.get(f"{base}/v1/models", headers=headers)
        print(f"models: HTTP {r.status_code}")
        if r.is_success:
            print("  ", ", ".join(m.get("id", "?") for m in r.json().get("data", [])))

    planner = OpenAIPlanner(settings.planner_url, settings.planner_model,
                            settings.planner_api_key, timeout=30)
    for cmd in ["YouTube kholo aur Arijit Singh search karo", "Download my electricity bill"]:
        t = time.perf_counter()
        try:
            a = await planner.next_action(PlannerContext(command=cmd, reply_language="hi"))
            ms = (time.perf_counter() - t) * 1000
            print(f"planner {settings.planner_model}: {cmd!r} -> {a.tool.value} {a.args} "
                  f"({ms:.0f} ms, structured={planner.structured})")
        except Exception as e:  # noqa: BLE001
            ok = False
            print(f"planner FAILED for {cmd!r}: {e}")

    if len(sys.argv) > 1:
        asr = OpenAICompatibleAsr(settings.asr_url or settings.planner_url, settings.asr_model,
                                  settings.asr_api_key, language=ASR_LANGUAGE or None,
                                  timeout=30)
        with open(sys.argv[1], "rb") as f:
            audio = f.read()
        t = time.perf_counter()
        try:
            r = await asr.client.post(
                "/v1/audio/transcriptions",
                files={"file": ("audio.wav", audio, "audio/wav")},
                data={"model": settings.asr_model,
                      **({"language": ASR_LANGUAGE} if ASR_LANGUAGE else {})})
            r.raise_for_status()
            ms = (time.perf_counter() - t) * 1000
            print(f"asr {settings.asr_model}: {r.json().get('text')!r} ({ms:.0f} ms)")
        except Exception as e:  # noqa: BLE001
            ok = False
            print(f"asr FAILED: {e}")
    else:
        print("asr: skipped (pass a .wav file to test Shrutam)")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
