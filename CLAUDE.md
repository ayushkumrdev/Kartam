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
- **OCR needs no switch, vision does** (2026-12-11): Windows' own OCR runs on the device; the
  picture never leaves it, only the text joins the list (like the accessibility tree). The
  vision switch ("Look at the screen when needed", off by default) governs the one thing that
  sends a picture anywhere: the vision model. The device refuses `capture` and point clicks
  while it is off, whatever the server asks.
- Planner plans several steps per call over a compact numbered element list; never one LLM call
  per keystroke. Built 2026-12-11: `{"steps": [...]}`, 1-4 actions, run in order; a failed
  step, an `ask_user`, or a click by number after another step sends control back (numbers
  change after every step). One-action replies still parse.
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
- Planner: `bharatgen-param` · Speech recognition: `indic-transcribe-flex` (Indic Conformer),
  called once per language in `KARTAM_ASR_LANGUAGES` (default `hi,en`) at the same time; the
  matcher picks the transcript (`asr.py`). `shrutam-2.5` only when every call failed.
- Text models fall back (`models.py`): planner, chat, router and page summaries try
  `bharatgen-param`, then `KARTAM_TEXT_FALLBACK_MODELS` (default `gemma-4-31b,Qwen3.8-27B`). A
  model that times out or returns 5xx is skipped for 60 s, doubling to 10 min while it stays
  down; one list is shared, so all four jobs skip it together. Every model but the last gets
  4 s (planner) or 5 s (summary); chat hedges a slow model with the next one after 2.5 s.
- `bharatgen-param` is a reasoning model: always send `chat_template_kwargs.enable_thinking=false`
  (default; `KARTAM_PLANNER_THINKING`). With thinking on it never answered within 1500 tokens.
- Speech output: Windows voices (Sooktam is not fit for live replies yet; see the table).
- Documents and images: `Patram1.5-7B` (image as `data:image/png;base64,...`). Pointing
  (`vision.py`): `Patram1.5-7B`, then `KARTAM_VISION_FALLBACK_MODELS` (`Qwen3.8-27B`).
