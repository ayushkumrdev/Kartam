// The one door to the Rust side. Inside Tauri it is the real IPC; in a plain browser
// (`pnpm dev`, for working on the UI) it falls back to a local event bus that the dev-only
// demo in ./demo.ts drives, so every screen can be previewed without the app.

import { invoke as tauriInvoke } from "@tauri-apps/api/core";
import { listen as tauriListen, type UnlistenFn } from "@tauri-apps/api/event";

export const inTauri = typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;

type Handler = (e: { payload: any }) => void;
const bus = new Map<string, Set<Handler>>();

/** Browser preview only: deliver an event as if Rust had emitted it. */
export function emitLocal(event: string, payload: unknown = null) {
  bus.get(event)?.forEach((h) => h({ payload }));
}

export function listen<T>(event: string, handler: (e: { payload: T }) => void): Promise<UnlistenFn> {
  if (inTauri) return tauriListen<T>(event, handler);
  const set = bus.get(event) ?? new Set<Handler>();
  set.add(handler as Handler);
  bus.set(event, set);
  return Promise.resolve(() => set.delete(handler as Handler));
}

type Fake = (args?: Record<string, unknown>) => unknown;
let fake: Record<string, Fake> = {};

/** Browser preview only: how each command behaves without the Rust side. */
export function setFakeCommands(commands: Record<string, Fake>) {
  fake = commands;
}

export async function invoke<T = void>(cmd: string, args?: Record<string, unknown>): Promise<T> {
  if (inTauri) return tauriInvoke<T>(cmd, args);
  return (fake[cmd]?.(args) ?? null) as T;
}

/** Which window this page is: the overlay pill or the main Kartam window. */
export async function windowLabel(): Promise<string> {
  if (inTauri) {
    const { getCurrentWindow } = await import("@tauri-apps/api/window");
    return getCurrentWindow().label;
  }
  return new URLSearchParams(location.search).get("window") ?? "overlay";
}

/** Bring the main Kartam window to the front (from the overlay's right-click). */
export async function openMainWindow() {
  if (!inTauri) return;
  const { Window } = await import("@tauri-apps/api/window");
  const main = await Window.getByLabel("main");
  if (!main) return;
  await main.show();
  await main.unminimize();
  await main.setFocus();
}
