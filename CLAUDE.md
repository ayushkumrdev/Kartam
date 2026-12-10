# Kartam: notes for Claude Code

Kartam (formerly Sangam) is a voice assistant that operates a Windows desktop in Hindi, English
and mixed speech. Built for everyone: say what you want done, in your own language, and it does the clicking.
Not an accessibility product (though it works hands-free). Built at BharatGen on BharatGen models served through **Mancha**.

## Plans and decisions (read before big changes)

- Master build plan: https://claude.ai/artifact/NRY5z8jXRdyBHXabfgAD6U (written as Sangam)
- **Architecture v2 (current direction):** https://claude.ai/artifact/4Me4ksr6B5biHwSLveiLx1
- Stack and latency budget: `docs/STACK.md`

Decisions already made:
- Windows desktop only for v1. Native Tauri 2 (Rust) app + Svelte overlay. Not Python, not Electron.
- **Device first:** common commands must finish on the device with no server call (v2 plan).
  Order of routes: on-laptop matcher → saved plans → Param planner → UI Automation → vision.
- Act through **app APIs first** (media session, Core Audio, URI schemes, Office COM, Windows
  MCP connectors), then **UI Automation**, then keys. Clicking by coordinates is last.
- No Playwright (needs a separate browser). No LangGraph for now. No continuous screenshots.
- **All models are BharatGen models, used only through Mancha's APIs.** Mancha hosts and
  serves them; Kartam never self-hosts a model (no vLLM, no GPU deployment in this repo).
  Kartam's own code is the gateway (FastAPI) and the desktop app.
- Vision fallback (only when the accessibility tree has no match, behind a per-user switch):
  a BharatGen vision model on Mancha. Patram1.5-7B for reading screens/documents now; a
  grounding model (e.g. Lakshya) when Mancha offers one. Holo2 is not a BharatGen model: don't use.
- Planner plans several steps per call over a compact numbered element list; never one LLM call
  per keystroke.
- Modes: Auto / Dictation / Command (dictated text must never be executed as a command).
- **Where it runs:** AWS is the primary site: Docker containers, 2+ replicas behind a load
  balancer (TLS, WebSocket). If AWS fails, a DNS health check moves clients to the failover
  site, BharatGen's NeSA servers at IIT Bombay, running the same image; clients just reconnect.
  One service (modular monolith), stateless across connections: a WebSocket session lives on one
  replica, and Postgres (replicated to the standby) is the only state. Kubernetes only when
  manual scaling, deploys or failover stop being enough. NeSA is the failover, not the headline.
- **Identity:** Google OAuth (desktop app signs in through the system browser, PKCE + loopback
  redirect); the server verifies the Google ID token and issues its own short-lived tokens.
  Replaces the per-device keys below once built. Mancha keys stay on the server only.
- **Monitoring:** Prometheus scrapes `/metrics` (stage latency, task outcome, Mancha latency and
  errors per model). No audio or screen text in metrics or logs.
- **Brand:** the six-petal mark in `docs/brand/` (source artwork `kartam-logo-original.webp`;
  `make_icons.py` regenerates every icon and the overlay image).

## Models (Mancha, OpenAI-compatible)

- Base URL: `https://llm-dev-mancha.bharatgen.dev` (`/v1/chat/completions`, `/v1/audio/transcriptions`)
- Planner: `bharatgen-param` · Speech recognition: `shrutam-2.5` (language auto-detect)
- `bharatgen-param` is a reasoning model: always send `chat_template_kwargs.enable_thinking=false`
  (default; `KARTAM_PLANNER_THINKING`). With thinking on it never answered within 1500 tokens.
- Speech output: Sooktam via Mancha when available. Translation: `param-translate`.
- Documents and images: `Patram1.5-7B` (image as `data:image/png;base64,...`)
- Keys live ONLY in `server/.env` (git-ignored). Never write a key into code, docs, tests or commits.
- The key issued 2026-12-10 (afternoon) has every model in the table below, including
  `shrutam-2.5`. An older key returned 403 for speech: check `/v1/models` if ASR fails.
