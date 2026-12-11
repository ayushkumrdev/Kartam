"""Benchmark Kartam's BharatGen models on Mancha: quality and latency, with the real clients.

    cd server && uv run python scripts/bench_mancha.py                 # planner + Patram
    cd server && uv run python scripts/bench_mancha.py --audio DIR     # + Shrutam on DIR/*.wav
    cd server && uv run python scripts/bench_mancha.py --out report.json

Planner: every command in tests/planner_bench.json (Hindi, Hinglish, English) goes to Param
through Kartam's own OpenAIPlanner. Scored on: a valid action at all, a sensible first tool
(`ok_tools`), and latency (target: under 1.5 s per call).
Speech: each DIR/name.wav with a DIR/name.txt reference is transcribed by Shrutam and scored
by character error rate (CER). Patram: reads a generated screen and must find its text.
Run it whenever Mancha updates a model, and compare the JSON reports.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import io
import json
import statistics
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kartam_server.asr import OpenAICompatibleAsr  # noqa: E402
from kartam_server.config import settings  # noqa: E402
from kartam_server.planner import OpenAIPlanner, PlannerContext, parse_action  # noqa: E402

# The user's language: the first of KARTAM_ASR_LANGUAGES ("hi,en" -> "hi").
ASR_LANGUAGE = settings.asr_languages.split(",")[0].strip() or None

PLANNER_TARGET_MS = 1500
VISION_MODEL = settings.vision_model


def pct(values: list[float], p: float) -> float:
    if not values:
        return float("nan")
    s = sorted(values)
    return s[min(len(s) - 1, round(p / 100 * (len(s) - 1)))]


def cer(ref: str, hyp: str) -> float:
    """Character error rate: edit distance / reference length, ignoring case and spaces."""
    a, b = "".join(ref.lower().split()), "".join(hyp.lower().split())
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1] / max(1, len(a))


async def bench_planner(concurrency: int) -> dict:
    cases = json.loads((ROOT / "tests" / "planner_bench.json").read_text("utf-8"))["cases"]
    planner = OpenAIPlanner(settings.planner_url, settings.planner_model,
                            settings.planner_api_key, timeout=30,
                            thinking=settings.planner_thinking)
    sem = asyncio.Semaphore(concurrency)

    async def one(case: dict) -> dict:
        async with sem:
            ctx = PlannerContext(command=case["text"], reply_language=case["lang"])
            t = time.perf_counter()
            try:
                content = await planner._call(ctx)
                ms = (time.perf_counter() - t) * 1000
                try:
                    action = parse_action(content)
                except Exception as e:  # noqa: BLE001
                    return {**case, "ms": ms, "valid": False, "error": f"unparsable: {e}"[:160]}
                return {**case, "ms": ms, "valid": True, "tool": action.tool.value,
                        "args": action.args, "say": action.say,
                        "sensible": action.tool.value in case["ok_tools"]}
            except Exception as e:  # noqa: BLE001
                return {**case, "ms": (time.perf_counter() - t) * 1000, "valid": False,
                        "error": f"{type(e).__name__}: {e}"[:160]}

    results = await asyncio.gather(*(one(c) for c in cases))
    ms = [r["ms"] for r in results if r["valid"]]
    return {
        "model": settings.planner_model,
        "thinking": settings.planner_thinking,
        "cases": results,
        "valid_rate": sum(r["valid"] for r in results) / len(results),
        "sensible_rate": sum(r.get("sensible", False) for r in results) / len(results),
        "p50_ms": pct(ms, 50), "p95_ms": pct(ms, 95),
        "under_target_rate": sum(m <= PLANNER_TARGET_MS for m in ms) / len(results),
    }


async def bench_asr(audio_dir: Path) -> dict:
    asr = OpenAICompatibleAsr(settings.asr_url or settings.planner_url, settings.asr_model,
                              settings.asr_api_key, language=ASR_LANGUAGE or None,
                              timeout=60)
    results = []
    for wav in sorted(audio_dir.glob("*.wav")):
        ref_file = wav.with_suffix(".txt")
        ref = ref_file.read_text("utf-8").strip() if ref_file.exists() else None
        data = wav.read_bytes()
        t = time.perf_counter()
        try:
            r = await asr.client.post(
                "/v1/audio/transcriptions",
                files={"file": (wav.name, data, "audio/wav")},
                data={"model": settings.asr_model,
                      **({"language": ASR_LANGUAGE} if ASR_LANGUAGE else {})})
            ms = (time.perf_counter() - t) * 1000
            if r.status_code != 200:
                results.append({"file": wav.name, "ok": False, "ms": ms,
                                "error": f"HTTP {r.status_code}: {r.text[:160]}"})
                continue
            hyp = r.json().get("text", "")
            results.append({"file": wav.name, "ok": True, "ms": ms, "text": hyp, "ref": ref,
                            "cer": cer(ref, hyp) if ref else None})
        except Exception as e:  # noqa: BLE001
            results.append({"file": wav.name, "ok": False, "error": str(e)[:160]})
    ok = [r for r in results if r["ok"]]
    cers = [r["cer"] for r in ok if r.get("cer") is not None]
    return {"model": settings.asr_model, "language": ASR_LANGUAGE, "cases": results,
            "ok_rate": len(ok) / len(results) if results else 0,
            "mean_cer": statistics.mean(cers) if cers else None,
            "p50_ms": pct([r["ms"] for r in ok], 50), "p95_ms": pct([r["ms"] for r in ok], 95)}


def _screen_png() -> tuple[bytes, list[str]]:
    """A small fake app window with Hindi and English text, made without extra libraries."""
    try:
        from PIL import Image, ImageDraw, ImageFont  # optional
    except ImportError:
        return b"", []
    img = Image.new("RGB", (900, 360), "white")
    d = ImageDraw.Draw(img)
    font = None
    for name in ("Nirmala.ttc", "NirmalaUI.ttf", "arial.ttf"):
        try:
            font = ImageFont.truetype(name, 28)
            break
        except OSError:
            continue
    font = font or ImageFont.load_default()
    d.rectangle((0, 0, 900, 50), fill="#1f6feb")
    d.text((20, 10), "Electricity Bill - Account 40213", fill="white", font=font)
    d.text((20, 90), "Amount due: Rs. 1,842", fill="black", font=font)
    d.text((20, 140), "Due date: 18 Dec 2026", fill="black", font=font)
    d.rectangle((20, 220, 260, 280), outline="black", width=3)
    d.text((40, 232), "Download PDF", fill="black", font=font)
    d.rectangle((300, 220, 540, 280), outline="black", width=3)
    d.text((320, 232), "Pay now", fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue(), ["1,842", "download", "pay"]


async def bench_vision() -> dict:
    png, expect = _screen_png()
    if not png:
        return {"skipped": "install Pillow to test Patram (uv run --with pillow ...)"}
    url = f"data:image/png;base64,{base64.b64encode(png).decode()}"
    prompt = ("This is a screenshot of a Windows app. List the amount due and every button "
              "you can see, briefly.")
    auth = {"Authorization": f"Bearer {settings.planner_api_key}"}
    async with httpx.AsyncClient(base_url=settings.planner_url.rstrip("/"), timeout=60,
                                 headers=auth) as c:
        t = time.perf_counter()
        r = await c.post("/v1/chat/completions", json={
            "model": VISION_MODEL, "temperature": 0, "max_tokens": 200,
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": url}}]}]})
        ms = (time.perf_counter() - t) * 1000
    if r.status_code != 200:
        return {"model": VISION_MODEL, "ok": False, "ms": ms,
                "error": f"HTTP {r.status_code}: {r.text[:160]}"}
    text = r.json()["choices"][0]["message"]["content"] or ""
    found = [e for e in expect if e.lower() in text.lower()]
    return {"model": VISION_MODEL, "ok": True, "ms": ms, "reply": text,
            "found": found, "recall": len(found) / len(expect)}


def report(res: dict) -> None:
    p = res["planner"]
    print(f"\nPLANNER {p['model']} (thinking={'on' if p['thinking'] else 'off'})")
    for c in p["cases"]:
        mark = "OK " if c.get("sensible") else ("?? " if c["valid"] else "ERR")
        what = (f"{c['tool']} {json.dumps(c['args'], ensure_ascii=False)[:70]}" if c["valid"]
                else c["error"])
        print(f"  {mark} {c['ms']:6.0f} ms  {c['text'][:44]:44}  {what}")
    print(f"  valid {p['valid_rate']:.0%} · sensible first step {p['sensible_rate']:.0%} · "
          f"p50 {p['p50_ms']:.0f} ms · p95 {p['p95_ms']:.0f} ms · "
          f"under {PLANNER_TARGET_MS} ms {p['under_target_rate']:.0%}")
    v = res["vision"]
    print(f"\nVISION {v.get('model', '')}")
    if "skipped" in v:
        print("  skipped:", v["skipped"])
    elif v["ok"]:
        print(f"  {v['ms']:.0f} ms · found {v['found']} (recall {v['recall']:.0%})")
        print("  " + v["reply"].strip().replace("\n", "\n  ")[:500])
    else:
        print("  FAILED", v["error"])
    a = res.get("asr")
    print(f"\nSPEECH {settings.asr_model}")
    if not a:
        print("  skipped: pass --audio DIR with name.wav + name.txt pairs")
    else:
        for c in a["cases"]:
            print(f"  {'OK ' if c['ok'] else 'ERR'} {c['file']}: "
                  f"{c.get('text') or c.get('error')}"
                  + (f"  (CER {c['cer']:.0%})" if c.get("cer") is not None else ""))
        if a["mean_cer"] is not None:
            print(f"  mean CER {a['mean_cer']:.0%} · p50 {a['p50_ms']:.0f} ms")


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--audio", type=Path, help="folder of .wav files (+ .txt references)")
    ap.add_argument("--out", type=Path, help="write the full report as JSON")
    ap.add_argument("--concurrency", type=int, default=4)
    args = ap.parse_args()
    if not (settings.planner_url and settings.planner_api_key != "EMPTY"):
        print("Set KARTAM_PLANNER_URL and KARTAM_PLANNER_API_KEY in server/.env first.")
        return 1
    res = {"when": time.strftime("%Y-%m-%d %H:%M:%S"),
           "planner": await bench_planner(args.concurrency),
           "vision": await bench_vision()}
    if args.audio:
        res["asr"] = await bench_asr(args.audio)
    report(res)
    if args.out:
        args.out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\nreport: {args.out}")
    return 0 if res["planner"]["valid_rate"] == 1 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
