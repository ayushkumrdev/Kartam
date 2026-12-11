<!--
  The overlay: one small pill above the taskbar, with the living Kartam mark in it. It grows
  only while Kartam is doing something, and a card above it shows what was said. Right-click
  the pill to open the main Kartam window.
-->
<script lang="ts">
  import { onMount, tick } from "svelte";
  import { fly } from "svelte/transition";
  import { cubicOut } from "svelte/easing";
  import { invoke, listen, openMainWindow } from "./lib/bridge";
  import type { AskEvent, HeardEvent, SayEvent, State, StatusEvent } from "./lib/types";
  import { speak, stopSpeaking, slower } from "./lib/speech";
  import { earcon } from "./lib/earcons";
  import { prefs } from "./lib/prefs.svelte";
  import Mark, { type MarkMode } from "./lib/Mark.svelte";

  let phase = $state<State>("offline");
  let heard = $state(""); // what the user said
  let reply = $state(""); // what Kartam said
  let doing = $state(""); // what Kartam is doing right now ("Opening Chrome")
  let ask = $state<AskEvent | null>(null);
  let speaking = $state(false);
  let followUp = $state(false); // listening again after an answer, without a key press
  let typing = $state(false);
  let typed = $state("");
  let hover = $state(false);
  let flash = $state<"done" | "error" | null>(null); // one bloom or one wilt of the mark
  let input: HTMLInputElement | undefined = $state();
  let dock: HTMLElement | undefined = $state();
  let fadeTimer: ReturnType<typeof setTimeout> | undefined;
  let flashTimer: ReturnType<typeof setTimeout> | undefined;

  const listening = $derived(phase === "listening");
  const working = $derived(phase === "thinking" || phase === "acting");
  const busy = $derived(speaking || listening || working || phase === "waiting_for_user");
  const card = $derived(!typing && (!!ask || !!reply || (!!heard && !listening)));
  const mode = $derived(
    phase === "offline" ? "offline"
    : listening ? "listening"
    : speaking ? "speaking"
    : working ? "thinking"
    : phase === "waiting_for_user" ? "asking"
    : "idle",
  );
  const markMode = $derived<MarkMode>(
    phase === "offline" ? "offline"
    : flash ? flash
    : listening ? "listening"
    : speaking ? "speaking"
    : phase === "acting" ? "acting"
    : phase === "thinking" ? "thinking"
    : ask ? "asking"
    : "idle",
  );
  const label = $derived(
    phase === "offline" ? "Kartam is connecting"
    : listening ? (followUp ? "Listening for your reply" : "Listening")
    : working ? (doing || "Thinking")
    : speaking ? "Speaking"
    : "Kartam is ready. Press Control Shift Space to talk",
  );

  function bloom(kind: "done" | "error") {
    flash = kind;
    clearTimeout(flashTimer);
    flashTimer = setTimeout(() => (flash = null), kind === "done" ? 1000 : 900);
  }

  function clearSoon(ms = 6000) {
    clearTimeout(fadeTimer);
    fadeTimer = setTimeout(() => {
      if (!speaking && !ask && ["done", "error", "idle"].includes(phase)) {
        phase = "idle";
        reply = heard = doing = "";
      }
    }, ms);
  }

  /** Show (and, unless the user turned it off, speak) a line; in a conversation, listen for
   *  the reply without a key press. Questions are always listened for. */
  function say(text: string, thenListen: boolean, isQuestion = false) {
    reply = text;
    const listenNext = () => {
      speaking = false;
      if (thenListen && phase !== "listening") {
        followUp = true;
        invoke("listen_again");
      } else {
        clearSoon();
      }
    };
    if (!prefs.speakAnswers) {
      if (isQuestion) listenNext();
      else clearSoon(9000); // time to read it
      return;
    }
    speak(text, listenNext, () => (speaking = true));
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
    flash = null;
    phase = "idle";
    reply = heard = doing = "";
  }

  function pillClick() {
    if (phase === "offline" || typing) return;
    if (busy) return stopAll();
    invoke("toggle_listen");
  }

  function pillMenu(e: MouseEvent) {
    e.preventDefault();
    openMainWindow();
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
          flash = null;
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
          bloom("done");
          ask = null;
          doing = "";
          if (!speaking) clearSoon();
        }
        if (phase === "error") {
          earcon.error();
          bloom("error");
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
        say(payload.question, true, true); // answer by voice, or with the buttons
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
      if (phase === "offline" && s) phase = s.state;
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
        class:failed={phase === "error"}
        role="status"
        aria-live="polite"
        transition:fly={{ y: 12, duration: 260, easing: cubicOut }}
      >
        {#if heard}<p class="you">{heard}</p>{/if}
        {#if reply}
          <div class="answer">
            <span class="answer-mark"><Mark size={15} /></span>
            <p class="reply">{reply}</p>
          </div>
        {/if}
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
        <Mark size={20} mode="asking" />
        <input
          bind:this={input}
          bind:value={typed}
          placeholder="Tell Kartam what to do"
          aria-label="Type to Kartam"
          onkeydown={(e) => e.key === "Escape" && closeTyping()}
        />
        <kbd class="enter" aria-hidden="true">Enter</kbd>
      </form>
    {:else}
      <!-- svelte-ignore a11y_click_events_have_key_events -->
      <div
        class="pill"
        class:rest={!busy && !card}
        class:offline={phase === "offline"}
        class:failed={phase === "error"}
        data-mode={mode}
        role="button"
        tabindex="-1"
        aria-label={label}
        title={busy ? "Click to stop (Ctrl+Shift+X)" : "Click to talk (Ctrl+Shift+Space). Right-click to open Kartam"}
        onclick={pillClick}
        oncontextmenu={pillMenu}
        onmouseenter={() => (hover = true)}
        onmouseleave={() => (hover = false)}
      >
        <Mark size={busy || card ? 24 : hover ? 20 : 17} mode={markMode} open={hover && !busy && phase !== "offline"} />

        {#if listening || speaking}
          <span class="wave" class:talk={speaking} aria-hidden="true">
            {#each Array(9) as _, i (i)}<i style="--i:{i}"></i>{/each}
          </span>
        {:else if working}
          <span class="doing">{doing || "Thinking"}</span>
        {:else if phase === "waiting_for_user"}
          <span class="doing still">Waiting for you</span>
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