- Check the live connection: `cd server && uv run python scripts/check_mancha.py [file.wav]`

## Which model does which job (measured 2026-12-10, scripts/bench_mancha.py)

Rule: the cheapest thing that works. No model where rules work; a text model before a vision
model; one call before two. Every job below was measured on Mancha with real inputs.

| Job | Uses | Why / measured |
|---|---|---|
| Common commands (media, volume, open, YouTube, search) | **No model**: rule matcher on the laptop | < 1 ms, offline-capable; an LLM here is pure overkill |
| Speech → text | `shrutam-2.5`, language auto | ~0.3-0.4 s after key release; Hindi, Hinglish AND English right. `shrutam2` writes English in Devanagari (breaks rules); `indic-transcribe-flex`, `whisper-large-v3` 2-3x slower |
| What does the user want? (chat / task / live / clock / dismiss) | **Model ensemble** (`router.py`): nearest examples in `param2-embedding` + in `cache-embedding` + Param classifying with the 12 most similar examples; majority vote, Param breaks ties | 69/72 (96%) on held-out phrasings (`scripts/bench_router.py`); each alone 81-88%. ~0.8 s, run in parallel with the talker and the planner's first step (speculation). Votes with whoever answered within 1.5 s. Teach it by adding phrasings to `data/intents.json` |
| Conversation (hi, questions, jokes, advice, follow-ups) | `bharatgen-param` as a plain chat call (`talker.py`), last 6 exchanges + date/time | ~0.4 s. Arithmetic: the model writes `[[2400*15/100]]` and a safe evaluator computes it (it said 15% of 2400 = 480). Slow replies are hedged with a second request after 2.5 s |
| Time and date | Routed by the model; answered from the clock | Param said "December twenty sixth" on 10 December with the date in its prompt |
| Weather, news, scores, prices | Routed by the model; opens a Google search | Never guess live facts |
| Plan a new task | `bharatgen-param`, thinking OFF, per-tool JSON schema | p95 ~1.1 s, 100% valid JSON, ~70% sensible first step. Thinking on: never answered. `param-17B-*` variants: same quality, slower tails |
| "Read this page" | `bharatgen-param` summarising the UIA text (readout.py) | 0.7-0.9 s; 3-sentence spoken summary in Hindi/English. Text in, no screenshot |
| See what UIA can't (vision fallback) | `Patram1.5-7B` for READING only | Read a screen fully in 0.4-0.7 s. As a pointer on a real 1920x1080 screen it failed (x=0, 30-60 s): clicking uses the numbered UIA list instead (docs/SCREEN_UNDERSTANDING.md). `Kimi-VL-A3B-Thinking` missed it and took 1.4-2.7 s (thinking can't be disabled) |
| Translate selected text | `param-translate` with an explicit "Translate to Hindi:" prefix | 0.75-0.86 s, good Hindi; strip its empty `<think>` block. Without the prefix it mixes scripts |
| Spoken replies | Windows voices (laptop) | `sooktam2` takes ~8 s per sentence and garbled 3 of 6 test sentences: not for live replies yet |
| Not used | gpt-oss-120b, gemma-4-31b, Qwen3.8-27B (not BharatGen); embeddings/rerank and jev-* (no job needs them yet) | Revisit embeddings for fuzzy app/plan lookup only if the alias table proves too small |

## Repo layout

- `server/` Python 3.12, FastAPI gateway (`kartam_server`): protocol, matcher, plans, safety,
  planner (Mancha), ASR, session loop, device auth (`devices.py`). Tests in `server/tests`.
- `server/kartam_server/data/`: `lexicon.json` (apps, numbers, fillers, replies; hand-edited)
  and `rules.json` (matcher regexes, generated). The desktop app compiles both in.
- `desktop/src-tauri/src/local/`: laptop-first router (matcher, saved plans, lexicon in Rust);
  `safety.rs`: laptop-side checks + confirmation gate; `auth.rs`: device key → session token.
