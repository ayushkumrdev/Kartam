"""Score the intent router on held-out phrasings: uv run python scripts/bench_router.py

Uses the live Mancha models from server/.env. Prints accuracy, latency and every miss.
"""

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kartam_server.config import settings  # noqa: E402
from kartam_server.router import EnsembleRouter  # noqa: E402

CASES = json.loads((Path(__file__).parents[1] / "tests" / "router_cases.json")
                   .read_text(encoding="utf-8"))["cases"]


async def main() -> None:
    r = EnsembleRouter(settings.planner_url, settings.planner_api_key,
                       settings.router_model or settings.planner_model)
    await r.warm()
    sem = asyncio.Semaphore(4)

    async def one(text: str):
        async with sem:
            return await r.route(text)

    results = await asyncio.gather(*(one(t) for t, _ in CASES))
    right = sum(res.intent == want for res, (_, want) in zip(results, CASES, strict=True))
    ms = sorted(res.ms for res in results)
    print(f"router: {right}/{len(CASES)} ({100 * right / len(CASES):.0f}%) "
          f"p50 {ms[len(ms) // 2]} ms, p95 {ms[int(len(ms) * 0.95)]} ms")
    for res, (text, want) in zip(results, CASES, strict=True):
        if res.intent != want:
            print(f"  miss: {text!r} -> {res.intent} (want {want}) votes={res.votes}")


asyncio.run(main())
