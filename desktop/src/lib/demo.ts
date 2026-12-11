// Dev-only: drive the UI in a plain browser without the Rust side (`pnpm dev`, then open
// http://localhost:1420/?window=overlay or ?window=main; add &demo to play a short tour).
// Never shipped: main.ts imports this only when not inside Tauri and in dev mode.
//
// From the console:  kartam.flow("Gmail kholo", ["Opening Gmail"])   kartam.ask("Send it?")
//                    kartam.error("No microphone found")             kartam.status("offline")

import { emitLocal as emit, setFakeCommands } from "./bridge";
import type { State } from "./types";

const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));
let state: State = "idle";
let run = 0;

function status(s: State, text?: string) {
  state = s;
  emit("kartam://status", { state: s, text: text ?? null });
}

/** One spoken request: listen, hear, think, act, then answer or finish quietly. */
async function flow(said: string, steps: string[] = [], reply?: string, listenMs = 1800) {
  const id = ++run;
  status("listening");
  await wait(listenMs);
  if (id !== run) return;
  emit("kartam://heard", { text: said, final: true });
  status("thinking");
  await wait(900);
  for (const s of steps) {
    if (id !== run) return;
    status("acting", s);
    await wait(1200);
  }
  if (id !== run) return;
  if (reply) emit("kartam://say", { text: reply });
  status("done");
}

function ask(question: string) {
  run++;
  emit("kartam://heard", { text: "Ravi ko mail bhejo ki main kal aaunga", final: true });
  status("waiting_for_user");
  emit("kartam://ask", { question, kind: "confirm" });
}

function error(text: string) {
  run++;
  status("error", text);
}

async function tour() {
  for (;;) {
    status("idle");
    await wait(1500);
    await flow("Gmail kholo", ["Opening Gmail"]);
    await wait(2500);
    await flow("YouTube pe Arijit Singh chalao", ["Opening YouTube", "Playing the first video"]);
    await wait(2500);
    await flow("2400 ka 15 percent kitna hai?", [], "360");
    await wait(4000);
    ask("Send this email to Ravi?");
    await wait(4500);
    status("acting", "Sending the email");
    await wait(1200);
    status("done");
    await wait(2500);
    error("Can't reach the Kartam server. Type with Ctrl+Shift+K.");
    await wait(3500);
    status("offline");
    await wait(3500);
  }
}

setFakeCommands({
  current_status: () => ({ state }),
  toggle_listen: () => (state === "listening" ? status("thinking") : flow("Gmail kholo", ["Opening Gmail"])),
  listen_again: () => status("listening"),
  stop_listening: () => state === "listening" && status("idle"),
  cancel: () => {
    run++;
    emit("kartam://killed");
    status("idle");
  },
  send_text: (args) => {
    const text = String(args?.text ?? "");
    if (text === "yes" || text === "no") return status(text === "yes" ? "done" : "idle");
    void flow(text, ["Working on it"], undefined, 0);
  },
});

document.body.classList.add("preview");
Object.assign(window, { kartam: { emit, status, flow, ask, error, tour } });
if (new URLSearchParams(location.search).has("demo")) void tour();
