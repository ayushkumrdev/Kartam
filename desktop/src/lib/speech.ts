// Spoken replies. Uses Windows' own voices through WebView2 until server TTS is wired in:
// zero cost, works offline. Hindi voices (Kalpana, Hemant, Swara) ship with Windows.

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
    const v = voices.find((v) => v.lang === lang && /natural|online/i.test(v.name)) ??
      voices.find((v) => v.lang === lang);
    if (v) return v;
  }
  return undefined;
}

export function speak(text: string) {
  if (!text) return;
  speechSynthesis.cancel(); // never queue stale lines behind new ones
  const u = new SpeechSynthesisUtterance(text);
  const v = pickVoice(text);
  if (v) {
    u.voice = v;
    u.lang = v.lang;
  }
  u.rate = rate;
  speechSynthesis.speak(u);
}

export function stopSpeaking() {
  speechSynthesis.cancel();
}

export function slower() {
  rate = Math.max(0.6, rate - 0.15);
}
