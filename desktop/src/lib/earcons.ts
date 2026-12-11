// Short sounds that confirm what happened, so nobody waits in silence wondering.
// Synthesised, so there are no audio files to ship. Off when the user turns off Sound cues.

import { prefs } from "./prefs.svelte";

const ctx = new AudioContext();

function tone(freqs: number[], ms = 70, gap = 20, vol = 0.12) {
  if (!prefs.sounds) return;
  let t = ctx.currentTime;
  for (const f of freqs) {
    const o = ctx.createOscillator();
    const g = ctx.createGain();
    o.type = "sine";
    o.frequency.value = f;
    g.gain.setValueAtTime(0, t);
    g.gain.linearRampToValueAtTime(vol, t + 0.01);
    g.gain.exponentialRampToValueAtTime(0.0001, t + ms / 1000);
    o.connect(g).connect(ctx.destination);
    o.start(t);
    o.stop(t + ms / 1000 + 0.02);
    t += (ms + gap) / 1000;
  }
}

export const earcon = {
  listen: () => tone([660, 880]),
  heard: () => tone([880], 50),
  done: () => tone([784, 1047], 80),
  error: () => tone([330, 247], 120),
  ask: () => tone([880, 660, 880], 60),
};
