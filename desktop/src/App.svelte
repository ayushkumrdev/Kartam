<script lang="ts">
  import { listen } from "@tauri-apps/api/event";
  import { invoke } from "@tauri-apps/api/core";
  import { onMount, tick } from "svelte";
  import type { AskEvent, HeardEvent, SayEvent, State, StatusEvent } from "./lib/types";
  import { speak, stopSpeaking, slower } from "./lib/speech";
  import { earcon } from "./lib/earcons";

  let phase = $state<State>("offline");
  let heard = $state("");
  let line = $state("");
  let ask = $state<AskEvent | null>(null);
  let typing = $state(false);
  let typed = $state("");
  let input: HTMLInputElement | undefined = $state();
  let fadeTimer: ReturnType<typeof setTimeout> | undefined;

  const expanded = $derived(
    typing || !!ask || (phase !== "idle" && phase !== "offline") || !!line,
  );

  const label: Record<State, string> = {
    offline: "जुड़ रहा है… · Connecting…",
    idle: "Ctrl + Shift + Space",
    listening: "सुन रहा हूँ… · Listening…",
    thinking: "समझ रहा हूँ… · Thinking…",
    acting: "कर रहा हूँ… · Working…",
    waiting_for_user: "आपका जवाब? · Your answer?",
    done: "",
    error: "",
  };

  function settleSoon() {
    clearTimeout(fadeTimer);
    fadeTimer = setTimeout(() => {
      if (phase === "done" || phase === "error") {
        phase = "idle";
        line = "";
        heard = "";
      }
    }, 3500);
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
        if (payload.text) line = payload.text;
        if (phase === "listening" && prev !== "listening") {
          stopSpeaking();
          heard = "";
          line = "";
          earcon.listen();
        }
        if (phase === "done") {
          earcon.done();
          ask = null;
          settleSoon();
        }
        if (phase === "error") {
          earcon.error();
          ask = null;
          settleSoon();
        }
        if (phase === "idle") ask = null;
      }),
      listen<HeardEvent>("kartam://heard", ({ payload }) => {
        heard = payload.text;
        if (payload.final) earcon.heard();
      }),
      listen<SayEvent>("kartam://say", ({ payload }) => {
        if (payload.clip === "rate_slower") slower();
        if (payload.text) {
          line = payload.text;
          speak(payload.text);
        }
      }),
      listen<AskEvent>("kartam://ask", ({ payload }) => {
        ask = payload;
        line = payload.question;
        earcon.ask();
        speak(payload.question);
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
      if (phase === "offline") {
        phase = s.state;
        if (s.text) line = s.text;
      }
    });
    return () => offs.forEach((p) => p.then((off) => off()));
  });

  async function submitTyped(e: SubmitEvent) {
    e.preventDefault();
    const text = typed.trim();
    typed = "";
    await closeTyping();
    if (text) await invoke("send_text", { text });
  }

  async function closeTyping() {
    typing = false;
    await invoke("end_typing");
  }

  async function answer(yes: boolean) {
    await invoke("send_text", { text: yes ? "हाँ" : "नहीं" });
  }
</script>

<main class="stage">
  <section
    class="pill"
    class:expanded
    data-state={phase}
    role="status"
    aria-live="polite"
    aria-label="Kartam"
  >
    <div class="orb" aria-hidden="true">
      <span class="ring"></span>
      <svg viewBox="0 0 24 24" class="mic"
        ><path
          d="M12 15a3 3 0 0 0 3-3V6a3 3 0 0 0-6 0v6a3 3 0 0 0 3 3Zm5-3a5 5 0 0 1-10 0H5a7 7 0 0 0 6 6.92V21h2v-2.08A7 7 0 0 0 19 12Z"
        /></svg
      >
    </div>

    <div class="body">
      {#if typing}
        <form onsubmit={submitTyped}>
          <input
            bind:this={input}
            bind:value={typed}
            placeholder="Type a command · कमांड लिखें"
            aria-label="Type a command"
            onkeydown={(e) => e.key === "Escape" && closeTyping()}
          />
        </form>
      {:else}
        {#if heard}<p class="heard">“{heard}”</p>{/if}
        <p class="line">{line || label[phase]}</p>
      {/if}
    </div>

    {#if ask?.kind === "confirm"}
      <div class="choices">
        <button class="yes" onclick={() => answer(true)}>हाँ · Yes</button>
        <button class="no" onclick={() => answer(false)}>नहीं · No</button>
      </div>
    {/if}
  </section>
</main>
