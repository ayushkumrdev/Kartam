<!--
  The main Kartam window: what Kartam is doing right now (the mark, large), Talk and Type,
  requests that work today, this session's activity, preferences and shortcuts.
  Closing it only hides it: the overlay keeps working. Launch Kartam again, or right-click the
  pill, to bring it back. "Quit Kartam" ends the app.
-->
<script lang="ts">
  import { onMount } from "svelte";
  import { fly } from "svelte/transition";
  import { cubicOut } from "svelte/easing";
  import { invoke, listen, inTauri } from "./lib/bridge";
  import type { AskEvent, HeardEvent, SayEvent, State, StatusEvent } from "./lib/types";
  import { prefs, setPref, SPEECH_LANGUAGES, type BoolPref } from "./lib/prefs.svelte";
  import Mark, { type MarkMode } from "./lib/Mark.svelte";

  type Outcome = "working" | "done" | "answered" | "asked" | "failed" | "stopped";
  interface Entry {
    id: number;
    time: string;
    said: string;
    steps: string[];
    reply: string;
    outcome: Outcome;
  }

  // Each of these runs on the device today (checked against the matcher, 2026-12-11).
  const EXAMPLES = [
    { text: "Gmail kholo", what: "Opens Gmail", lang: "hi-Latn" },
    { text: "जीमेल खोलो", what: "The same, in Hindi", lang: "hi" },
    { text: "YouTube pe Arijit Singh chalao", what: "Plays the first video", lang: "hi-Latn" },
    { text: "agla gaana chalao", what: "Next track", lang: "hi-Latn" },
    { text: "Search for train tickets to Pune", what: "Searches Google", lang: "en" },
    { text: "Settings kholo", what: "Opens Windows Settings", lang: "hi-Latn" },
  ];
  const TAG: Record<Outcome, string> = {
    working: "Working",
    done: "Done",
    answered: "Answered",
    asked: "Asked you",
    failed: "Failed",
    stopped: "Stopped",
  };

  let phase = $state<State>("offline");
  let doing = $state("");
  let problem = $state("");
  let entries = $state<Entry[]>([]);
  let typed = $state("");
  let heroHover = $state(false);
  let flash = $state<"done" | "error" | null>(null);
  let flashTimer: ReturnType<typeof setTimeout> | undefined;
  let nextId = 1;

  const online = $derived(phase !== "offline");
  const busy = $derived(
    phase === "listening" || phase === "thinking" || phase === "acting" || phase === "waiting_for_user",
  );
  const markMode = $derived<MarkMode>(
    phase === "offline" ? "offline"
    : flash ? flash
    : phase === "listening" ? "listening"
    : phase === "acting" ? "acting"
    : phase === "thinking" ? "thinking"
    : phase === "waiting_for_user" ? "asking"
    : "idle",
  );
  const stateText = $derived(
    phase === "offline" ? "Connecting to the Kartam server"
    : phase === "listening" ? "Listening"
    : phase === "thinking" ? "Thinking"
    : phase === "acting" ? (doing || "Working")
    : phase === "waiting_for_user" ? "Waiting for your answer"
    : phase === "error" ? (problem || "Something went wrong")
    : "Ready",
  );

  function bloom(kind: "done" | "error") {
    flash = kind;
    clearTimeout(flashTimer);
    flashTimer = setTimeout(() => (flash = null), kind === "done" ? 1000 : 900);
  }

  const clock = () => new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

  /** The request still in progress (or waiting for the user's answer), if any. */
  function open(): Entry | undefined {
    const e = entries[0];
    return e && (e.outcome === "working" || e.outcome === "asked") ? e : undefined;
  }

  function begin(said: string) {
    const cur = open();
    if (cur?.said === said) return; // typed here, then echoed back as heard
    if (cur?.outcome === "asked") {
      cur.steps.push(`You answered "${said}"`);
      cur.outcome = "working";
      return;
    }
    entries.unshift({ id: nextId++, time: clock(), said, steps: [], reply: "", outcome: "working" });
    if (entries.length > 50) entries.length = 50;
  }

  onMount(() => {
    const offs = [
      listen<StatusEvent>("kartam://status", ({ payload }) => {
        phase = payload.state;
        const cur = open();
        if (phase === "acting" && payload.text) {
          doing = payload.text;
          if (cur && cur.steps.at(-1) !== payload.text) cur.steps.push(payload.text);
        }
        if (phase === "done") {
          bloom("done");
          doing = "";
          if (cur) cur.outcome = cur.reply ? "answered" : "done";
        }
        if (phase === "error") {
          bloom("error");
          doing = "";
          problem = payload.text ?? "";
          if (cur) {
            cur.outcome = "failed";
            cur.reply = problem;
          }
        }
        if (phase === "idle") doing = "";
      }),
      listen<HeardEvent>("kartam://heard", ({ payload }) => {
        if (payload.final && payload.text.trim()) begin(payload.text.trim());
      }),
      listen<SayEvent>("kartam://say", ({ payload }) => {
        const e = open() ?? entries[0];
        if (!e || !payload.text) return;
        e.reply = payload.text;
        if (e.outcome === "done") e.outcome = "answered";
      }),
      listen<AskEvent>("kartam://ask", ({ payload }) => {
        const e = open();
        if (!e) return;
        e.outcome = "asked";
        e.reply = payload.question;
      }),
      listen("kartam://killed", () => {
        const e = open();
        if (e) e.outcome = "stopped";
        phase = "idle";
        doing = "";
      }),
    ];
    Promise.all(offs).then(async () => {
      const s = await invoke<StatusEvent>("current_status");
      if (phase === "offline" && s) phase = s.state;
    });

    // Closing the window only hides it; the overlay keeps working.
    let offClose: (() => void) | undefined;
    if (inTauri) {
      import("@tauri-apps/api/window").then(async ({ getCurrentWindow }) => {
        const win = getCurrentWindow();
        offClose = await win.onCloseRequested(async (e) => {
          e.preventDefault();
          await win.hide();
        });
      });
    }
    return () => {
      offs.forEach((p) => p.then((off) => off()));
      offClose?.();
    };
  });

  /** Kartam acts on the window in front, so this window steps aside before it works. */
  async function stepAside() {
    if (!inTauri) return;
    const { getCurrentWindow } = await import("@tauri-apps/api/window");
    await getCurrentWindow().minimize();
  }

  async function talk() {
    if (!online) return;
    await stepAside();
    await invoke("toggle_listen");
  }

  async function send(e: SubmitEvent) {
    e.preventDefault();
    const text = typed.trim();
    if (!text || !online) return;
    typed = "";
    begin(text);
    await stepAside();
    await invoke("send_text", { text });
  }
