// Mirrors the events emitted by src-tauri/src/client.rs.
export type State =
  | "offline"
  | "idle"
  | "listening"
  | "thinking"
  | "acting"
  | "waiting_for_user"
  | "done"
  | "error";

export interface StatusEvent {
  state: State;
  text?: string | null;
}
export interface HeardEvent {
  text: string;
  final: boolean;
}
export interface SayEvent {
  text: string;
  clip?: string | null;
  follow_up?: boolean;
}
export interface AskEvent {
  question: string;
  kind: "confirm" | "choice" | "free";
}
