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
| Models | **Any model Mancha serves (BharatGen or not), through its OpenAI-compatible API only.** Mancha hosts and scales them; Kartam self-hosts nothing | One platform, one key; each job's model picked by measurement |
| Planner | **Param** (`bharatgen-param`) via Mancha, **structured outputs** (JSON schema), thinking off; `gemma-4-31b`, then `Qwen3.8-27B` when Param fails (`models.py`) | The planner can only emit valid tool calls from the fixed set; a model going down on Mancha does not stop Kartam (2026-12-11 Param stopped answering; Gemma scored 20/20 on the planner cases) |
| Vision | **Patram1.5-7B** via Mancha (`Qwen3.8-27B` as backup): reads screens and points (0-1000 coordinates); OmniParser v2 requested from Mancha only if Patram falls short as a parser | Only called when UIA and OCR have no match |
| Speech recognition | **Indic Conformer** (`indic-transcribe-flex`) via Mancha (`/v1/audio/transcriptions`), called pinned to the user's language and to English at once; the matcher picks the transcript; Shrutam 2.5 only if both calls fail | Indian languages and mixed speech; 35/40 test commands right vs 22/40 for Shrutam on auto (2026-12-11) |
| Text-to-speech | Windows voices today. **Sooktam** (`sooktam2`) is not fit for live replies yet: no streaming, 3.4-8.8 s per line, English unusable, some Hindi garbled (2026-12-11); maybe for fixed Hindi phrases recorded once and checked | Most replies cost no model call |
| Storage | **Postgres** (saved plans, consented command logs); SQLite in dev | One boring database |
| Serving | Gateway in Docker on any CPU server; models on Mancha | No GPUs to run |
| Observability | OpenTelemetry traces + Prometheus + Grafana, `structlog` JSON logs | Per-route latency and Mancha calls per command from day one |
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
Laptop (Windows)                    Kartam gateway (CPU)          Mancha (model APIs)
────────────────                    ────────────────────          ───────────────────
Tauri app                           FastAPI                        Indic Conformer  speech → text
 ├ overlay (Svelte)     WebSocket    ├ session + router   HTTPS    Param    planner
 ├ hotkey / wake word  ◀─────────▶   ├ planner client   ────────▶  Patram   screens, documents, pointing
 ├ mic + Silero VAD                  ├ ASR client                  Sooktam  text → speech
 ├ matcher + saved plans (local)     ├ safety checks               param-translate
 ├ safety checks (local)             └ device auth
 ├ UI Automation (find / read)
 └ SendInput / ShellExecute (act)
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