- Translation (`translate.py`): `param-translate`, then the text models.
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
| Speech → text | **Indic Conformer** (`indic-transcribe-flex`) pinned to `hi` and `en` at once, the matcher picks (`asr.py`); `shrutam-2.5` only if both fail | 2026-12-11, 40 synthetic clips (Indian-English Windows voices Heera and Ravi saying English and Hinglish, Sooktam saying Hindi), scored by the command the matcher gets: Shrutam on auto 22/40 (wrote Telugu, Kannada, Gujarati, Meitei script), Indic Conformer `hi` 24 (English comes back in Devanagari: "ओपन जीमेल"), `en` 31 (Hindi romanised, sometimes wrongly), both with the matcher picking 35; the real engine one clip at a time: 35/40, median 1.0 s, worst 7 s. Indic Conformer answers some clips with the literal text "REDACTED" (near-silence, and once a clear "awaaz kam karo"): treated as no speech. Not yet measured on a real voice. `shrutam2` writes English in Devanagari; `whisper-large-v3` slower |
| What does the user want? (chat / task / live / clock / dismiss) | **Model ensemble** (`router.py`): nearest examples in `param2-embedding` + in `cache-embedding` + Param classifying with the 12 most similar examples (Gemma when Param fails); majority vote, the LLM breaks ties | 69/72 (96%) on held-out phrasings (`scripts/bench_router.py`); each alone 81-88%. ~0.8 s, run in parallel with the talker and the planner's first step (speculation). Votes with whoever answered within 1.5 s. Teach it by adding phrasings to `data/intents.json` |
| Conversation (hi, questions, jokes, advice, follow-ups) | `bharatgen-param` as a plain chat call (`talker.py`), last 6 exchanges + date/time; `gemma-4-31b` when Param fails | ~0.4 s; Gemma ~0.6 s (2026-12-11, while Param was down). Arithmetic: the model writes `[[2400*15/100]]` and a safe evaluator computes it (it said 15% of 2400 = 480). Slow replies are hedged with a second request after 2.5 s |
| Time and date | Routed by the model; answered from the clock | Param said "December twenty sixth" on 10 December with the date in its prompt |
| Weather, news, scores, prices | Routed by the model; opens a Google search | Never guess live facts |
| Plan a new task | `bharatgen-param`, thinking OFF, per-tool JSON schema; `gemma-4-31b`, then `Qwen3.8-27B` when it fails | 2026-12-10: p95 ~1.1 s, 100% valid JSON, ~70% sensible first step. Thinking on: never answered. `param-17B-*` variants: same quality, slower tails. 2026-12-11, same 20 cases (`tests/planner_bench.json`), 20 at once: `gemma-4-31b` 20/20 sensible, median 1.1 s, p95 2.7 s; `Qwen3.8-27B` 19/20, median 1.8 s, p95 2.3 s; `bharatgen-param` and `gpt-oss-120b` 0/20, no reply within 30 s (still none to "say hello" in 60 s). Several steps per call (2026-12-11, same 20, through the fallback with Param down): 20/20 sensible first step, 9 replies with 2-3 steps (open_app → type_text → done; ctrl+a → ctrl+c → done); median 7.1 s only because all 20 waited out Param's 4 s at once (later calls skip it) |
| "Read this page" | `bharatgen-param` summarising the UIA text (readout.py) | 0.7-0.9 s; 3-sentence spoken summary in Hindi/English. Text in, no screenshot |
| See and point beyond UIA (vision fallback) | `Patram1.5-7B`: reads screens and points | Reads a screen fully in 0.4-0.7 s. Points correctly when its answer is read as **0-1000 coordinates**, not pixels: 2026-12-11, real File Explorer window (1918x1018), 5/5 hits including two icon-only buttons (Delete, Refresh), 1.2-2.2 s with 15 requests in flight. The 2026-12-10 "failure" (x=0, 30-60 s) read its answers as pixels on a slow Mancha day. `Qwen3.8-27B` also 5/5 (~2.4 s); `gemma-4-31b` 3/5 (missed both icons); `Kimi-VL-A3B-Thinking` unusable (thinking can't be disabled). The wording matters (2026-12-11, synthetic bill screen): "Find: X ... normalised to 0-1000" gave Patram 2/5 (it answers `{"x": 0, "y": 0}` when unsure); "Where is X? ... the centre of it, on a 0-1000 scale ... if it is not there, reply -1" gave Patram and Qwen 6/6, the missing target included (without that clause Patram pointed at the middle of the screen). Thinking off, or Qwen returns no text. 0.4-1.1 s |
| Translate selected text | `param-translate` with an explicit "Translate to Hindi:" prefix (`translate.py`); the text models when it fails | 0.75-0.86 s, good Hindi; strip its empty `<think>` block. Without the prefix it mixes scripts. 2026-12-11 through `translate.py`: Hindi, English, Tamil, Marathi all right, 0.6-1.2 s |
| Spoken replies | Windows voices (laptop) | `sooktam2`, 2026-12-11: no streaming (the first byte comes when the whole clip is done), 3.4-8.8 s per line; "Three hundred and sixty" came back as 9 s of silence, an English line with 1.8 s of silence in front; Hindi read back by Indic Conformer: 2 of 3 lines exact, one garbled. Not for live replies |
| Not used yet | `gpt-oss-120b` (not answering, 2026-12-11); `param2-rerank` (no job yet); `shrutam2`, `whisper-large-v3`, `Kimi-VL-A3B-Thinking`, `param-17B-*` (measured, beaten); `jev-17b`, `jev-1b`, `jev-xdec-1b` | The jev models return HTTP 500 on chat, completion and embedding calls (2026-12-11): listed but not running; ask the Mancha team |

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
cd desktop/src-tauri && cargo test -- --ignored --nocapture   # live capture + OCR on this desktop
docker build -t kartam-server server && docker run -p 8765:8765 --env-file server/.env kartam-server
```

Rust is installed on the dev machine (2026-12-11, rustup stable MSVC). This folder's path is
long: set `CARGO_TARGET_DIR` to a short path or the linker fails (LNK1104). `pnpm check` fails
here too (`#compiler/builders`): run `svelte-check` on a copy of `desktop/` in a short path.

Windows-only Rust code (`#[cfg(windows)]`) compiles on a Windows machine and in the Windows CI
job, not on Linux or macOS. Before pushing Windows code, check API signatures against the `windows` 0.61 crate source in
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
  for, questions Kartam must ask, and failures. The pill shows the rest. A model's "Opened
  Notepad" / "हो गया" is caught (`session._is_confirmation`: short, no number or question, a
  done-verb); anything else it says is treated as an answer and spoken.
