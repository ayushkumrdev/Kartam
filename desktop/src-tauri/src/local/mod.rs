//! Laptop-first routing (architecture v2, step 1).
//!
//! Every command, typed or heard, is tried here first: the command matcher and saved plans
//! run on the laptop, so "pause", "volume up" or "youtube pe kesariya chalao" finish without
//! a server call, and keep working when the network or the cluster is down. Only what the
//! laptop cannot answer, or what needs a confirmation question, goes to the server.
//!
//! Every action, local or from the server, passes the laptop's own safety checks first.

pub mod lexicon;
pub mod matcher;
pub mod plans;

use std::{
    sync::{
        atomic::{AtomicBool, AtomicU64, Ordering::SeqCst},
        Arc, Mutex, MutexGuard,
    },
    time::Instant,
};

use serde_json::json;
use tauri::{AppHandle, Emitter};

use crate::client::{Out, Sender};
use crate::protocol::{Action, ClientMsg, Outcome, Tool};
use crate::safety::{self, ConfirmGate, Verdict};
use crate::tools;
use lexicon::phrase;
use matcher::Match;
use plans::Plan;

/// The user's choices from the main window that the device and the server need.
#[derive(Debug, Clone)]
pub struct Prefs {
    pub reply_language: String,
    /// Theirs first; English is always heard too.
    pub speech_languages: Vec<String>,
    /// A picture of the window may go to the vision model when the list has no match.
    pub vision: bool,
}

#[derive(Default)]
struct State {
    gate: ConfirmGate,
    /// Kind of the server's open question ("confirm", "choice", "free"), if any.
    ask_kind: Option<String>,
    last_said: Option<String>,
    /// The server is working on a command we handed it.
    server_busy: bool,
}

pub struct Runtime {
    app: AppHandle,
    tx: Sender,
    prefs: Mutex<Prefs>,
    online: AtomicBool,
    /// Bumped by every new command and by stop; a running local plan checks it between steps.
    generation: AtomicU64,
    /// The last status shown, so an overlay that loads late can catch up.
    status: Mutex<serde_json::Value>,
    /// Generation of the local plan that is running, 0 if none.
    running: AtomicU64,
    state: Mutex<State>,
}

/// Where a command came from. Spoken commands are recognised on the server and come back as
/// `heard`; when the server is already waiting for an answer, it has used the text itself.
#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Source {
    Typed,
    Heard,
}

impl Runtime {
    pub fn new(app: AppHandle, tx: Sender, lang: String) -> Arc<Self> {
        let prefs = Prefs { reply_language: lang, speech_languages: Vec::new(), vision: false };
        Arc::new(Self {
            app,
            tx,
            prefs: Mutex::new(prefs),
            online: AtomicBool::new(false),
            generation: AtomicU64::new(0),
            status: Mutex::new(json!({ "state": "offline", "text": null })),
            running: AtomicU64::new(0),
            state: Mutex::new(State::default()),
        })
    }

