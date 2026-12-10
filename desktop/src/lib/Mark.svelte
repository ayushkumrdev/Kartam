<!--
  The Kartam mark: six petals turning around one centre (docs/brand/kartam-mark.png).
  It moves only to say what Kartam is doing: still at rest, a slow turn while it thinks
  or acts, a gentle swell while it listens or speaks. Grey when offline.
-->
<script lang="ts">
  import src from "./kartam-mark.png";

  let { size = 22, mode = "idle" }: {
    size?: number;
    mode?: "idle" | "offline" | "listening" | "thinking" | "speaking";
  } = $props();
</script>

<img class="mark {mode}" {src} width={size} height={size} alt="" aria-hidden="true" draggable="false" />

<style>
  .mark {
    display: block;
    flex: none;
    user-select: none;
    -webkit-user-drag: none;
    transition:
      filter 0.3s ease,
      opacity 0.3s ease;
  }
  .offline {
    filter: grayscale(1);
    opacity: 0.45;
  }
  .thinking {
    animation: turn 2.4s linear infinite;
  }
  .listening {
    animation: swell 1.2s ease-in-out infinite;
  }
  .speaking {
    animation: swell 0.7s ease-in-out infinite;
  }

  @keyframes turn {
    to {
      transform: rotate(360deg);
    }
  }
  @keyframes swell {
    50% {
      transform: scale(1.12) rotate(12deg);
    }
  }

  @media (prefers-reduced-motion: reduce) {
    .mark {
      animation: none !important;
    }
  }
</style>
