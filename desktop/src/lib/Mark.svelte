<!--
  The Kartam mark: a K whose arm ends in a saffron "action point" — the spot where Kartam acts.
  Same geometry as docs/brand/kartam-mark.svg. It animates with what Kartam is doing:
  idle breathes, listening ripples, thinking traces the strokes, speaking bounces the dot.
-->
<script lang="ts">
  let { size = 22, mode = "idle" }: {
    size?: number;
    mode?: "idle" | "offline" | "listening" | "thinking" | "speaking";
  } = $props();
  const id = `k${Math.random().toString(36).slice(2, 8)}`;
</script>

<svg
  class="mark {mode}"
  width={size}
  height={size}
  viewBox="0 0 64 64"
  aria-hidden="true"
>
  <defs>
    <linearGradient {id} x1="14" y1="12" x2="46" y2="48" gradientUnits="userSpaceOnUse">
      <stop offset="0" stop-color="#8B7BFF" />
      <stop offset=".55" stop-color="#C46BFF" />
      <stop offset="1" stop-color="#FF9A4D" />
    </linearGradient>
  </defs>
  <g
    fill="none"
    stroke="url(#{id})"
    stroke-linecap="round"
    stroke-linejoin="round"
    stroke-width="7.5"
  >
    <path class="stroke s1" pathLength="1" d="M19 13v38" />
    <path class="stroke s2" pathLength="1" d="M45 13 27 32l12.5 12.5" />
  </g>
  <circle class="ripple" cx="47" cy="51" r="4.8" />
  <circle class="dot" cx="47" cy="51" r="4.8" />
</svg>

<style>
  .mark {
    display: block;
    flex: none;
    overflow: visible;
  }
  .dot {
    fill: #ff9a4d;
    transform-box: fill-box;
    transform-origin: center;
  }
  .ripple {
    fill: none;
    stroke: #ff9a4d;
    stroke-width: 3;
    opacity: 0;
    transform-box: fill-box;
    transform-origin: center;
  }

  .offline {
    filter: grayscale(1);
    opacity: 0.45;
  }

  .idle .dot {
    animation: breathe 3.2s ease-in-out infinite;
  }

  .listening .dot {
    animation: beat 1.1s ease-in-out infinite;
  }
  .listening .ripple {
    animation: ripple 1.1s ease-out infinite;
  }

  .thinking .stroke {
    stroke-dasharray: 0.62 0.38;
    animation: trace 1.4s linear infinite;
  }
  .thinking .s2 {
    animation-delay: -0.35s;
  }
  .thinking .dot {
    animation: beat 1.4s ease-in-out infinite;
  }

  .speaking .dot {
    animation: hop 0.42s ease-in-out infinite alternate;
  }

  @keyframes breathe {
    50% {
      transform: scale(0.8);
      opacity: 0.75;
    }
  }
  @keyframes beat {
    50% {
      transform: scale(1.25);
    }
  }
  @keyframes ripple {
    from {
      transform: scale(1);
      opacity: 0.8;
    }
    to {
      transform: scale(3.4);
      opacity: 0;
    }
  }
  @keyframes trace {
    to {
      stroke-dashoffset: -1;
    }
  }
  @keyframes hop {
    to {
      transform: translate(0, -5px) scale(1.12);
    }
  }

  @media (prefers-reduced-motion: reduce) {
    .mark *,
    .mark {
      animation: none !important;
    }
  }
</style>
