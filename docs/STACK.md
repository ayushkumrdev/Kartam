# Kartam tech stack

Decisions for v1 (Windows desktop, Hindi + English + mixed speech). Each choice is picked for
three things, in this order: **latency**, **reliability**, **cost**.

## At a glance

| Layer | Choice | Why |
|---|---|---|
| Desktop shell | **Tauri 2** (Rust core) | ~10 MB installer, ~30 MB RAM idle vs ~150 MB+ for Electron; native Windows APIs from Rust |
| Overlay UI | **Svelte 5 + TypeScript + Vite** | Smallest runtime of the mainstream UI frameworks; no virtual DOM; fast first paint |
| Windows control | `windows` crate: **UI Automation**, `SendInput`, `ShellExecuteW` | First-party Microsoft bindings; UIA is what NVDA/Narrator use, so it works alongside them |
| Audio capture | `cpal` (WASAPI) at 16 kHz mono | Low-latency native capture |
| Voice detection | **Silero VAD** (ONNX) via `ort`, on the laptop | Trims silence before upload; ~1 ms per 30 ms frame on CPU |
| Audio codec | **Opus** 24 kbps, 20 ms frames, streamed while the user speaks | ~10x smaller than raw PCM; ASR starts before the user stops |
| Screenshots | `xcap` (active window only) + `image` → WebP, longest side 1280 | Only when the accessibility tree fails |
| Transport | **One WebSocket** per session (`tokio-tungstenite`), TLS | Binary frames = audio, text frames = JSON messages; no per-command handshake |
| Gateway / router | **Python 3.12, FastAPI, uvicorn + uvloop, pydantic v2, orjson** | Same language as the ML stack; async; typed protocol |
| Command matcher | Rules (regex grammar, Devanagari + Roman) → later a small classifier (MuRIL / IndicBERT) | < 10 ms, no GPU, handles ~70% of commands |
| Planner | **Param2-17B** (2.4B active) on **vLLM**, OpenAI-compatible API, **structured outputs** (JSON schema) | The planner can only emit valid tool calls from the fixed set |
| Vision (grounding) | **Holo2-8B** on vLLM until month 4, then **Lakshya** (35B-A3B) | Only called when UIA has no match |
| Speech recognition | Pluggable `AsrEngine`: **IndicConformer** (NeMo), **Whisper-turbo** (faster-whisper / CTranslate2, int8), **Shrutam** | Bake-off on 500 of our own recordings picks the winner |
| Text-to-speech | **Pre-recorded clips** for common replies + **Indic Parler-TTS** for new sentences | Most replies cost zero GPU |
| Storage | **Postgres** (saved plans, consented command logs); SQLite in dev | One boring database |
| Serving | Docker on the H100 nodes, FP8 weights, continuous batching (vLLM) | Max users per GPU |
| Observability | OpenTelemetry traces + Prometheus + Grafana, `structlog` JSON logs | Per-route latency and GPU-seconds from day one |
| Tooling | `uv` (Python), `cargo`, `pnpm`, `ruff`, `pytest`, `clippy` | Fast, reproducible |
| CI | GitHub Actions: `windows-latest` builds the signed `.msi`/`.exe`; Linux runs server tests | Nothing is built on the developer laptop |

## Latency budget for a simple command (target < 1 s)

Measured from the moment the user stops speaking.

| Step | Budget |
|---|---|
| End-of-speech detection (VAD hangover) | 300 ms |
| ASR final result (audio already streamed) | 200 ms |
| Network round trip | 100 ms |
| Command matcher + router | 10 ms |
| Action on the desktop (key press / launch) | 50 ms |
| Earcon + overlay update | 20 ms |
| **Total** | **~680 ms** |

## Where things run

```
Laptop (Windows)                         BharatGen H100 cluster
────────────────                         ──────────────────────
Tauri app                                Gateway (FastAPI, CPU)
 ├ overlay (Svelte)          WebSocket    ├ ASR service      (GPU)
 ├ hotkey / wake word   ◀─────────────▶   ├ command matcher  (CPU)
 ├ mic + Silero VAD + Opus                ├ saved plans      (Postgres)
 ├ UI Automation (find / read)            ├ planner: Param2  (vLLM, GPU)
 └ SendInput / ShellExecute (act)         ├ vision: Holo2→Lakshya (vLLM, GPU)
                                          └ TTS              (GPU)
```

The server **decides**, the laptop **acts**. Every action the server sends comes back as an
observation (did it work, what is on screen now), so the server can check each step.

## Repository layout

```
kartam/
├ docs/            STACK.md, PROTOCOL.md
├ server/          Python package kartam_server (gateway, matcher, router, planner, safety)
├ desktop/         Tauri app: src/ (Svelte overlay), src-tauri/ (Rust core and tools)
└ .github/workflows/
```