- Failures are spoken as sentences: the device's codes (`not_found`, `no_selection`) become
  phrases on both sides; a crash or every model down still ends the command with "failed".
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
   as a complete command is heard (both need streaming transcription from Mancha).
   Indic Conformer switch done 2026-12-11 (`asr.py`): pinned to `hi` and `en` at once, the
   matcher picks; stray Brahmic scripts mapped to Devanagari; "REDACTED" read as silence;
   Shrutam only when both calls fail. The user's language comes from the device (2026-12-11):
   "I speak" and "Kartam answers in" in the main window, sent in `Hello` and as `prefs` when
   changed; the recogniser pins that language plus English (any of 22 Indian languages);
   `KARTAM_ASR_LANGUAGES` is only the default. "kolo", "kollo" open apps too.
   Left: measure on a real voice.
3. **App APIs: partly.** Done: URI schemes (WhatsApp, Spotify, ms-settings); media and volume
   through media keys (volume is set by key presses, 2 points each).
   Exact volume through Core Audio (`tools/sound.rs`, `set_volume`, 0 mutes): "volume 30 kar
   do", "set volume to 30", "awaaz tees pe karo" (2026-12-11). 17 more apps in the lexicon
   (PowerPoint, Outlook, Teams, VS Code, Paint, Camera, Photos, Store, Clock, Snipping Tool,
   Maps, Drive, Docs, Calendar, Meet, WhatsApp Web, IRCTC); "turn the volume up", "stop the
   music", "play the next song on Spotify", "google pe weather dekho" now match.
   Left: media session API, Windows Search, Office COM, MCP connectors. Open files by name:
   `open_file` looks in recent files and Desktop, Documents, Downloads; document types only;
   the path is resolved on the device, never taken from speech or the model.
4. **Screen perception on the device: partly.** Done: one cached UIA query over the foreground
   window (up to 80 elements of 12 clickable control types), numbered, re-listed after every
   action; a click re-checks the name at that point (`a55601d`).
   OCR (2026-12-11, `tools/ocr.rs`): when the list has fewer than 8 things, and on `look`,
   Windows' OCR reads the window in front and adds each line no listed control already covers
   as a `text` element (clickable by number). Measured on this machine, optimized build
   (2026-12-11): capture 20-25 ms, OCR 100-250 ms for 9-35 lines, the PNG for the vision model
   80 ms (a debug build takes ~0.9 s for the PNG: not representative).
   Left, in this order:
   - Measure Electron/Chromium apps (Claude, Slack, VS Code): they may expose only part of their
     tree until accessibility is switched on.
   - Postcondition checks (did the expected change happen?). `open_app`'s Start-search fallback
     reports success without checking.
   - Screen-change awareness: re-list when the window or title changes, say when a dialog
     opens; event-fed screen mirror; the browser URL read from the address bar; `drag`.
5. **Param planner: partly.** Done: numbered element list, JSON schema per tool, thinking off,
   stable system prompt first and screen last, 15-step cap (now counting actions, not calls).
   2026-12-11: several checked steps per call (Decisions above); the planner sees the user's
   answer to its own question (before, history said only "ask_user -> ok"); a bare
   "mail.google.com" becomes an https link; "Maine list bana di"-style confirmations from the
   model are shown, not spoken (silent on success). Compound requests (a verb on both sides of
   and/aur/phir) and requests that point at the screen (this, ye, is, wala, "on the screen") go
   to the planner from both matchers; "play rock and roll" still matches.
   Left: learned saved plans; measure whether Mancha caches the prompt prefix. A leading
   "Kartam" is stripped as a filler even when it is part of what to open.