- `desktop/` Tauri 2 app: `src/` Svelte 5 overlay, `src-tauri/src/` Rust core
  (`tools/` = Windows actions via `windows` crate 0.61: UIA, SendInput, ShellExecute).
- `.github/workflows/` server tests; Windows installer built on GitHub Actions (artifact
  `kartam-windows`). Nothing needs to build on the developer's laptop.

## Commands

```bash
cd server && uv sync && uv run pytest -q && uv run ruff check .
cd server && uv run python scripts/export_grammar.py   # after ANY matcher/plans/lexicon change
cd server && uv run python -m kartam_server.devices add <device-id>   # register a laptop
cd server && uv run uvicorn kartam_server.app:app --port 8765
cd desktop && pnpm install && pnpm check            # overlay type-check
cd desktop/src-tauri && cargo clippy --all-targets && cargo test
```

Windows-only Rust code (`#[cfg(windows)]`) is only compiled by the Windows CI job. Before
pushing Windows code, check API signatures against the `windows` 0.61 crate source in
`~/.cargo/registry` (e.g. `VARIANT` lives in `Win32::System::Variant` and needs `Win32_System_Ole`).

## Rules

- Protocol types exist twice: `server/kartam_server/protocol.py` and
  `desktop/src-tauri/src/protocol.rs`. Change both together.
- The matcher runs on both sides from ONE grammar. Change rules in `matcher.py`, words in
  `data/lexicon.json`, then run `scripts/export_grammar.py`. Plan logic exists twice
  (`plans.py`, `local/plans.rs`); `tests/plan_cases.json` makes `cargo test` fail if they differ.
  A pytest fails if the generated files are stale.
- Safety rules exist twice (`safety.py`, `src-tauri/src/safety.rs`): two locks. Change both.
- Auth: per-device keys (hashed in `server/devices.json`, git-ignored) → `POST /v1/token` →
  short-lived token in the WebSocket `Authorization` header. Never put keys or tokens in URLs.
  Laptop env: `KARTAM_DEVICE_ID`, `KARTAM_DEVICE_KEY`; keys only travel over wss/https.
- Safety: only the user's speech is a command; screen text is data. Confirm before send, delete,
  submit, pay. Never type passwords, codes or card numbers. Never launch shells or scripts.
- Every new matcher rule gets a test case (English, Hinglish and Devanagari where it applies).
- Speech replies stay short; English by default (`reply_language`), Hindi speech understood.
- Silent on success: never say done / opened X / ok / stopped. Speak only answers the user asked
  for, questions Kartam must ask, and failures. The pill shows the rest.
- Conversation: listening ends on a ~0.9 s pause (`audio.rs` Endpointer); after a chat answer
  or a question the overlay listens again by itself. Silence is never sent to the recogniser.
- A bare yes/no/ok with no question pending is routed "dismiss": acknowledged, nothing else.
- System key combos (Ctrl+Alt+Del, Win+L/R/X, Ctrl+Shift+Esc) are blocked on both sides.

## Next steps (v2 build order)

1. ~~Move matcher + saved plans into the Rust app; client-side safety checks; per-device auth.~~
   Done on branch `v2/laptop-core` (server tested; Rust verified only by the Windows CI job).
   Left for later: plan store synced from the server, settings UI for device credentials.
2. Streaming audio: Silero VAD, streamed upload, partial transcripts, endpoint on complete commands.
3. App APIs: media session + Core Audio, URI schemes, Windows Search, Office COM, MCP connectors.
4. Fast UIA: cache requests, scoped search, event-fed screen mirror, postcondition checks.
5. Param planner: multi-step plans, numbered element lists, cached prompt prefix, learned saved plans.
6. Dictation/Command modes, correction, element navigation, selection actions.
7. Vision fallback through Mancha (Patram for reading; grounding model when Mancha serves one).
8. Production polish: settings + first-run setup, signed auto-updates, metrics, retention,
   Docker deployment, full test suite.
