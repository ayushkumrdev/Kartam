//! Kartam desktop: overlay, microphone, hotkeys and the action layer.

// The action layer is Windows-only; on other hosts (CI lint) parts of it are unused.
#![cfg_attr(not(windows), allow(dead_code))]

mod audio;
mod auth;
mod client;
mod local;
mod overlay;
mod protocol;
mod safety;
mod tools;

use std::sync::{Arc, Mutex};

use tauri::{Emitter, Manager, State};
use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut, ShortcutState};

use client::Out;
use local::{Runtime, Source};
use protocol::ClientMsg;

/// Default gateway for development. Set KARTAM_SERVER to point at the GPU cluster.
const DEFAULT_SERVER: &str = "ws://127.0.0.1:8765/v1/session";

struct Core {
    tx: client::Sender,
    rt: Arc<Runtime>,
    recording: Mutex<Option<audio::Recording>>,
}

impl Core {
    /// The hotkey: starts listening, or (if already listening) ends the turn now. Listening
    /// also ends by itself when the user stops talking, so one press is enough.
    fn toggle_listening(&self, app: &tauri::AppHandle) {
        let listening = self.recording.lock().unwrap_or_else(|e| e.into_inner()).is_some();
        if listening {
            self.end_listening(audio::Endpoint::SpeechEnded);
        } else {
            self.start_listening(app, false);
        }
    }

    /// `follow_up`: Kartam just answered or asked something and listens for the reply
    /// without a key press; it gives up sooner if the user says nothing.
    fn start_listening(&self, app: &tauri::AppHandle, follow_up: bool) {
        let mut rec = self.recording.lock().unwrap_or_else(|e| e.into_inner());
        if rec.is_some() {
            return;
        }
        if !self.rt.is_online() {
            // Speech is recognised on the server: say so instead of listening into the void.
            self.rt.emit_status("error", Some("Can't reach the Kartam server. Type with Ctrl+Shift+K."));
            return;
        }
        let _ = self.tx.send(Out::Json(ClientMsg::AudioStart {
            codec: "pcm16".into(),
            sample_rate: audio::SAMPLE_RATE,
        }));
        self.rt.emit_status("listening", None);
        let (atx, mut arx) = tokio::sync::mpsc::unbounded_channel::<Vec<u8>>();
        let handle = app.clone();
        let on_end = move |end: audio::Endpoint| {
            // Runs on the audio thread, which must not stop its own stream: hand it off.
            std::thread::spawn(move || handle.state::<Core>().end_listening(end));
        };
        let no_speech_ms = if follow_up { 6_000 } else { 8_000 };
        match audio::start(atx, no_speech_ms, on_end) {
            Ok(r) => {
                *rec = Some(r);
                let tx = self.tx.clone();
                tauri::async_runtime::spawn(async move {
                    while let Some(chunk) = arx.recv().await {
                        if tx.send(Out::Audio(chunk)).is_err() {
                            break;
                        }
                    }
                });
            }
            Err(e) => {
                log::error!("microphone: {e}");
                let _ = self.tx.send(Out::Json(ClientMsg::AudioEnd));
                self.rt.emit_status("error", Some("No microphone found"));
            }
        }
    }

    /// Kill switch: stop listening (sending nothing), stop every action, here and on the server.
    fn kill(&self) {
        self.end_listening(audio::Endpoint::NoSpeech);
        self.rt.kill();
    }

    fn end_listening(&self, end: audio::Endpoint) {
        let Some(r) = self.recording.lock().unwrap_or_else(|e| e.into_inner()).take() else {
            return; // already ended (hotkey and silence can race)
        };
        drop(r); // stops the microphone
        log::info!("listening ended: {end:?}");
        if end == audio::Endpoint::NoSpeech {
            // Nothing said: don't send noise to the recogniser, which invents words from it.
            self.rt.emit_status("idle", None);
        } else {
            let _ = self.tx.send(Out::Json(ClientMsg::AudioEnd));
            self.rt.emit_status("thinking", None);
        }
    }
}

/// A typed command, or a Yes/No button answer. Tried on the laptop first.
#[tauri::command]
fn send_text(text: String, core: State<'_, Core>) {
    core.rt.on_user_text(&text, Source::Typed);
}

#[tauri::command]
fn cancel(core: State<'_, Core>) {
    core.kill();
}

/// After Kartam has spoken an answer or a question, listen for the reply: a conversation,
/// not a walkie-talkie.
#[tauri::command]
fn listen_again(app: tauri::AppHandle, core: State<'_, Core>) {
    core.start_listening(&app, true);
}

