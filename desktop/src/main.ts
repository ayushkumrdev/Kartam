import { mount } from "svelte";
import App from "./App.svelte";
import { inTauri, windowLabel } from "./lib/bridge";
import "./app.css";

const win = await windowLabel();
document.documentElement.dataset.window = win;
// Browser preview of the UI without the Rust side (`pnpm dev`). Never part of the app build.
if (!inTauri && import.meta.env.DEV) await import("./lib/demo");

export default mount(App, { target: document.getElementById("app")!, props: { win } });
