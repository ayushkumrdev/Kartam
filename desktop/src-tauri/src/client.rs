//! Connection to the Sangam gateway. One WebSocket, reconnects on its own.
//! The server decides; this side acts and reports back.

use std::time::Duration;

use futures_util::{SinkExt, StreamExt};
use serde_json::json;
use tauri::{AppHandle, Emitter};
use tokio::sync::mpsc::{unbounded_channel, UnboundedReceiver, UnboundedSender};
use tokio_tungstenite::{connect_async, tungstenite::Message};

use crate::protocol::{ClientMsg, ServerMsg, Tool, PROTOCOL_VERSION};
use crate::tools;

pub enum Out {
    Json(ClientMsg),
    Audio(Vec<u8>),
}

pub type Sender = UnboundedSender<Out>;

pub fn spawn(app: AppHandle, url: String, reply_language: String) -> Sender {
    let (tx, rx) = unbounded_channel();
    let tx2 = tx.clone();
    tauri::async_runtime::spawn(run(app, url, reply_language, tx2, rx));
    tx
}

fn emit_status(app: &AppHandle, state: &str, text: Option<&str>) {
    let _ = app.emit("sangam://status", json!({ "state": state, "text": text }));
}

async fn run(
    app: AppHandle,
    url: String,
    lang: String,
    tx: Sender,
    mut rx: UnboundedReceiver<Out>,
) {
    let mut backoff = Duration::from_millis(500);
    loop {
        emit_status(&app, "offline", None);
        let ws = match connect_async(url.as_str()).await {
            Ok((ws, _)) => ws,
            Err(e) => {
                log::warn!("connect to {url} failed: {e}");
                tokio::time::sleep(backoff).await;
                backoff = (backoff * 2).min(Duration::from_secs(5));
                // Drop anything queued while offline; stale audio is useless.
                while rx.try_recv().is_ok() {}
                continue;
            }
        };
        backoff = Duration::from_millis(500);
        log::info!("connected to {url}");
        let (mut sink, mut stream) = ws.split();

        let hello = ClientMsg::Hello {
            protocol: PROTOCOL_VERSION,
            client_version: env!("CARGO_PKG_VERSION").into(),
            os: "windows".into(),
            reply_language: lang.clone(),
        };
        if sink.send(Message::text(serde_json::to_string(&hello).unwrap())).await.is_err() {
            continue;
        }

        loop {
            tokio::select! {
                out = rx.recv() => {
                    let Some(out) = out else { return };
                    let msg = match out {
                        Out::Json(m) => Message::text(serde_json::to_string(&m).unwrap()),
                        Out::Audio(b) => Message::binary(b),
                    };
                    if sink.send(msg).await.is_err() { break; }
                }
                incoming = stream.next() => {
                    match incoming {
                        Some(Ok(Message::Text(t))) => handle(&app, &tx, t.as_str()),
                        Some(Ok(Message::Close(_))) | None | Some(Err(_)) => break,
                        _ => {}
                    }
                }
            }
        }
        log::warn!("disconnected; reconnecting");
    }
}

fn handle(app: &AppHandle, tx: &Sender, raw: &str) {
    let msg: ServerMsg = match serde_json::from_str(raw) {
        Ok(m) => m,
        Err(e) => {
            log::warn!("bad server message: {e}");
            return;
        }
    };
    match msg {
        ServerMsg::Status { state, text } => emit_status(app, &state, text.as_deref()),
        ServerMsg::Heard { text, is_final } => {
            let _ = app.emit("sangam://heard", json!({ "text": text, "final": is_final }));
        }
        ServerMsg::Say { text, clip } => {
            let _ = app.emit("sangam://say", json!({ "text": text, "clip": clip }));
        }
        ServerMsg::Done { text, ok, route } => {
            log::info!("done ok={ok} route={route}");
            let _ = app.emit("sangam://say", json!({ "text": text }));
        }
        ServerMsg::Action { action_id, action } => {
            if action.tool == Tool::AskUser {
                // The answer comes back as speech (a new transcript) or a Yes/No button.
                let _ = app.emit(
                    "sangam://ask",
                    json!({
                        "question": action.str_arg("question").unwrap_or_default(),
                        "kind": action.str_arg("kind").unwrap_or("free"),
                    }),
                );
                return;
            }
            let tx = tx.clone();
            tauri::async_runtime::spawn(async move {
                let out = tokio::task::spawn_blocking(move || tools::execute(&action))
                    .await
                    .unwrap_or_else(|e| crate::protocol::Outcome::fail(format!("tool crashed: {e}")));
                let _ = tx.send(Out::Json(ClientMsg::Observation {
                    action_id,
                    ok: out.ok,
                    error: out.error,
                    screen: out.screen,
                    data: out.data,
                }));
            });
        }
    }
}