</script>

{#snippet toggle(key: BoolPref, title: string, detail: string)}
  <label class="toggle">
    <span class="toggle-text">
      <span class="toggle-title">{title}</span>
      <span class="toggle-detail">{detail}</span>
    </span>
    <input
      type="checkbox"
      role="switch"
      checked={prefs[key]}
      onchange={(e) => setPref(key, e.currentTarget.checked)}
    />
    <span class="switch" aria-hidden="true"></span>
  </label>
{/snippet}

<div class="home">
  <header class="top">
    <div class="brand">
      <Mark size={22} mode={online ? "idle" : "offline"} />
      <span class="word">Kartam</span>
    </div>
    <div class="conn" class:on={online} role="status">
      <i></i>{online ? "Connected" : "Connecting"}
    </div>
  </header>

  <main class="grid">
    <section
      class="panel hero"
      aria-label="Talk to Kartam"
      onmouseenter={() => (heroHover = true)}
      onmouseleave={() => (heroHover = false)}
    >
      <div class="flower" data-mode={markMode}>
        <span class="ring"></span>
        <span class="ring outer"></span>
        <Mark size={116} mode={markMode} open={heroHover && !busy && online} />
      </div>
      <p class="state" class:problem={phase === "error"} aria-live="polite">{stateText}</p>
      <h1>Say what you want done.</h1>
      <p class="lede">In your language. Kartam does the clicking.</p>

      <div class="actions">
        {#if busy}
          <button class="btn halt" onclick={() => invoke("cancel")}>
            <span class="square" aria-hidden="true"></span>Stop <kbd>Ctrl Shift X</kbd>
          </button>
        {:else}
          <button class="btn talk" onclick={talk} disabled={!online}>
            <span class="talk-mark"><Mark size={17} /></span>Talk <kbd>Ctrl Shift Space</kbd>
          </button>
        {/if}
      </div>

      <form class="type" onsubmit={send}>
        <input
          bind:value={typed}
          placeholder="Or type what you want done"
          aria-label="Type a request"
          disabled={!online}
        />
        <button class="send" disabled={!online || !typed.trim()} aria-label="Send">
          <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true">
            <path d="M3 8h9M8.5 4.5 12 8l-3.5 3.5" fill="none" stroke="currentColor" stroke-width="1.6"
              stroke-linecap="round" stroke-linejoin="round" />
          </svg>
        </button>
      </form>
      <p class="aside">Kartam minimises this window while it works, so it acts on your apps.</p>
    </section>

    <section class="panel activity" aria-label="This session">
      <div class="panel-head">
        <h2>This session</h2>
        {#if entries.length}<button class="link" onclick={() => (entries = [])}>Clear</button>{/if}
      </div>
      {#if entries.length === 0}
        <div class="empty">
          <Mark size={44} />
          <p>Nothing yet.</p>
          <p class="sub">Press <kbd>Ctrl Shift Space</kbd> and say what you want done.</p>
        </div>
      {:else}
        <ol class="log">
          {#each entries as e (e.id)}
            <li in:fly={{ y: -8, duration: 260, easing: cubicOut }}>
              <div class="log-top">
                <span class="said">{e.said}</span>
                <span class="tag {e.outcome}"><i></i>{TAG[e.outcome]}</span>
              </div>
              {#if e.reply || e.steps.length}
                <p class="detail">{e.reply || e.steps.join("  ›  ")}</p>
              {/if}
              <time>{e.time}</time>
            </li>
          {/each}
        </ol>
      {/if}
      <p class="note">Kept only while Kartam runs. Nothing here is saved.</p>
    </section>

    <section class="panel try" aria-label="Try saying">
      <h2>Try saying</h2>
      <ul>
        {#each EXAMPLES as ex, i (ex.text)}
          <li style="--d:{i}">
            <span class="say" lang={ex.lang}>{ex.text}</span>
            <span class="what">{ex.what}</span>
          </li>
        {/each}
      </ul>
      <h2 class="second">Shortcuts</h2>
      <dl class="keys">
        <div><dt>Talk, or finish talking</dt><dd><kbd>Ctrl</kbd><kbd>Shift</kbd><kbd>Space</kbd></dd></div>
        <div><dt>Type a request</dt><dd><kbd>Ctrl</kbd><kbd>Shift</kbd><kbd>K</kbd></dd></div>
        <div><dt>Stop everything</dt><dd><kbd>Ctrl</kbd><kbd>Shift</kbd><kbd>X</kbd></dd></div>
        <div><dt>Open this window</dt><dd>Right-click the pill</dd></div>
      </dl>
    </section>

    <section class="panel prefs" aria-label="Preferences">
      <h2>Preferences</h2>
      <label class="toggle choice">
        <span class="toggle-text">
          <span class="toggle-title">I speak</span>
          <span class="toggle-detail">English is always understood too, and mixed speech.</span>
        </span>
        <select
          value={prefs.speechLanguage}
          onchange={(e) => setPref("speechLanguage", e.currentTarget.value)}
        >
          {#each SPEECH_LANGUAGES as lang (lang.code)}
            <option value={lang.code}>{lang.name}</option>
          {/each}
        </select>
      </label>
      <label class="toggle choice">
        <span class="toggle-text">
          <span class="toggle-title">Kartam answers in</span>
          <span class="toggle-detail">Spoken answers, questions and the pill's text.</span>
        </span>
        <select
          value={prefs.replyLanguage}
          onchange={(e) => setPref("replyLanguage", e.currentTarget.value as "en" | "hi")}
        >
          <option value="en">English</option>
          <option value="hi">हिन्दी · Hindi</option>
        </select>
      </label>
      {@render toggle("vision", "Look at the screen when needed", "When nothing on screen matches by name, a picture of the window in front goes to BharatGen's vision model to find it. Never stored.")}
      {@render toggle("speakAnswers", "Speak answers aloud", "Off: answers and questions appear on screen only.")}
      {@render toggle("sounds", "Sound cues", "A short tone when Kartam listens, finishes or fails.")}
      {@render toggle("reduceMotion", "Reduce motion", "Keep the logo still. Windows' own setting always applies.")}

      <p class="safety">
        <Mark size={14} />
        Kartam asks before it sends, deletes, submits or pays, and never types passwords.
      </p>
    </section>
  </main>

  <footer class="foot">
    <span>Kartam 0.1 · BharatGen · Models served through Mancha</span>
    <button class="link" onclick={() => invoke("quit_app")}>Quit Kartam</button>
  </footer>
</div>

<style>
  .home {
    min-height: 100vh;
    display: flex;
    flex-direction: column;
    padding: 0 24px;
  }

  /* Header */
  .top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    height: 56px;
    flex: none;
  }
  .brand {
    display: flex;
    align-items: center;
    gap: 9px;
  }
  .word {
    font-size: 16px;
    font-weight: 600;
    letter-spacing: 0.01em;
  }
  .conn {
    display: flex;
    align-items: center;
    gap: 7px;
    height: 26px;
    padding: 0 11px;
    border-radius: 999px;
    background: var(--surface);
    border: 1px solid var(--line);
    font-size: 12px;
    color: var(--muted);
  }
  .conn i {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: var(--faint);
    animation: blink 1.6s ease-in-out infinite;
  }
  .conn.on i {
    background: var(--violet);
    animation: none;
  }

  /* Layout */
  .grid {
    flex: 1;
    display: grid;
    grid-template-columns: minmax(0, 1.08fr) minmax(0, 1fr);
    grid-template-areas:
      "hero activity"
      "try prefs";
    grid-template-rows: auto auto;
    gap: 16px;
    align-content: start;
  }
  .panel {
    background: var(--surface);
    border-radius: 18px;
    box-shadow: var(--shadow-soft);
    padding: 20px 22px;
    min-width: 0;
    animation: rise 0.5s var(--ease) both;
  }
  .hero {
    grid-area: hero;
    animation-delay: 0.02s;
  }
  .activity {
    grid-area: activity;
    animation-delay: 0.08s;
    display: flex;
    flex-direction: column;
  }
  .try {
    grid-area: try;
    animation-delay: 0.14s;
  }
  .prefs {
    grid-area: prefs;
    animation-delay: 0.2s;
    display: flex;
    flex-direction: column;
  }
  h2 {
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 0.09em;
    text-transform: uppercase;
    color: var(--violet);
  }
  .panel-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
  }

  /* Hero */
  .hero {
    display: flex;
    flex-direction: column;
    align-items: center;
    text-align: center;
    padding: 24px 30px 18px;
  }
  .flower {
    position: relative;
    display: grid;
    place-items: center;
    width: 160px;
    height: 160px;
    border-radius: 50%;
    background: #f6f4fd;
  }
  .ring {
    position: absolute;
    inset: 0;
    border-radius: 50%;
    border: 1px solid #e4dff8;
    transition: border-color 0.3s ease;
  }
  .ring.outer {
    inset: -10px;
    border-color: #efecfa;
  }
  .flower[data-mode="listening"] .ring {
    border-color: var(--lav);
    animation: ripple-out 1.8s ease-out infinite;
  }
  .flower[data-mode="listening"] .ring.outer {
    animation-delay: 0.9s;
  }
  .flower[data-mode="thinking"] .ring,
  .flower[data-mode="acting"] .ring {
    border-style: dashed;
    border-color: #cfc7f1;
    animation: turn 12s linear infinite;
  }
  .flower[data-mode="asking"] .ring {
    border-color: #bcd0f3;
  }
  .flower[data-mode="error"] .ring {
    border-color: #efc4b0;
  }
  .flower[data-mode="offline"] {
    background: #f4f4f6;
  }
  .state {
    margin-top: 16px;
    min-height: 20px;
    font-size: 13px;
    font-weight: 600;
    color: var(--violet);
  }
  .state.problem {
    color: #b0643a;
  }
  h1 {
    margin-top: 6px;
    font-size: 26px;
    font-weight: 600;
    letter-spacing: -0.01em;
    line-height: 1.2;
  }
  .lede {
    margin-top: 4px;
    font-size: 15px;
    color: var(--muted);
  }
  .actions {
    margin-top: 18px;
  }
  .btn {
    display: inline-flex;
    align-items: center;
    gap: 10px;
    height: 44px;
    padding: 0 10px 0 16px;
    border-radius: 999px;
    border: 1px solid transparent;
    font: 600 14.5px var(--font);
    cursor: pointer;
    transition:
      background 0.15s ease,
      transform 0.25s var(--spring),
      box-shadow 0.2s ease;
  }
  .btn:active {
    transform: scale(0.97);
  }
  .btn:focus-visible,
  .send:focus-visible,
  .link:focus-visible,
  .toggle input:focus-visible + .switch {
    outline: 2px solid var(--violet);
    outline-offset: 2px;
  }
  .talk {
    padding-left: 7px;
    background: var(--violet);
    color: #fff;
    box-shadow: 0 6px 16px -8px rgba(91, 79, 207, 0.7);
  }
  .talk:hover:not(:disabled) {
    background: var(--violet-hover);
    transform: translateY(-1px);
  }
  .talk-mark {
    display: grid;
    place-items: center;
    width: 30px;
    height: 30px;
    border-radius: 50%;
    background: #fff;
  }
  .talk:hover:not(:disabled) .talk-mark :global(.spin) {
    transform: rotate(60deg);
  }
  .talk:disabled {
    background: #b9b4e6;
    cursor: default;
    box-shadow: none;
  }
  .talk kbd {
    background: rgba(255, 255, 255, 0.14);
    border-color: rgba(255, 255, 255, 0.28);
    color: #fff;
  }
  .halt {
    background: var(--surface);
    border-color: var(--line-strong);
    color: var(--ink);
  }
  .halt:hover {
    background: #fdf1ef;
    border-color: #f0c9c3;
  }
  .square {
    width: 10px;
    height: 10px;
    border-radius: 2px;
    background: var(--red);
  }
  .type {
    display: flex;
    align-items: center;
    gap: 6px;
    width: min(380px, 100%);
    height: 42px;
    margin-top: 14px;
    padding: 0 5px 0 15px;
    border-radius: 999px;
    border: 1px solid var(--line);
    background: var(--surface-2);
    transition:
      border-color 0.2s ease,
      background 0.2s ease;
  }
  .type:focus-within {
    border-color: #cfc7f1;
    background: var(--surface);
  }
  .type input {
    flex: 1;
    min-width: 0;
    height: 100%;
    border: 0;
    outline: 0;
    background: transparent;
    font: 14px var(--font);
    color: var(--ink);
    user-select: text;
  }
  .type input::placeholder {
    color: var(--faint);
  }
  .send {
    display: grid;
    place-items: center;
    width: 32px;
    height: 32px;
    border-radius: 50%;
    border: 0;
    background: var(--ink);
    color: #fff;
    cursor: pointer;
    transition:
      opacity 0.2s ease,
      transform 0.25s var(--spring);
  }
  .send:disabled {
    opacity: 0.18;
    cursor: default;
  }
  .send:hover:not(:disabled) {
    transform: translateX(1px);
  }
  .aside {
    margin-top: 10px;
    font-size: 11.5px;
    color: var(--faint);
  }

  /* Activity */
  .log {
    list-style: none;
    padding: 0;
    margin-top: 10px;
    max-height: 300px;
    overflow: auto;
  }
  .log li {
    position: relative;
    padding: 11px 0 11px;
    border-bottom: 1px solid var(--line);
  }
  .log li:last-child {
    border-bottom: 0;
  }
  .log-top {
    display: flex;
    align-items: baseline;
    gap: 10px;
  }
  .said {
    flex: 1;
    min-width: 0;
    font-size: 14px;
    font-weight: 500;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    user-select: text;
  }
  .detail {
    margin-top: 3px;
    padding-right: 52px;
    font-size: 12.5px;
    color: var(--muted);
    line-height: 1.4;
    user-select: text;
  }
  time {
    position: absolute;
    right: 0;
    bottom: 11px;
    font-size: 11px;
    color: var(--faint);
  }
  .tag {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    flex: none;
    font-size: 11.5px;
    font-weight: 600;
    color: var(--muted);
  }
  .tag i {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: var(--faint);
  }
  .tag.working i {
    background: var(--lav);
    animation: blink 1s ease-in-out infinite;
  }
  .tag.done {
    color: var(--violet);
  }
  .tag.done i {
    background: var(--violet);
  }
  .tag.answered {
    color: #3e6cc0;
  }
  .tag.answered i {
    background: var(--sky);
  }
  .tag.asked {
    color: #9e4f86;
  }
  .tag.asked i {
    background: var(--rose);
  }
  .tag.failed {
    color: #b0643a;
  }
  .tag.failed i {
    background: var(--peach);
  }
  .empty {
    flex: 1;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 4px;
    min-height: 200px;
    text-align: center;
    color: var(--muted);
  }
  .empty :global(.mark) {
    margin-bottom: 8px;
    opacity: 0.55;
  }
  .empty p {
    font-size: 14px;
    font-weight: 500;
    color: var(--ink);
  }
  .empty .sub {
    font-size: 12.5px;
    font-weight: 400;
    color: var(--muted);
  }
  .note {
    margin-top: auto;
    padding-top: 10px;
    font-size: 11.5px;
    color: var(--faint);
  }

  /* Try saying */
  .try ul {
    list-style: none;
    padding: 0;
    margin-top: 12px;
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 8px;
  }
  .try li {
    display: flex;
    flex-direction: column;
    gap: 2px;
    padding: 10px 12px;
    border-radius: 12px;
    background: var(--surface-2);
    border: 1px solid var(--line);
    animation: rise 0.45s var(--ease) both;
    animation-delay: calc(0.25s + var(--d) * 0.05s);
    transition:
      border-color 0.2s ease,
      transform 0.25s var(--spring);
  }
  .try li:hover {
    border-color: #cfc7f1;
    transform: translateY(-1px);
  }
  .say {
    font-size: 14px;
    font-weight: 600;
    user-select: text;
  }
  .what {
    font-size: 12px;
    color: var(--muted);
  }

  /* Preferences */
  .toggle {
    display: flex;
    align-items: center;
    gap: 14px;
    padding: 11px 0;
    border-bottom: 1px solid var(--line);
    cursor: pointer;
  }
  .toggle:first-of-type {
    margin-top: 4px;
  }
  .toggle-text {
    flex: 1;
    display: flex;
    flex-direction: column;
    gap: 1px;
  }
  .toggle-title {
    font-size: 14px;
    font-weight: 500;
  }
  .toggle-detail {
    font-size: 12px;
    color: var(--muted);
  }
  .toggle input {
    position: absolute;
    opacity: 0;
    pointer-events: none;
  }
  .switch {
    position: relative;
    flex: none;
    width: 38px;
    height: 22px;
    border-radius: 999px;
    background: #d9d9de;
    transition: background 0.2s ease;
  }
  .switch::after {
    content: "";
    position: absolute;
    top: 3px;
    left: 3px;
    width: 16px;
    height: 16px;
    border-radius: 50%;
    background: #fff;
    box-shadow: 0 1px 2px rgba(0, 0, 0, 0.2);
    transition: transform 0.3s var(--spring);
  }
  .toggle input:checked + .switch {
    background: var(--violet);
  }
  .toggle input:checked + .switch::after {
    transform: translateX(16px);
  }
  .second {
    margin-top: 18px;
  }
  .keys {
    margin-top: 6px;
  }
  .prefs .toggle:last-of-type {
    margin-bottom: 16px;
  }
  .choice {
    cursor: default;
  }
  .choice select {
    flex: none;
    max-width: 170px;
    padding: 6px 28px 6px 10px;
    border: 1px solid var(--line);
    border-radius: 8px;
    background: #fff
      url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='10' height='6'%3E%3Cpath d='M1 1l4 4 4-4' stroke='%23888' fill='none' stroke-width='1.5'/%3E%3C/svg%3E")
      no-repeat right 10px center;
    appearance: none;
    font: inherit;
    font-size: 13px;
    color: inherit;
    cursor: pointer;
  }
  .choice select:focus-visible {
    outline: 2px solid var(--violet);
    outline-offset: 2px;
  }
  .keys div {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 6px 0;
    font-size: 13px;
  }
  .keys dd {
    display: flex;
    gap: 4px;
    margin: 0;
    font-size: 12px;
    color: var(--muted);
  }
  .safety {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-top: auto;
    padding: 10px 12px;
    border-radius: 12px;
    background: var(--lav-tint);
    font-size: 12.5px;
    color: #3d3591;
  }

  /* Footer */
  .foot {
    display: flex;
    align-items: center;
    justify-content: space-between;
    height: 48px;
    flex: none;
    font-size: 11.5px;
    color: var(--faint);
  }
  .link {
    border: 0;
    background: none;
    padding: 2px 0;
    font: 500 12px var(--font);
    color: var(--muted);
    cursor: pointer;
  }
  .link:hover {
    color: var(--ink);
    text-decoration: underline;
    text-underline-offset: 3px;
  }

  @keyframes rise {
    from {
      opacity: 0;
      transform: translateY(8px);
    }
  }
  @keyframes ripple-out {
    from {
      transform: scale(1);
      opacity: 1;
    }
    to {
      transform: scale(1.22);
      opacity: 0;
    }
  }
  @keyframes turn {
    to {
      transform: rotate(360deg);
    }
  }
  @keyframes blink {
    50% {
      opacity: 0.35;
    }
  }

  @media (max-width: 860px) {
    .grid {
      grid-template-columns: minmax(0, 1fr);
      grid-template-areas: "hero" "activity" "try" "prefs";
    }
  }
</style>