/// The pill was clicked: start listening, or finish if already listening.
#[tauri::command]
fn toggle_listen(app: tauri::AppHandle, core: State<'_, Core>) {
    core.toggle_listening(&app);
}

/// Stop listening without sending anything (Esc, or the user clicked the pill).
#[tauri::command]
fn stop_listening(core: State<'_, Core>) {
    core.end_listening(audio::Endpoint::NoSpeech);
}

/// Languages and the vision switch from the main window (also sent once at every start).
#[tauri::command]
fn set_prefs(
    reply_language: Option<String>,
    speech_languages: Option<Vec<String>>,
    vision: Option<bool>,
    core: State<'_, Core>,
) {
    core.rt.set_prefs(reply_language, speech_languages, vision);
}

#[tauri::command]
fn current_status(core: State<'_, Core>) -> serde_json::Value {
    core.rt.current_status()
}

/// The dock's rectangle in physical pixels (x, y, width, height), or none when hidden.
/// Clicks over it reach the overlay; clicks anywhere else go to the apps underneath.
#[tauri::command]
fn set_hit_rect(rect: Option<(i32, i32, i32, i32)>) {
    overlay::set_hit_rect(rect);
}

/// "Quit Kartam" in the main window. Closing that window only hides it.
#[tauri::command]
fn quit_app(app: tauri::AppHandle) {
    app.exit(0);
}

#[tauri::command]
fn end_typing(app: tauri::AppHandle) {
    if let Some(win) = app.get_webview_window("overlay") {
        overlay::end_typing(&win);
    }
}

pub fn run() {
    env_logger::Builder::from_env(env_logger::Env::default().default_filter_or("info")).init();

    let listen_key = Shortcut::new(Some(Modifiers::CONTROL | Modifiers::SHIFT), Code::Space);
    let type_key = Shortcut::new(Some(Modifiers::CONTROL | Modifiers::SHIFT), Code::KeyK);
    // The kill switch: works from any app, at any moment.
    let kill_key = Shortcut::new(Some(Modifiers::CONTROL | Modifiers::SHIFT), Code::KeyX);

    tauri::Builder::default()
        // Launching Kartam again brings the main window back instead of starting a second copy.
        .plugin(tauri_plugin_single_instance::init(|app, _, _| {
            if let Some(main) = app.get_webview_window("main") {
                let _ = main.show();
                let _ = main.unminimize();
                let _ = main.set_focus();
            }
        }))
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(move |app, shortcut, event| {
                    if event.state() != ShortcutState::Pressed {
                        return;
                    }
                    let core = app.state::<Core>();
                    if shortcut == &kill_key {
                        core.kill();
                    } else if shortcut == &listen_key {
                        core.toggle_listening(app);
                    } else if shortcut == &type_key {
                        if let Some(win) = app.get_webview_window("overlay") {
                            overlay::begin_typing(&win);
                            let _ = app.emit("kartam://typing", ());
                        }
                    }
                })
                .build(),
        )
        .setup(move |app| {
            let url = std::env::var("KARTAM_SERVER").unwrap_or_else(|_| DEFAULT_SERVER.into());
            let lang = std::env::var("KARTAM_LANGUAGE").unwrap_or_else(|_| "en".into());
            // Compile the matcher's rules now, so the first command is instant.
            std::thread::spawn(local::matcher::warm_up);
            let (tx, rx) = client::channel();
            let rt = Runtime::new(app.handle().clone(), tx.clone(), lang);
            client::spawn(app.handle().clone(), url, Arc::clone(&rt), rx);
            app.manage(Core { tx, rt, recording: Mutex::new(None) });

            let win = app.get_webview_window("overlay").expect("overlay window");
            overlay::set_activatable(&win, false);
            overlay::place(&win)?;
            win.show()?;
            // Transparent pixels would otherwise swallow every click over the overlay's area.
            win.set_ignore_cursor_events(true)?;
            overlay::start_hit_testing(win.clone());

            let gs = app.global_shortcut();
            gs.register(listen_key)?;
            gs.register(type_key)?;
            if let Err(e) = gs.register(kill_key) {
                // Another app owns the combo: the Stop button and "stop" still work.
                log::warn!("kill switch hotkey unavailable: {e}");
            }
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            send_text,
            cancel,
            end_typing,
            current_status,
            set_prefs,
            set_hit_rect,
            listen_again,
            toggle_listen,
            stop_listening,
            quit_app
        ])
        .run(tauri::generate_context!())
        .expect("error while running Kartam");
}
