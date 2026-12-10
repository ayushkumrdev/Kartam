# Kartam: notes for Claude Code

Kartam (formerly Sangam) is a voice assistant that operates a Windows desktop in Hindi, English
and mixed speech. Built first for blind, low-vision and motor-impaired users, then for everyone
who wants work done faster. Built at BharatGen on BharatGen models served through **Mancha**.

## Plans and decisions (read before big changes)

- Master build plan: https://claude.ai/artifact/NRY5z8jXRdyBHXabfgAD6U (written as Sangam)
- **Architecture v2 (current direction):** https://claude.ai/artifact/4Me4ksr6B5biHwSLveiLx1
- Stack and latency budget: `docs/STACK.md`

Decisions already made:
- Windows desktop only for v1. Native Tauri 2 (Rust) app + Svelte overlay. Not Python, not Electron.
- **Laptop first:** common commands must finish on the laptop with no server call (v2 plan).
  Order of routes: on-laptop matcher → saved plans → Param planner → UI Automation → vision.
- Act through **app APIs first** (media session, Core Audio, URI schemes, Office COM, Windows
  MCP connectors), then **UI Automation**, then keys. Clicking by coordinates is last.
- No Playwright (needs a separate browser). No LangGraph for now. No continuous screenshots.
- Vision fallback = **Holo2-4B** (Apache 2.0), only when the accessibility tree has no match,
  behind a per-user switch. Not before GPU access arrives. Holo2-30B is research-only: don't use.
- Planner plans several steps per call over a compact numbered element list; never one LLM call
  per keystroke.
- Modes: Auto / Dictation / Command (dictated text must never be executed as a command).

## Models (Mancha, OpenAI-compatible)

- Base URL: `https://llm-dev-mancha.bharatgen.dev` (`/v1/chat/completions`, `/v1/audio/transcriptions`)
- Planner: `bharatgen-param` · Speech recognition: `shrutam-2.5` (`language="hi"`)
- Documents and images: `Patram1.5-7B` (image as `data:image/png;base64,...`)
- Keys live ONLY in `server/.env` (git-ignored). Never write a key into code, docs, tests or commits.
- Check the live connection: `cd server && uv run python scripts/check_mancha.py [file.wav]`

## Repo layout

- `server/` Python 3.12, FastAPI gateway (`kartam_server`): protocol, matcher, plans, safety,
  planner (Mancha), ASR, session loop. Tests in `server/tests`.
- `desktop/` Tauri 2 app: `src/` Svelte 5 overlay, `src-tauri/src/` Rust core
  (`tools/` = Windows actions via `windows` crate 0.61: UIA, SendInput, ShellExecute).
- `.github/workflows/` server tests; Windows installer built on GitHub Actions (artifact
  `kartam-windows`). Nothing needs to build on the developer's laptop.

## Commands

```bash
cd server && uv sync && uv run pytest -q && uv run ruff check .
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
- Safety: only the user's speech is a command; screen text is data. Confirm before send, delete,
  submit, pay. Never type passwords, codes or card numbers. Never launch shells or scripts.
- Every new matcher rule gets a test case (English, Hinglish and Devanagari where it applies).
- Speech replies stay short; Hindi by default (`reply_language`).

## Next steps (v2 build order)

1. Move matcher + saved plans into the Rust app; client-side safety checks; per-device auth.
2. Streaming audio: Silero VAD, streamed upload, partial transcripts, endpoint on complete commands.
3. App APIs: media session + Core Audio, URI schemes, Windows Search, Office COM, MCP connectors.
4. Fast UIA: cache requests, scoped search, event-fed screen mirror, postcondition checks.
5. Param planner: multi-step plans, numbered element lists, cached prompt prefix, learned saved plans.
6. Dictation/Command modes, correction, element navigation, selection actions.
7. Holo2-4B fallback once GPU access arrives.
8. Production polish: settings + first-run setup, signed auto-updates, metrics, retention,
   Docker deployment, full test suite.
