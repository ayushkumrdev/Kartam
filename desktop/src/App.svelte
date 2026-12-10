<script lang="ts">
  import { listen } from "@tauri-apps/api/event";
  import { invoke } from "@tauri-apps/api/core";
  import { onMount, tick } from "svelte";
  import type { AskEvent, HeardEvent, SayEvent, State, StatusEvent } from "./lib/types";
  import { speak, stopSpeaking, slower } from "./lib/speech";
  import { earcon } from "./lib/earcons";

  let phase = $state<State>("offline");
  let heard = $state(""); // what the user said
  let reply = $state(""); // what Kartam said or is doing
  let ask = $state<AskEvent | null>(null);
  let speaking = $state(false);
  let followUp = $state(false); // listening again after an answer, without a key press
  let typing = $state(false);
  let typed = $state("");
  let input: HTMLInputElement | undefined = $state();
  let fadeTimer: ReturnType<typeof setTimeout> | undefined;

  const open = $derived(
    typing || !!ask || speaking || !!reply || !!heard ||
      !["idle", "offline"].includes(phase),
  );

  const status: Record<State, string> = {
    offline: "Connecting…",
    idle: "Ready",
    listening: "Listening",
    thinking: "Thinking",
    acting: "Working",
    waiting_for_user: "Your turn",
    done: "Done",
    error: "Problem",
  };

  const placeholder: Partial<Record<State, string>> = {
    listening: "Go ahead, I'm listening…",
    thinking: "One moment…",
    acting: "On it…",
  };

  function clearSoon(ms = 6000) {
    clearTimeout(fadeTimer);
    fadeTimer = setTimeout(() => {
      if (!speaking && ["done", "error", "idle"].includes(phase) && !ask) {
        phase = phase === "offline" ? phase : "idle";
        reply = "";
        heard = "";
      }
    }, ms);
  }

  /** Speak, then (in a conversation) listen for the reply without a key press. */
  function say(text: string, thenListen: boolean) {
    reply = text;
    speak(
      text,
      () => {
        speaking = false;
        if (thenListen && phase !== "listening") {
          followUp = true;
          invoke("listen_again");
        } else {
          clearSoon();
        }
      },
      () => (speaking = true),
    );
  }

  // Click-through unless there is something to click or type into.
  $effect(() => {
    invoke("set_interactive", { interactive: typing || ask?.kind === "confirm" });
  });

  onMount(() => {
    const offs = [
      listen<StatusEvent>("kartam://status", ({ payload }) => {
        const prev = phase;
        phase = payload.state;
        if (phase === "listening" && prev !== "listening") {
          clearTimeout(fadeTimer);
          stopSpeaking();
          speaking = false;
          heard = "";
          if (!ask) reply = "";
          earcon.listen();
        }
        if (phase === "thinking" || phase === "acting") clearTimeout(fadeTimer);
        if (phase === "acting" && payload.text) reply = payload.text;
        if (phase === "done") {
          earcon.done();
          ask = null;
          if (!speaking) clearSoon();
        }
        if (phase === "error") {
          earcon.error();
          ask = null;
          if (payload.text) reply = payload.text;
          clearSoon();
        }
        if (phase === "idle") {
          ask = null;
          // A follow-up window that heard nothing just closes quietly.
          if (followUp) {
            followUp = false;
            clearSoon(2500);
          }
        }
      }),
      listen<HeardEvent>("kartam://heard", ({ payload }) => {
        heard = payload.text;
        followUp = false;
        if (payload.final) earcon.heard();
      }),
      listen<SayEvent>("kartam://say", ({ payload }) => {
        if (payload.clip === "rate_slower") slower();
        if (payload.text) say(payload.text, !!payload.follow_up);
      }),
      listen<AskEvent>("kartam://ask", ({ payload }) => {
        ask = payload;
        earcon.ask();
        say(payload.question, true); // answer by voice, or with the buttons
      }),
      listen("kartam://typing", async () => {
        typing = true;
        await tick();
        input?.focus();
      }),
    ];
    // Catch up on anything that happened before the listeners were ready (e.g. connected).
    Promise.all(offs).then(async () => {
      const s = await invoke<StatusEvent>("current_status");
      if (phase === "offline") phase = s.state;
    });
    return () => offs.forEach((p) => p.then((off) => off()));
  });

  async function submitTyped(e: SubmitEvent) {
    e.preventDefault();
    const text = typed.trim();
    typed = "";
    await closeTyping();
    if (text) {
      heard = text;
      await invoke("send_text", { text });
    }
  }

  async function closeTyping() {
    typing = false;
    await invoke("end_typing");
  }

  async function answer(yes: boolean) {
    await invoke("stop_listening");
    await invoke("send_text", { text: yes ? "yes" : "no" });
  }
</script>

<main class="stage">
  <section
    class="dock"
    class:open
    data-state={phase}
    class:speaking
    role="status"
    aria-live="polite"
    aria-label="Kartam"
  >
    <div class="orb" aria-hidden="true">
      {#if phase === "listening"}
        <div class="wave"><i></i><i></i><i></i><i></i><i></i></div>
      {:else if speaking}
        <div class="wave talk"><i></i><i></i><i></i><i></i><i></i></div>
      {:else}
        <span class="core"></span>
      {/if}
      <span class="halo"></span>
    </div>

    {#if typing}
      <form class="content" onsubmit={submitTyped}>
        <input
          bind:this={input}
          bind:value={typed}
          placeholder="Ask Kartam anything, or tell it what to do…"
          aria-label="Type to Kartam"
          onkeydown={(e) => e.key === "Escape" && closeTyping()}
        />
        <p class="hint"><kbd>Enter</kbd> send · <kbd>Esc</kbd> close</p>
      </form>
    {:else if open}
      <div class="content">
        {#if heard}<p class="you"><span>You</span>{heard}</p>{/if}
        <p class="reply" class:dim={!reply}>
          {reply || placeholder[phase] || ""}
        </p>
        <div class="meta">
          <span class="chip">{followUp && phase === "listening" ? "Listening for your reply" : status[phase]}</span>
          {#if phase === "listening"}
            <span class="hint">Just pause when you're done</span>
          {:else if ask?.kind === "confirm"}
            <span class="hint">Say yes or no</span>
          {/if}
        </div>
      </div>
    {:else}
      <div class="idle">
        <span class="name">Kartam</span>
        {#if phase === "offline"}
          <span class="hint">Connecting…</span>
        {:else}
          <span class="keys"><kbd>Ctrl</kbd><kbd>Shift</kbd><kbd>Space</kbd> talk</span>
          <span class="keys"><kbd>Ctrl</kbd><kbd>Shift</kbd><kbd>K</kbd> type</span>
        {/if}
      </div>
    {/if}

    {#if ask?.kind === "confirm"}
      <div class="choices">
        <button class="yes" onclick={() => answer(true)}>Yes</button>
        <button class="no" onclick={() => answer(false)}>No</button>
      </div>
    {/if}
  </section>
</main>
