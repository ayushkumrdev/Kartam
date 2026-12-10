# Kartam

Use your Windows computer by speaking, in your own language.
Say *"youtube pe kesariya chalao"*, *"व्हाट्सएप खोलो"* or *"volume up by 20"*, and it happens.

Built first for blind and low-vision people, people with motor impairments, older people,
and people who read little English. Runs on BharatGen models through the Mancha platform.

## How a command flows

```
voice ─▶ speech recognition ─▶ command matcher ──▶ action ─▶ check ─▶ spoken result
                                   │ no match
                                   ▼
                              saved plans ──▶ planner (Param2) ──▶ UI Automation ──▶ vision (Lakshya)
```

Each command takes the cheapest route that works. Anything that can't be undone
(send, delete, pay) waits for a spoken "yes". Passwords, codes and CAPTCHAs stay with the user.

## Repository

| Folder | What it is |
|---|---|
| [`desktop/`](desktop) | Windows app: overlay (Svelte), hotkeys, microphone, action tools (Rust, Tauri 2) |
| [`server/`](server) | Gateway: WebSocket protocol, command matcher, router, planner, safety checks (Python) |
| [`docs/STACK.md`](docs/STACK.md) | Every technology choice and the latency budget |

## Status (Month 1: the action layer)

- [x] Protocol between desktop and server
- [x] Command matcher: English, Hindi (Devanagari) and Hinglish, ~7 µs per command
- [x] Saved plan: "play X on YouTube"
- [x] Safety: confirmation before irreversible actions, no secrets typed, no scripts launched
- [x] Overlay: bottom-centre pill that never steals focus; Yes/No buttons; earcons; spoken replies
- [x] Tools: open_app, focus_app, open_url, press_keys, type_text (any script), scroll,
      click / wait_for / read_screen through UI Automation
- [x] Laptop-first routing: matcher and saved plans run in the desktop app (v2 step 1)
- [x] Per-device keys and short-lived session tokens
- [x] Param planner through Mancha
- [ ] Shrutam speech recognition through Mancha (needs model access on the key)
- [ ] Silero VAD + streamed audio
- [ ] Multi-step planner over numbered element lists
- [ ] Vision fallback through Mancha (Patram, then a grounding model)

## Run it

**Server** (any Linux box, no GPU: all models are called through Mancha's API):

```bash
cd server
uv sync
uv run uvicorn kartam_server.app:app --host 0.0.0.0 --port 8765
# Models: copy .env.example to .env and set the Mancha URL and key.
```

**Desktop**: every push builds a Windows installer in GitHub Actions
(Actions → *desktop* → latest run → Artifacts → `kartam-windows`). Install it, then:

| Key | Does |
|---|---|
| `Ctrl + Shift + Space` | Start listening; press again to send |
| `Ctrl + Shift + K` | Type a command instead (useful before speech recognition is hosted) |

Point it at your server with the `KARTAM_SERVER` environment variable
(default `ws://127.0.0.1:8765/v1/session`).

Common commands (media, volume, open, switch, scroll, YouTube, search) run on the laptop
itself, with no server call, even offline. The server handles the rest.

**Device auth.** In production set `KARTAM_DEVICES_FILE=devices.json` and `KARTAM_TOKEN_SECRET`
on the server, then register each laptop:

```bash
cd server && uv run python -m kartam_server.devices add ayush-laptop
```

On that laptop set the printed `KARTAM_DEVICE_ID` and `KARTAM_DEVICE_KEY`, and use a
`wss://` server URL. The laptop trades its key for a 15-minute session token on each connect.

**Tests**

```bash
cd server && uv run pytest -q          # matcher, plans, session, safety
cd desktop/src-tauri && cargo test     # protocol
```
