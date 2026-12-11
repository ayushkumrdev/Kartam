# Kartam: notes for Claude Code

Kartam (formerly Sangam) is a voice assistant that operates a Windows desktop in Hindi, English
and mixed speech. Built for everyone: say what you want done, in your own language, and it does the clicking.
Not an accessibility product (though it works hands-free). Built at BharatGen; every model is served through **Mancha**.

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
- **Any model Mancha serves, BharatGen or not, used only through Mancha's APIs** (decided
  2026-12-11). Each job's model is picked by measurement. Mancha hosts and serves them; Kartam
  never self-hosts a model (no vLLM, no GPU deployment in this repo). A model we need that
  Mancha lacks is requested from the Mancha team. Kartam's own code is the gateway (FastAPI)
  and the desktop app.
- **Speech recognition: Indic Conformer** (`indic-transcribe-flex`), decided 2026-12-11.
- Vision fallback (only when the accessibility tree and OCR have no match, behind a per-user
  switch): a vision model on Mancha points at the target. Patram1.5-7B does this today (step 7).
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
  `make_icons.py` regenerates every icon, the overlay image and the six petal layers). The
  artwork's petals differ (one is blue with no peach tip, the spacing is uneven), so the mark is
  rebuilt from one petal of it, repeated every 60 degrees (2026-12-11). Never edit an icon by
  hand: change the script and rerun it. The 2026-12-10 deck keeps the artwork as it was.

## Models (Mancha, OpenAI-compatible)

