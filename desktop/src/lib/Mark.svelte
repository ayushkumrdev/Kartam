<!--
  The Kartam mark, alive: the six petals of docs/brand/kartam-mark.png as separate layers
  (make_icons.py writes them), so each petal can move on its own. The motion says what Kartam
  is doing, and nothing else:

    idle       still. Hovering opens the flower a little (`open`)
    listening  a wave runs round the petals; with `level` they open with the voice
    thinking   the flower turns and the petals pulse in sequence, like a spinner
    acting     the same, faster
    speaking   the petals swell in turn
    asking     the flower sways, half open, waiting for the answer
    done       one bloom: petals spring out and settle
    error      one wilt: petals pull in, then recover
    offline    grey and slightly closed, breathing slowly while it reconnects

  Motion follows Windows' "animation effects" setting and Kartam's own Reduce motion switch.
-->
<script lang="ts" module>
  export type MarkMode =
    | "idle"
    | "offline"
    | "listening"
    | "thinking"
    | "acting"
    | "speaking"
    | "asking"
    | "done"
    | "error";
</script>

<script lang="ts">
  import p0 from "./petals/petal-0.png";
  import p1 from "./petals/petal-1.png";
  import p2 from "./petals/petal-2.png";
  import p3 from "./petals/petal-3.png";
  import p4 from "./petals/petal-4.png";
  import p5 from "./petals/petal-5.png";

  const PETALS = [p0, p1, p2, p3, p4, p5];

  let {
    size = 22,
    mode = "idle",
    open = false,
    level = 0,
  }: { size?: number; mode?: MarkMode; open?: boolean; level?: number } = $props();
</script>

<span
  class="mark {mode}"
  class:open
  style="--s:{size}px; --lvl:{Math.max(0, Math.min(1, level))}"
  aria-hidden="true"
>
  <span class="spin">
    {#each PETALS as src, k (k)}
      <img class="petal" {src} style="--k:{k}" alt="" draggable="false" />
    {/each}
  </span>
</span>

<style>
  .mark {
    --spring: cubic-bezier(0.34, 1.56, 0.64, 1);
    position: relative;
    display: inline-block;
    flex: none;
    width: var(--s);
    height: var(--s);
    transition:
      filter 0.4s ease,
      opacity 0.4s ease,
      width 0.3s var(--spring),
      height 0.3s var(--spring);
  }
  .spin {
    position: absolute;
    inset: 0;
    transition: transform 0.6s var(--spring);
  }
  .petal {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    transform-origin: 50% 50%;
    user-select: none;
    -webkit-user-drag: none;
    transition:
      transform 0.45s var(--spring) calc(var(--k) * 30ms),
      opacity 0.3s ease;
  }

  /* Hover: the flower opens a little and turns towards you. */
  .open .spin {
    transform: rotate(24deg);
  }
  .open .petal {
    transform: scale(1.08);
  }

  .offline {
    filter: grayscale(1);
    opacity: 0.5;
  }
  .offline .spin {
    animation: breathe 3.2s ease-in-out infinite;
  }
  .offline .petal {
    transform: scale(0.92);
  }

  .listening .spin {
    animation: turn 9s linear infinite;
  }
  .listening .petal {
    animation: ripple 1.1s ease-in-out infinite;
    animation-delay: calc(var(--k) * 0.18s - 1.1s);
  }

  .thinking .spin,
  .acting .spin {
    animation: turn 2.2s linear infinite;
  }
  .thinking .petal,
  .acting .petal {
    animation: chase 2.2s ease-in-out infinite;
    animation-delay: calc(var(--k) * -0.3667s);
  }
  .acting .spin,
  .acting .petal {
    animation-duration: 1.4s;
  }
  .acting .petal {
    animation-delay: calc(var(--k) * -0.2333s);
  }

  .speaking .petal {
    animation: swell 0.8s ease-in-out infinite alternate;
    animation-delay: calc(var(--k) * -0.4s);
  }

  .asking .spin {
    animation: sway 2.6s ease-in-out infinite;
  }
  .asking .petal {
    transform: scale(1.05);
  }

  .done .spin {
    animation: settle 0.9s var(--spring) both;
  }
  .done .petal {
    animation: bloom 0.9s var(--spring) both;
    animation-delay: calc(var(--k) * 40ms);
  }

  .error {
    filter: saturate(0.6);
  }
  .error .spin {
    animation: shake 0.5s ease both;
  }
  .error .petal {
    animation: wilt 0.7s ease both;
  }

  @keyframes turn {
    to {
      transform: rotate(360deg);
    }
  }
  @keyframes breathe {
    50% {
      transform: scale(0.94);
    }
  }
  @keyframes ripple {
    0%,
    100% {
      transform: scale(1);
    }
    50% {
      transform: scale(calc(1.1 + var(--lvl) * 0.16));
    }
  }
  @keyframes chase {
    0%,
    100% {
      opacity: 1;
      transform: scale(1.04);
    }
    50% {
      opacity: 0.35;
      transform: scale(0.93);
    }
  }
  @keyframes swell {
    from {
      transform: scale(0.97);
    }
    to {
      transform: scale(1.1);
    }
  }
  @keyframes sway {
    0%,
    100% {
      transform: rotate(-10deg);
    }
    50% {
      transform: rotate(10deg);
    }
  }
  @keyframes settle {
    from {
      transform: rotate(-60deg);
    }
  }
  @keyframes bloom {
    0% {
      opacity: 0.4;
      transform: scale(0.6);
    }
    60% {
      opacity: 1;
      transform: scale(1.14);
    }
    100% {
      transform: scale(1);
    }
  }
  @keyframes wilt {
    30% {
      transform: scale(0.78);
    }
  }
  @keyframes shake {
    20%,
    60% {
      transform: translateX(-6%);
    }
    40%,
    80% {
      transform: translateX(6%);
    }
  }

  :global(html[data-motion="reduce"]) .mark *,
  :global(html[data-motion="reduce"]) .mark {
    animation: none !important;
    transition: none !important;
  }
  @media (prefers-reduced-motion: reduce) {
    .mark,
    .mark * {
      animation: none !important;
      transition: none !important;
    }
  }
</style>
