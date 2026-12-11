//! Connection to the Kartam gateway. One WebSocket, reconnects on its own.
//! The laptop routes what it can itself (see `local`); the server plans the rest. Every
//! action the server sends passes the laptop's safety checks before it runs.

use std::{sync::Arc, time::Duration};

use futures_util::{SinkExt, StreamExt};
use serde_json::json;
use tauri::{AppHandle, Emitter};
use tokio::sync::mpsc::{unbounded_channel, UnboundedReceiver, UnboundedSender};
use tokio_tungstenite::{
    connect_async,
    tungstenite::{client::IntoClientRequest, http::HeaderValue, Message},
};

use crate::auth;
use crate::local::{Runtime, Source};
use crate::protocol::{ClientMsg, Outcome, ServerMsg, Tool, LOCAL_ROUTING, PROTOCOL_VERSION};

pub enum Out {
    Json(ClientMsg),
    Audio(Vec<u8>),
}

pub type Sender = UnboundedSender<Out>;

pub fn channel() -> (Sender, UnboundedReceiver<Out>) {
    unbounded_channel()
}

pub fn spawn(app: AppHandle, url: String, rt: Arc<Runtime>, rx: UnboundedReceiver<Out>) {
    tauri::async_runtime::spawn(run(app, url, rt, rx));
}

async fn run(
    app: AppHandle,
    url: String,
    rt: Arc<Runtime>,
    mut rx: UnboundedReceiver<Out>,
) {
    let mut backoff = Duration::from_millis(500);
    loop {
        rt.set_online(false);
        rt.emit_status("offline", None);
        let request = match connect_request(&url).await {
            Ok(r) => r,
            Err(e) => {
                // Bad credentials won't fix themselves quickly: retry slowly.
                log::error!("auth: {e:#}");
                rt.emit_status("error", Some("सर्वर ने यह लैपटॉप नहीं पहचाना · Server refused this laptop"));
                tokio::time::sleep(Duration::from_secs(30)).await;
                while rx.try_recv().is_ok() {}
                continue;
            }
        };
        let ws = match connect_async(request).await {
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

        let prefs = rt.prefs();
        let hello = ClientMsg::Hello {
            protocol: PROTOCOL_VERSION,
            client_version: env!("CARGO_PKG_VERSION").into(),
            os: "windows".into(),
            reply_language: prefs.reply_language,
            capabilities: vec![LOCAL_ROUTING.into()],
            speech_languages: prefs.speech_languages,
            vision: prefs.vision,
        };
        if sink.send(Message::text(serde_json::to_string(&hello).unwrap())).await.is_err() {
            continue;
        }
        rt.set_online(true);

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
                        Some(Ok(Message::Text(t))) => handle(&app, &rt, t.as_str()),
                        Some(Ok(Message::Close(_))) | None | Some(Err(_)) => break,
                        _ => {}
                    }
                }
            }
        }
        log::warn!("disconnected; reconnecting");
    }
}

/// The WebSocket request, with a fresh session token when this laptop has device credentials.
async fn connect_request(
    url: &str,
) -> anyhow::Result<tokio_tungstenite::tungstenite::handshake::client::Request> {
    let mut req = url.into_client_request()?;
    if let Some(token) = auth::session_token(url).await? {
        req.headers_mut()
            .insert("Authorization", HeaderValue::from_str(&format!("Bearer {token}"))?);
    }
    Ok(req)
}

fn handle(app: &AppHandle, rt: &Arc<Runtime>, raw: &str) {
    let msg: ServerMsg = match serde_json::from_str(raw) {
        Ok(m) => m,
        Err(e) => {
            log::warn!("bad server message: {e}");
            return;
        }
    };
    match msg {
        ServerMsg::Status { state, text } => {
            if matches!(state.as_str(), "idle" | "done" | "error") {
                rt.on_server_settled();
            }
            rt.emit_status(&state, text.as_deref());
        }
        ServerMsg::Heard { text, is_final } => {
            let _ = app.emit("kartam://heard", json!({ "text": text, "final": is_final }));
            if is_final {
                // Speech is recognised on the server, but routed here: laptop first.
                rt.on_user_text(&text, Source::Heard);
            }
        }
        ServerMsg::Say { text, clip } => {
            let _ = app.emit("kartam://say", json!({ "text": text, "clip": clip }));
        }
        ServerMsg::Done { text, ok, route, follow_up } => {
            log::info!("server done ok={ok} route={route}");
            rt.on_server_settled();
            if !text.is_empty() {
                let _ = app.emit("kartam://say", json!({ "text": text, "follow_up": follow_up }));
            }
        }
        ServerMsg::Action { action_id, action } => {
            if action.tool == Tool::AskUser {
                // The answer comes back as speech (a new transcript) or a Yes/No button.
                let kind = action.str_arg("kind").unwrap_or("free");
                rt.on_server_ask(kind);
                let _ = app.emit(
                    "kartam://ask",
                    json!({
                        "question": action.str_arg("question").unwrap_or_default(),
                        "kind": kind,
                    }),
                );
                return;
            }
            rt.on_server_action();
            let rt = Arc::clone(rt);
            tauri::async_runtime::spawn(async move {
                let worker = Arc::clone(&rt);
                let out = tokio::task::spawn_blocking(move || worker.run_action(&action))
                    .await
                    .unwrap_or_else(|e| Outcome::fail(format!("tool crashed: {e}")));
                rt.report(action_id, out);
            });
        }
    }
}
