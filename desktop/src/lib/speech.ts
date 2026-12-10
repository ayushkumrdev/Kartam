// Spoken replies through Windows' own voices (WebView2): zero cost, offline, instant.
// Measured 2026-12-10: Mancha's sooktam2 took ~8 s per sentence, too slow for live replies.

let rate = 1.0;
let voices: SpeechSynthesisVoice[] = [];

function loadVoices() {
  voices = speechSynthesis.getVoices();
}
loadVoices();
speechSynthesis.onvoiceschanged = loadVoices;

const DEVANAGARI = /[ऀ-ॿ]/;

function pickVoice(text: string): SpeechSynthesisVoice | undefined {
  const want = DEVANAGARI.test(text) ? ["hi-IN"] : ["en-IN", "en-GB", "en-US"];
  for (const lang of want) {
    const v =
      voices.find((v) => v.lang === lang && /natural|online/i.test(v.name)) ??
      voices.find((v) => v.lang === lang);
    if (v) return v;
  }
  return undefined;
}

let current: SpeechSynthesisUtterance | null = null;

/** Speak `text`. `onEnd` runs only if it finished on its own (not when cut off). */
export function speak(text: string, onEnd?: () => void, onStart?: () => void) {
  if (!text) {
    onEnd?.();
    return;
  }
  speechSynthesis.cancel(); // never queue stale lines behind new ones
  const u = new SpeechSynthesisUtterance(text);
  const v = pickVoice(text);
  if (v) {
    u.voice = v;
    u.lang = v.lang;
  }
  u.rate = rate;
  u.onstart = () => onStart?.();
  u.onend = () => {
    if (current === u) {
      current = null;
      onEnd?.();
    }
  };
  u.onerror = () => {
    if (current === u) current = null;
  };
  current = u;
  speechSynthesis.speak(u);
}

export function stopSpeaking() {
  current = null; // cut off: its onEnd must not fire
  speechSynthesis.cancel();
}

export function slower() {
  rate = Math.max(0.6, rate - 0.15);
}