- Base URL: `https://llm-dev-mancha.bharatgen.dev` (`/v1/chat/completions`, `/v1/audio/transcriptions`)
- Planner: `bharatgen-param` · Speech recognition: `indic-transcribe-flex` (Indic Conformer) is
  the decision; the code defaults to `shrutam-2.5` until step 2's switch lands (`KARTAM_ASR_MODEL`)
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
| Speech → text | **Indic Conformer** (`indic-transcribe-flex`), decided 2026-12-11; `shrutam-2.5` in the code until the switch (step 2) | 2026-12-11, 8 synthetic clips (Windows English voices, Sooktam Hindi): Indic Conformer 0.8-1.9 s, `shrutam-2.5` 0.4-1.0 s; Indic Conformer got English words better ("turn the volume up" vs "turn the value map"). Its output script follows the language hint: auto wrote "Open Gmail" in Bengali script; `en` gives Latin (Hindi comes out romanised, "agla gaana chalao"); `hi` gives Devanagari. So send the user's language and normalise the script before the matcher. `shrutam2` writes English in Devanagari; `whisper-large-v3` slower |
| What does the user want? (chat / task / live / clock / dismiss) | **Model ensemble** (`router.py`): nearest examples in `param2-embedding` + in `cache-embedding` + Param classifying with the 12 most similar examples; majority vote, Param breaks ties | 69/72 (96%) on held-out phrasings (`scripts/bench_router.py`); each alone 81-88%. ~0.8 s, run in parallel with the talker and the planner's first step (speculation). Votes with whoever answered within 1.5 s. Teach it by adding phrasings to `data/intents.json` |
| Conversation (hi, questions, jokes, advice, follow-ups) | `bharatgen-param` as a plain chat call (`talker.py`), last 6 exchanges + date/time | ~0.4 s. Arithmetic: the model writes `[[2400*15/100]]` and a safe evaluator computes it (it said 15% of 2400 = 480). Slow replies are hedged with a second request after 2.5 s |
| Time and date | Routed by the model; answered from the clock | Param said "December twenty sixth" on 10 December with the date in its prompt |
| Weather, news, scores, prices | Routed by the model; opens a Google search | Never guess live facts |
| Plan a new task | `bharatgen-param`, thinking OFF, per-tool JSON schema | p95 ~1.1 s, 100% valid JSON, ~70% sensible first step. Thinking on: never answered. `param-17B-*` variants: same quality, slower tails |
| "Read this page" | `bharatgen-param` summarising the UIA text (readout.py) | 0.7-0.9 s; 3-sentence spoken summary in Hindi/English. Text in, no screenshot |
| See and point beyond UIA (vision fallback) | `Patram1.5-7B`: reads screens and points | Reads a screen fully in 0.4-0.7 s. Points correctly when its answer is read as **0-1000 coordinates**, not pixels: 2026-12-11, real File Explorer window (1918x1018), 5/5 hits including two icon-only buttons (Delete, Refresh), 1.2-2.2 s with 15 requests in flight. The 2026-12-10 "failure" (x=0, 30-60 s) read its answers as pixels on a slow Mancha day. `Qwen3.8-27B` also 5/5 (~2.4 s); `gemma-4-31b` 3/5 (missed both icons); `Kimi-VL-A3B-Thinking` unusable (thinking can't be disabled) |
| Translate selected text | `param-translate` with an explicit "Translate to Hindi:" prefix | 0.75-0.86 s, good Hindi; strip its empty `<think>` block. Without the prefix it mixes scripts |
| Spoken replies | Windows voices (laptop) | `sooktam2` takes ~8 s per sentence and garbled 3 of 6 test sentences: not for live replies yet |
| Not used yet | `gpt-oss-120b` (text only; benchmark as planner if Param's plan quality stays low), `Qwen3.8-27B` (pointing backup), `gemma-4-31b`; embeddings/rerank and jev-* (no job needs them yet) | Revisit embeddings for fuzzy app/plan lookup only if the alias table proves too small |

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
cd desktop && pnpm dev   # UI in a browser, no Rust: localhost:1420/?window=main or ?window=overlay&demo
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

## Build order (v2) and status

Status checked against the code on 2026-12-11. The direction is fixed: build in this order.
Keep this section current: when an item is done, move it to Done (with the commit) in the same
commit; check the code, not memory. New ideas go to the inbox below, never straight into a step.

Built outside the list: model-routed conversation (intent router, talker with hedging and computed
maths, clock answers, "read this page"), pill overlay, silent kill switch, click by number,
silent on success, the six-petal logo. The logo is alive: its six petals are separate layers
(`make_icons.py` writes `desktop/src/lib/petals/`) and `Mark.svelte` moves them per state.
A main Kartam window (`Home.svelte`): live state, Talk and Type, this session's activity, examples
that work today, preferences (spoken answers, sound cues, reduce motion), shortcuts, Quit.

1. **Device core: done** (`0e68d12`). Matcher and saved plans in Rust, device safety checks,
   per-device auth. Server tested; Rust only compiled by the Windows CI job.
   Left: plan store synced from the server. (Credential settings: replaced by step 8 sign-in.)
2. **Streaming audio: partly.** Done: audio streamed in 20 ms chunks while the user speaks;
   energy endpointer with adaptive noise floor (0.9 s pause, 20 s cap, silence never sent).
   Left: Silero VAD; partial transcripts (ASR is one call after the turn); end the turn as soon
   as a complete command is heard. Switch to Indic Conformer: send the user's language instead
   of auto-detect; normalise the transcript's script before the matcher (one form for Latin,
   Devanagari and other Indic scripts, which "any Indian language" needs anyway); measure on
   real recorded speech; then make it the default, `shrutam-2.5` as fallback. It is about twice
   as slow as Shrutam on short clips, so streaming matters more.
3. **App APIs: partly.** Done: URI schemes (WhatsApp, Spotify, ms-settings); media and volume
   through media keys (volume is set by key presses, 2 points each).
   Left: Core Audio (exact volume), media session API, Windows Search, Office COM, MCP
   connectors. Open files by name: `open_file` looks in recent files and Desktop, Documents,
   Downloads; document types only; the path is resolved on the device, never taken from speech
   or the model. Add PowerPoint (`powerpnt`, "ppt") to the lexicon. A set-volume rule ("volume
   30 kar do", "set volume to 30"): no rule matches it today, though the deck shows it running
   on the device. Also missed today: "turn the volume up"; "play the next song on Spotify" goes
   to YouTube.
4. **Screen perception on the device: partly.** Done: one cached UIA query over the foreground
   window (up to 80 elements of 12 clickable control types), numbered, re-listed after every
   action; a click re-checks the name at that point (`a55601d`).
   Left, in this order:
   - OCR words and lines as extra numbered elements when the tree is thin (Windows.Media.Ocr,
     on the device, no model). Today plain text and custom-drawn UIs are invisible to Kartam.
   - Measure Electron/Chromium apps (Claude, Slack, VS Code): they may expose only part of their
     tree until accessibility is switched on.
   - Postcondition checks (did the expected change happen?). `open_app`'s Start-search fallback
     reports success without checking.
   - Screen-change awareness: re-list when the window or title changes, say when a dialog
     opens; event-fed screen mirror; the browser URL read from the address bar; `drag`.
5. **Param planner: partly.** Done: numbered element list, JSON schema per tool, thinking off,
   stable system prompt first and screen last, 15-step cap.
   Left: several steps per call (today one action per call); learned saved plans; measure
   whether Mancha caches the prompt prefix. Compound requests ("X kholo aur Y kholo") must reach
   the planner: today the device matcher takes the whole sentence as one app name. A leading
   "Kartam" is stripped as a filler even when it is part of what to open. Requests that point
   at the screen ("this", "ye", "is", "wala", "new") must go to the planner with the screen
   list, never to the device matcher: today "open this new CLAUDE.md file" becomes a Start
   menu search for "this new claude.md file" instead of a click on the file in the window.
6. **Dictation / Command modes, correction, element navigation, selection actions: not started.**
   `param-translate` is chosen but not wired; translation today is only a chat answer.
7. **Seeing beyond the tree: pointing model + screen parser. Not started; unblocked** (the
   pointing model is on Mancha now). `look` just re-lists the screen. Target design
   (`docs/SCREEN_UNDERSTANDING.md`, the deck's grounding slide): the numbered list first
   (UIA → OCR), vision only when nothing in it matches.
   See: UIA → OCR → vision. Act: pick → re-resolve → invoke → real click → verify.
   - **Pointing model: Patram1.5-7B.** "Where is X?" → x, y on a 0-1000 scale, converted to
     pixels of the captured window; click, then verify by re-listing. 5/5 on a real Explorer
     window, icons included (model table). Next: measure on dense screens (browser pages, Office
     ribbon, Settings, high DPI, several monitors) in the task suite; `Qwen3.8-27B` as backup.
   - **Screen parser**: every icon and control in a screenshot, with boxes and labels, added to
     the list as `source: vision`; for icons with no name, canvas apps, images, remote desktops.
     First try Patram as the parser (one call listing elements with 0-1000 boxes). If too slow
     or incomplete, ask Mancha to serve `microsoft/OmniParser-v2.0` (detector AGPL, captioner
     MIT: legal check). `ByteDance-Seed/UI-TARS-1.5-7B` (Apache 2.0) or `osunlp/UGround-V1-7B`
     only if Patram falls short on the task suite.
   - Screenshots only on demand, focused window only (PrintWindow or Windows.Graphics.Capture,
     so no other window is included), never stored or logged, behind the per-user vision switch.
   - Device side: window capture, 0-1000 → pixel conversion (with DPI), the `source: vision`
     element merged into the list, the verify step.
8. **Production: not started.** Google sign-in (replaces device keys), Postgres (users, devices,
   audit), Docker on AWS with NeSA failover, Prometheus `/metrics` and logs, circuit breaker on
   Mancha calls, signed installer and auto-update, settings and first-run setup (the main
   window has the first preferences; language, server and sign-in settings still to add), retention,
   full test suite with the end-to-end task suite as the release gate.

Start the end-to-end task suite early (about 30 everyday tasks on a clean Windows VM, judged by
end state) and grow it with each step, so every step is measured; step 8 makes it the gate.

Drift to fix: model prompts still describe the user as blind or low-vision (`planner.py`,
`readout.py`, `talker.py`, `earcons.ts`). Kartam is for everyone.

### Open decisions

- (none open) Model policy and speech recognition were settled on 2026-12-11; see
  "Decisions already made".

### Ideas inbox

New ideas land here first, one line each: date, idea, why. Then triage: if it fits a step, move
it into that step's "Left"; if it changes a decision, update "Decisions already made" first; if
it is for later, leave it here marked "later".

- 2026-12-11 Microphone level from `audio.rs` to the overlay (a `kartam://level` event every
  ~50 ms) so the petals open with the user's voice; `Mark.svelte` already takes `level`. Step 2.
- 2026-12-11 Matcher gaps seen while choosing the app's examples: "google pe weather dekho"
  searches for "pe weather dekho"; "गाना बंद करो" goes to the planner. Step 3.
