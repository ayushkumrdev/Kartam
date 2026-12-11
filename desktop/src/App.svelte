<!-- One bundle, two windows: the overlay pill, and the main Kartam window ("main"). -->
<script lang="ts">
  import Overlay from "./Overlay.svelte";
  import Home from "./Home.svelte";

  let { win }: { win: string } = $props();
</script>

{#if win === "main"}
  <Home />
{:else}
  <Overlay />
{/if}
