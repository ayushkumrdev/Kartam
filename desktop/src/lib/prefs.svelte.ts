// The user's preferences, shared by both windows. Both pages come from the same origin, so
// localStorage is shared, and the `storage` event tells the other window when one changes.
// The ones the device and the server need (languages, vision) are also sent to Rust.

import { invoke } from "./bridge";

export interface Prefs {
  /** Speak answers and questions aloud. Off: they appear on screen only. */
  speakAnswers: boolean;
  /** Short tones when Kartam starts listening, finishes, asks or fails. */
  sounds: boolean;
  /** Keep the logo and the overlay still (Windows' own setting is always respected too). */
  reduceMotion: boolean;
  /** The language the user speaks (Indic Conformer code). English is always heard too. */
  speechLanguage: string;
  /** The language Kartam answers in. */
  replyLanguage: "en" | "hi";
  /** When nothing on the screen list matches, send a picture of the window to the vision
   *  model to find it. Off by default: the picture leaves the device. */
  vision: boolean;
}

export type BoolPref = { [K in keyof Prefs]: Prefs[K] extends boolean ? K : never }[keyof Prefs];

/** Languages speech recognition can be set to: Indic Conformer's 22 and English. */
export const SPEECH_LANGUAGES: { code: string; name: string }[] = [
  { code: "hi", name: "हिन्दी · Hindi" },
  { code: "en", name: "English" },
  { code: "bn", name: "বাংলা · Bengali" },
  { code: "mr", name: "मराठी · Marathi" },
  { code: "ta", name: "தமிழ் · Tamil" },
  { code: "te", name: "తెలుగు · Telugu" },
  { code: "gu", name: "ગુજરાતી · Gujarati" },
  { code: "kn", name: "ಕನ್ನಡ · Kannada" },
  { code: "ml", name: "മലയാളം · Malayalam" },
  { code: "pa", name: "ਪੰਜਾਬੀ · Punjabi" },
  { code: "or", name: "ଓଡ଼ିଆ · Odia" },
  { code: "as", name: "অসমীয়া · Assamese" },
  { code: "ur", name: "اردو · Urdu" },
  { code: "ne", name: "नेपाली · Nepali" },
  { code: "mai", name: "मैथिली · Maithili" },
  { code: "kok", name: "कोंकणी · Konkani" },
  { code: "doi", name: "डोगरी · Dogri" },
  { code: "sa", name: "संस्कृतम् · Sanskrit" },
  { code: "ks", name: "کٲشُر · Kashmiri" },
  { code: "sd", name: "سنڌي · Sindhi" },
  { code: "mni", name: "ꯃꯤꯇꯩꯂꯣꯟ · Manipuri" },
  { code: "sat", name: "ᱥᱟᱱᱛᱟᱲᱤ · Santali" },
  { code: "brx", name: "बड़ो · Bodo" },
];

const KEY = "kartam.prefs";
const DEFAULTS: Prefs = {
  speakAnswers: true,
  sounds: true,
  reduceMotion: false,
  speechLanguage: "hi",
  replyLanguage: "en",
  vision: false,
};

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

/** Tell the device (and through it the server) what it needs to know. */
function sendToDevice() {
  invoke("set_prefs", {
    replyLanguage: prefs.replyLanguage,
    speechLanguages: [prefs.speechLanguage],
    vision: prefs.vision,
  }).catch(() => {});
}

export function setPref<K extends keyof Prefs>(key: K, value: Prefs[K]) {
  prefs[key] = value;
  localStorage.setItem(KEY, JSON.stringify(prefs));
  applyMotion();
  if (key === "speechLanguage" || key === "replyLanguage" || key === "vision") sendToDevice();
}

window.addEventListener("storage", (e) => {
  if (e.key !== KEY) return;
  Object.assign(prefs, load());
  applyMotion();
});
applyMotion();
// Every start: the device begins with its defaults until the saved choice arrives.
sendToDevice();
