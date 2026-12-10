<script lang="ts">
  import { listen } from "@tauri-apps/api/event";
  import { invoke } from "@tauri-apps/api/core";
  import { onMount, tick } from "svelte";
  import { fly } from "svelte/transition";
  import { cubicOut } from "svelte/easing";
  import type { AskEvent, HeardEvent, SayEvent, State, StatusEvent } from "./lib/types";
  import { speak, stopSpeaking, slower } from "./lib/speech";
  import { earcon } from "./lib/earcons";
  import Mark from "./lib/Mark.svelte";

  let phase = $state<State>("offline");
  let heard = $state(""); // what the user said
  let reply = $state(""); // what Kartam said
  let doing = $state(""); // what Kartam is doing right now ("Opening Chrome")
  let ask = $state<AskEvent | null>(null);
  let speaking = $state(false);
  let followUp = $state(false); // listening again after an answer, without a key press
  let typing = $state(false);
  let typed = $state("");
  let input: HTMLInputElement | undefined = $state();
  let dock: HTMLElement | undefined = $state();
  let fadeTimer: ReturnType<typeof setTimeout> | undefined;

  const listening = $derived(phase === "listening");
  const working = $derived(phase === "thinking" || phase === "acting");
  const busy = $derived(speaking || listening || working || phase === "waiting_for_user");
  const card = $derived(!typing && (!!ask || !!reply || (!!heard && !listening)));
  const mode = $derived(
    phase === "offline" ? "offline"
    : listening ? "listening"
    : speaking ? "speaking"
    : working ? "thinking"
    : "idle",
  );
  const label = $derived(
    phase === "offline" ? "Kartam is connecting"
    : listening ? (followUp ? "Listening for your reply" : "Listening")
    : working ? (doing || "Thinking")
    : speaking ? "Speaking"
    : "Kartam is ready. Press Control Shift Space to talk",
  );

  function clearSoon(ms = 6000) {
    clearTimeout(fadeTimer);
    fadeTimer = setTimeout(() => {
      if (!speaking && !ask && ["done", "error", "idle"].includes(phase)) {
        phase = "idle";
        reply = heard = doing = "";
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

  // Clicks over the dock reach the overlay; everywhere else they go to the apps underneath.
  function reportRect() {
    if (!dock) return;
    const r = dock.getBoundingClientRect();
    const k = window.devicePixelRatio || 1;
    invoke("set_hit_rect", {
      rect: [Math.floor(r.left * k), Math.floor(r.top * k), Math.ceil(r.width * k), Math.ceil(r.height * k)],
    });
  }
  $effect(() => {
    if (!dock) return;
    const ro = new ResizeObserver(reportRect);
    ro.observe(dock);
    return () => ro.disconnect();
  });

  /** The kill switch. Ctrl+Shift+X does the same from any app. Silent on purpose. */
  function stopAll(e?: Event) {
    e?.stopPropagation();
    invoke("cancel");
  }

  function onKilled() {
    stopSpeaking();
    speaking = followUp = false;
    ask = null;
    phase = "idle";
    reply = heard = doing = "";
  }

  function pillClick() {
    if (phase === "offline" || typing) return;
    if (busy) return stopAll();
    invoke("toggle_listen");
  }

  onMount(() => {
    const offs = [
      listen<StatusEvent>("kartam://status", ({ payload }) => {
        const prev = phase;
        phase = payload.state;
        if (phase === "listening" && prev !== "listening") {
          clearTimeout(fadeTimer);
          stopSpeaking();
          speaking = false;
          heard = doing = "";
          if (!ask) reply = "";
          earcon.listen();
        }
        if (phase === "thinking") {
          clearTimeout(fadeTimer);
          reply = "";
        }
        if (phase === "acting") {
          clearTimeout(fadeTimer);
          if (payload.text) doing = payload.text;
        }
        if (phase === "done") {
          earcon.done();
          ask = null;
          doing = "";
          if (!speaking) clearSoon();
        }
        if (phase === "error") {
          earcon.error();
          ask = null;
          doing = "";
          if (payload.text) reply = payload.text;
          clearSoon();
        }
        if (phase === "idle") {
          ask = null;
          doing = "";
          if (followUp) {
            followUp = false; // a follow-up window that heard nothing closes quietly
            clearSoon(2500);
          } else if (!speaking && !reply) {
            heard = "";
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
      listen("kartam://killed", onKilled),
      listen("kartam://typing", async () => {
        typing = true;
        await tick();
        input?.focus();
      }),
    ];
    // Catch up on anything that happened before the listeners were ready.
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
  <div class="dock" bind:this={dock}>
    {#if card}
      <section
        class="card"
        role="status"
        aria-live="polite"
        transition:fly={{ y: 10, duration: 220, easing: cubicOut }}
      >
        {#if heard}<p class="you">{heard}</p>{/if}
        {#if reply}<p class="reply">{reply}</p>{/if}
        {#if ask?.kind === "confirm"}
          <div class="choices">
            <button class="choice yes" onclick={() => answer(true)}>Yes</button>
            <button class="choice" onclick={() => answer(false)}>No</button>
          </div>
        {/if}
      </section>
    {/if}

    {#if typing}
      <form class="pill typing" onsubmit={submitTyped}>
        <Mark size={18} />
        <input
          bind:this={input}
          bind:value={typed}
          placeholder="Ask or tell Kartam anything"
          aria-label="Type to Kartam"
          onkeydown={(e) => e.key === "Escape" && closeTyping()}
        />
      </form>
    {:else}
      <!-- svelte-ignore a11y_click_events_have_key_events -->
      <div
        class="pill"
        class:rest={!busy && !card}
        class:offline={phase === "offline"}
        data-mode={mode}
        role="button"
        tabindex="-1"
        aria-label={label}
        title={busy ? "Click to stop (Ctrl+Shift+X)" : "Click or Ctrl+Shift+Space to talk"}
        onclick={pillClick}
      >
        <Mark size={busy || card ? 20 : 14} {mode} />

        {#if listening || speaking}
          <span class="wave" class:talk={speaking} aria-hidden="true">
            {#each Array(9) as _, i (i)}<i style="--i:{i}"></i>{/each}
          </span>
        {:else if working}
          <span class="doing">{doing || "Thinking"}</span>
        {/if}

        {#if busy}
          <button class="stop" onclick={stopAll} aria-label="Stop everything">
            <span></span>
          </button>
        {/if}
      </div>
    {/if}
  </div>
</main>
