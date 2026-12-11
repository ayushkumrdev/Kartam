// The user's preferences, shared by both windows. Both pages come from the same origin, so
// localStorage is shared, and the `storage` event tells the other window when one changes.

export interface Prefs {
  /** Speak answers and questions aloud. Off: they appear on screen only. */
  speakAnswers: boolean;
  /** Short tones when Kartam starts listening, finishes, asks or fails. */
  sounds: boolean;
  /** Keep the logo and the overlay still (Windows' own setting is always respected too). */
  reduceMotion: boolean;
}

const KEY = "kartam.prefs";
const DEFAULTS: Prefs = { speakAnswers: true, sounds: true, reduceMotion: false };

function load(): Prefs {
  try {
    return { ...DEFAULTS, ...JSON.parse(localStorage.getItem(KEY) ?? "{}") };
  } catch {
    return { ...DEFAULTS };
  }
}

export const prefs = $state<Prefs>(load());

function applyMotion() {
  document.documentElement.dataset.motion = prefs.reduceMotion ? "reduce" : "system";
}

export function setPref<K extends keyof Prefs>(key: K, value: Prefs[K]) {
  prefs[key] = value;
  localStorage.setItem(KEY, JSON.stringify(prefs));
  applyMotion();
}

window.addEventListener("storage", (e) => {
  if (e.key !== KEY) return;
  Object.assign(prefs, load());
  applyMotion();
});
applyMotion();