    fn state(&self) -> MutexGuard<'_, State> {
        self.state.lock().unwrap_or_else(|e| e.into_inner())
    }

    pub fn prefs(&self) -> Prefs {
        self.prefs.lock().unwrap_or_else(|e| e.into_inner()).clone()
    }

    fn lang(&self) -> String {
        self.prefs.lock().unwrap_or_else(|e| e.into_inner()).reply_language.clone()
    }

    /// The main window changed a setting (or sent the saved ones at start). The server hears
    /// about it now; a later reconnect sends it again in `Hello`.
    pub fn set_prefs(&self, reply: Option<String>, speech: Option<Vec<String>>, vision: Option<bool>) {
        let reply = reply.filter(|l| matches!(l.as_str(), "en" | "hi"));
        let speech: Option<Vec<String>> = speech.map(|langs| {
            langs.into_iter().filter(|l| !l.is_empty() && l.len() <= 3 && l.is_ascii()).take(3).collect()
        });
        {
            let mut p = self.prefs.lock().unwrap_or_else(|e| e.into_inner());
            if let Some(r) = &reply {
                p.reply_language = r.clone();
            }
            if let Some(s) = &speech {
                p.speech_languages = s.clone();
            }
            if let Some(v) = vision {
                p.vision = v;
                tools::allow_vision(v);
            }
        }
        if self.online.load(SeqCst) {
            self.send(ClientMsg::Prefs { reply_language: reply, speech_languages: speech, vision });
        }
    }

    fn send(&self, msg: ClientMsg) {
        let _ = self.tx.send(Out::Json(msg));
    }

    pub fn emit_status(&self, state: &str, text: Option<&str>) {
        let status = json!({ "state": state, "text": text });
        *self.status.lock().unwrap_or_else(|e| e.into_inner()) = status.clone();
        let _ = self.app.emit("kartam://status", status);
    }

    /// The overlay asks for this once its listeners are ready: events sent before that
    /// (the connection is often up before the page has loaded) would otherwise be lost.
    pub fn current_status(&self) -> serde_json::Value {
        self.status.lock().unwrap_or_else(|e| e.into_inner()).clone()
    }

    fn say(&self, text: &str, clip: Option<&str>) {
        self.state().last_said = Some(text.to_string());
        let _ = self.app.emit("kartam://say", json!({ "text": text, "clip": clip }));
    }

    /// Success is silent (the pill shows it); only a failure is spoken.
    fn finish(&self, ok: bool, text: &str) {
        if !ok {
            self.say(text, None);
        }
        self.emit_status(if ok { "done" } else { "error" }, Some(text));
    }

    // ── Events from the server connection ──────────────────────────────────────────────

    pub fn is_online(&self) -> bool {
        self.online.load(SeqCst)
    }

    pub fn set_online(&self, online: bool) {
        self.online.store(online, SeqCst);
        if !online {
            let mut st = self.state();
            st.server_busy = false;
            st.ask_kind = None;
            st.gate.closed();
        }
    }

    /// The server asked the user something.
    pub fn on_server_ask(&self, kind: &str) {
        let mut st = self.state();
        st.ask_kind = Some(kind.to_string());
        st.server_busy = true;
        if kind == "confirm" {
            st.gate.asked();
        }
    }

    /// The server sent an action to run.
    pub fn on_server_action(&self) {
        let mut st = self.state();
        st.server_busy = true;
        st.ask_kind = None;
    }

    /// The server finished, failed, or went idle: no question is open any more.
    pub fn on_server_settled(&self) {
        let mut st = self.state();
        st.server_busy = false;
        st.ask_kind = None;
        st.gate.closed();
    }

    /// Run one action after the laptop's own safety checks. Blocking.
    pub fn run_action(&self, action: &Action) -> Outcome {
        let used_yes = match self.state().gate.enforce(action) {
            Ok(used) => used,
            Err(msg) => {
                log::warn!("laptop safety refused {:?}: {msg}", action.tool);
                return Outcome::fail(msg);
            }
        };
        let out = tools::execute(action);
        // Nothing was clicked, so the user's yes was not used: it stands for the same click
        // by sight that the server tries next.
        if used_yes && !out.ok && out.error.as_deref() == Some("not_found") {
            self.state().gate.give_back();
        }
        out
    }

    /// Tell the server how one of its actions went.
    pub fn report(&self, action_id: String, out: Outcome) {
        self.send(ClientMsg::Observation {
            action_id,
            ok: out.ok,
            error: out.error,
            screen: out.screen,
            data: out.data,
        });
    }

    // ── Commands from the user ─────────────────────────────────────────────────────────

    pub fn on_user_text(self: &Arc<Self>, text: &str, source: Source) {
        tools::resume(); // a new command after the kill switch may act again
        let text = text.trim();
        if text.is_empty() {
            return;
        }
        // While the server waits for an answer, what the user says IS the answer (except
        // "stop"). Record a yes for the confirmation gate before the server acts on it.
        let m = matcher::match_command(text);
        let is_stop = m.as_ref().is_some_and(|m| m.intent == "stop");
        {
            let mut st = self.state();
            let answering = st.ask_kind.take().filter(|_| !is_stop);
            if let Some(kind) = answering {
                if kind == "confirm" {
                    st.gate.answered(text);
                } else {
                    st.gate.closed();
                }
                drop(st);
                if source == Source::Typed {
                    self.send(ClientMsg::Transcript { text: text.to_string() });
                }
                return;
            }
        }

        match m.as_ref().map(|m| m.intent.as_str()) {
            Some("stop") => return self.stop(),
            Some("repeat") => {
                let last = self.state().last_said.clone();
                if let Some(last) = last {
                    self.say(&last, None);
                }
                return;
            }
            Some("slower") => {
                let last = self.state().last_said.clone().unwrap_or_default();
                self.say(&last, Some("rate_slower"));
                return;
            }
            _ => {}
        }

        // "Read this page": the server turns the raw accessibility text into a short spoken
        // summary (Param). Offline, the laptop still reads the raw text itself.
        let wants_summary = m.as_ref().is_some_and(|m| m.intent == "read_screen");
        if wants_summary && self.online.load(SeqCst) {
            return self.to_server(text);
        }
        // Translation needs param-translate on the server: never run locally.
        if m.as_ref().is_some_and(|m| m.intent == "translate") {
            return self.to_server(text);
        }
        let plan = m.as_ref().and_then(|m| plans::build(m, &self.lang()));
        if let Some(plan) = plan {
            let verdicts: Vec<Verdict> = plan.actions.iter().map(safety::check).collect();
            if let Some(Verdict::Block(msg)) = verdicts.iter().find(|v| matches!(v, Verdict::Block(_))) {
                return self.finish(false, msg);
            }
            // Irreversible steps go to the server, which asks the user first.
            if verdicts.iter().all(|v| *v == Verdict::Allow) {
                return self.run_local(plan, m.expect("plan implies a match"));
            }
        }
        self.to_server(text);
    }

    fn to_server(&self, text: &str) {
        if !self.online.load(SeqCst) {
            return self.finish(false, &phrase("offline", &self.lang(), &[]));
        }
        self.generation.fetch_add(1, SeqCst); // a new command replaces a local one
        self.state().server_busy = true;
        self.emit_status("thinking", None);
        self.send(ClientMsg::Transcript { text: text.to_string() });
    }

    /// The kill switch (Ctrl+Shift+X or the Stop button): stop everything at once, here and on
    /// the server, including actions already on their way. Silent, apart from the overlay.
    pub fn kill(&self) {
        tools::halt();
        self.generation.fetch_add(1, SeqCst);
        self.running.store(0, SeqCst);
        if self.online.load(SeqCst) {
            self.send(ClientMsg::Cancel { quiet: true });
        }
        {
            let mut st = self.state();
            st.server_busy = false;
            st.ask_kind = None;
            st.gate.closed();
        }
        let _ = self.app.emit("kartam://killed", ());
        self.emit_status("idle", None);
        log::warn!("kill switch");
    }

    /// "Stop": ends whatever is running, here and on the server. Silently.
    pub fn stop(&self) {
        tools::halt(); // also cuts off typing or a click already under way
        self.generation.fetch_add(1, SeqCst);
        self.running.store(0, SeqCst);
        if self.online.load(SeqCst) {
            self.send(ClientMsg::Cancel { quiet: true });
        }
        self.emit_status("idle", None);
    }

    fn run_local(self: &Arc<Self>, plan: Plan, m: Match) {
        if std::mem::take(&mut self.state().server_busy) {
            self.send(ClientMsg::Cancel { quiet: false }); // the new command replaces the server's task
        }
        let gen = self.generation.fetch_add(1, SeqCst) + 1;
        self.running.store(gen, SeqCst);
        let rt = Arc::clone(self);
        std::thread::spawn(move || {
            let t0 = Instant::now();
            let result = rt.execute_plan(gen, &plan);
            log::info!(
                "local intent={} rule={} route={} ok={:?} ms={}",
                m.intent,
                m.rule,
                plan.route,
                result.as_ref().map(|r| r.0),
                t0.elapsed().as_millis()
            );
            // Report only if nothing replaced or stopped this command meanwhile.
            if rt.running.compare_exchange(gen, 0, SeqCst, SeqCst).is_ok() {
                if let Some((ok, text)) = result {
                    rt.finish(ok, &text);
                }
            }
        });
    }

    /// Runs the plan's actions in order. None if it was replaced or stopped part way.
    fn execute_plan(&self, gen: u64, plan: &Plan) -> Option<(bool, String)> {
        for action in &plan.actions {
            if self.generation.load(SeqCst) != gen {
                return None;
            }
            self.emit_status("acting", action.say.as_deref());
            let out = self.run_action(action);
            if !out.ok {
                return Some((false, spoken_error(out.error.as_deref(), &self.lang())));
            }
            if action.tool == Tool::ReadScreen {
                let text = out.data.as_ref().and_then(|d| d.get("text")).and_then(|t| t.as_str());
                if let Some(text) = text {
                    self.say(text, None);
                }
            }
        }
        let said = plan.actions.iter().rev().find_map(|a| a.say.clone());
        Some((true, said.unwrap_or_else(|| phrase("done", &self.lang(), &[]))))
    }
}

/// What to say for a failed step: the tools' codes ("not_found", "no_selection") become
/// phrases in the user's language; their other messages are already sentences.
fn spoken_error(error: Option<&str>, lang: &str) -> String {
    match error.unwrap_or_default() {
        "" => phrase("failed", lang, &[]),
        e if e.starts_with("not_found") => phrase("not_found", lang, &[]),
        "no_selection" => phrase("no_selection", lang, &[]),
        e => e.to_string(),
    }
}

#[cfg(test)]
mod spoken_tests {
    use super::spoken_error;

    #[test]
    fn codes_become_sentences() {
        assert_eq!(spoken_error(Some("not_found"), "en"), "I couldn't find that on the screen.");
        assert_eq!(spoken_error(Some("no_selection"), "hi"), "पहले टेक्स्ट चुनिए, फिर से कहिए।");
        assert_eq!(spoken_error(None, "en"), super::phrase("failed", "en", &[]));
        let sentence = "Passwords and codes are for you to type. I'll wait.";
        assert_eq!(spoken_error(Some(sentence), "hi"), sentence);
    }
}