6. **Dictation / Command modes, correction, element navigation, selection actions: not started.**
   Translation wired (2026-12-11): "translate this to Hindi", "ise hindi mein translate karo",
   "इसका हिंदी में अनुवाद करो" read the selected text on the device (UIA text selection; "this
   page" reads the window) and `param-translate` translates it into any of 12 languages; the
   answer is spoken. Nothing selected: Kartam says so. "translate hello to hindi" stays chat.
7. **Seeing beyond the tree: pointing model + screen parser. Partly** (2026-12-11).
   Done: a click whose target isn't found by name ("not_found"), with the user's vision switch
   on → the device captures the window in front (PrintWindow, so nothing else on screen is in
   it; PNG, longer side ≤ 1600 px; in memory only) → `vision.py` asks Patram (then Qwen) where
   it is → the device clicks there if that window is still in front. The device judges what
   is under the point with UIA and its own safety rules (a point on "Send" needs a yes); a yes
   for a click that found nothing stands for the click by sight. A point is good for one
   click within 20 s of its picture; points in the planner's replies are dropped (it never
   saw the picture). The planner can click by `description` for things the list lacks; with
   the switch off it is told why that failed. `look` also runs OCR.
   Left: the screen parser; measure pointing on dense screens; a verify step after a click by
   sight; DPI and several monitors (the app is per-monitor DPI aware, so rectangles are
   physical pixels; untested on a second monitor). Target design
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
   - Device side: done except the `source: vision` element in the list and the verify step.
8. **Production: partly.** Done 2026-12-11: circuit breaker on Mancha calls (`models.py`,
   `asr.py`); Prometheus `/metrics` (`metrics.py`: devices connected, commands by route and
   outcome, command and speech-to-text time, Mancha time and failures per model; no words, no
   device ids; keep it off the public listener); `server/Dockerfile` (non-root, healthcheck,
   settings only from env) and a CI job that builds it and checks `/healthz` and `/metrics`;
   language and vision settings in the main window.
   Left: Google sign-in (replaces device keys), Postgres (users, devices, audit), push the image
   and deploy on AWS with NeSA failover, signed installer and auto-update, first-run setup
   (server and sign-in settings), retention, full test suite with the end-to-end task suite as
   the release gate.

Start the end-to-end task suite early (about 30 everyday tasks on a clean Windows VM, judged by
end state) and grow it with each step, so every step is measured; step 8 makes it the gate.


### Open decisions

- **Model-first, UFO2-style re-plan** (proposed 2026-12-11, waiting for the go-ahead): the
  rulebook shrinks to a fast lane of about 10 commands (stop, pause/play, next/previous,
  volume, mute); everything else goes to the planner; several checked actions per call;
  hybrid seeing (UIA + OCR + vision parser merged into one list) and hybrid actions (app APIs
  before clicks); successful runs saved as skills and shown to the planner; the app list read
  from the device. Safety stays hardcoded. Asked of Mancha: OmniParser v2, tool calling and
  prefix caching on gpt-oss-120b and Qwen3.8-27B, UI-TARS-1.5-7B, Kokoro-82M and
  indic-parler-tts, streaming transcription, the "REDACTED" fix, a rate limit for 5-10 calls
  per request. Already built because the build order had them anyway (2026-12-11): several
  checked actions per call, OCR in the list, the vision fallback. Still waiting on the
  go-ahead: shrinking the rulebook, skills from successful runs, the app list from the device.

### Ideas inbox

New ideas land here first, one line each: date, idea, why. Then triage: if it fits a step, move
it into that step's "Left"; if it changes a decision, update "Decisions already made" first; if
it is for later, leave it here marked "later".

- 2026-12-11 Microphone level from `audio.rs` to the overlay (a `kartam://level` event every
  ~50 ms) so the petals open with the user's voice; `Mark.svelte` already takes `level`. Step 2.
