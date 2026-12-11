//! Safety rules the laptop enforces itself: the second lock.
//!
//! The server marks risky actions and asks the user first. The laptop checks every action
//! again before running it, so a compromised or confused server cannot send, delete, pay,
//! type into a password field or start a shell on its own.

use std::{
    sync::OnceLock,
    time::{Duration, Instant},
};

use regex::Regex;

use crate::local::matcher::normalize;
use crate::protocol::{Action, Tool};

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Verdict {
    Allow,
    /// Irreversible: runs only after the user said yes to a confirmation question.
    Confirm,
    /// Never runs. The message is spoken to the user.
    Block(String),
}

fn rx(cell: &'static OnceLock<Regex>, pattern: &str) -> &'static Regex {
    cell.get_or_init(|| Regex::new(pattern).expect("valid safety pattern"))
}

fn irreversible() -> &'static Regex {
    static RX: OnceLock<Regex> = OnceLock::new();
    // Keep in step with server/kartam_server/safety.py. Rust's \b treats Devanagari vowel
    // signs as word characters, so "भेजो" matches here as a whole word.
    rx(&RX, r"(?i)\b(send|delete|submit|pay|buy|purchase|remove|post|भेजो|भेजें|send karo|delete karo|हटाओ|डिलीट|pay now|place order|confirm order|checkout|transfer|भुगतान)\b")
}

fn secret_field() -> &'static Regex {
    static RX: OnceLock<Regex> = OnceLock::new();
    rx(&RX, r"(?i)pass(word|code)?|otp|one.?time|cvv|pin\b|card number|captcha")
}

fn yes() -> &'static Regex {
    static RX: OnceLock<Regex> = OnceLock::new();
    rx(&RX, r"^(yes|yeah|yep|ok|okay|sure|do it|go ahead|haan|haa|ha|ji|haan ji|kar do|theek hai|thik hai|हाँ|हां|जी|हाँ जी|कर दो|ठीक है)$")
}

/// A field or control name that asks for a password, code or card detail.
pub fn looks_secret(name: &str) -> bool {
    secret_field().is_match(name)
}

pub fn is_yes(text: &str) -> bool {
    yes().is_match(&normalize(text))
}

/// Names only: no paths, no scripts, no shells. A web page can never talk Kartam into
/// running a file it downloaded.
pub fn safe_launch_name(name: &str) -> bool {
    const BLOCKED: &[&str] = &[
        "cmd", "powershell", "pwsh", "wscript", "cscript", "mshta", "rundll32", "regsvr32",
        "regedit", "reg", "certutil", "bitsadmin", "msiexec", "schtasks", "wmic", "bash", "wsl",
        "conhost", "wt", "python", "pythonw", "node", "forfiles", "installutil", "msbuild",
    ];
    const BLOCKED_EXT: &[&str] =
        &[".bat", ".cmd", ".ps1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".hta", ".scr", ".msi", ".lnk", ".com", ".pif"];
    const BLOCKED_SCHEMES: &[&str] = &["file:", "ms-msdt:", "search-ms:", "ms-officecmd:", "javascript:", "vbscript:"];
    let n = name.trim().to_lowercase();
    let stem = n.trim_end_matches(".exe");
    !(n.contains('\\')
        || n.contains('/')
        || n.contains("..")
        || n.contains('%')
        || BLOCKED.contains(&stem)
        || BLOCKED_EXT.iter().any(|e| n.ends_with(e))
        || BLOCKED_SCHEMES.iter().any(|s| n.starts_with(s)))
}

fn target_text(action: &Action) -> String {
    let Some(t) = action.args.get("target").and_then(|v| v.as_object()) else {
        return String::new();
    };
    let mut parts: Vec<String> = ["name", "name_contains", "description"]
        .iter()
        .filter_map(|k| t.get(*k).and_then(|v| v.as_str()).map(String::from))
        .collect();
    // A click by number is judged by what that number is: "[4] button Pay now" needs a yes.
    if let Some(n) = t.get("element").and_then(|v| v.as_u64()) {
        parts.extend(crate::tools::element_label(n as usize));
    }
    // A click by sight is judged by what is really under the point, too.
    if let Some(p) = t.get("point").and_then(|v| v.as_array()) {
        if let [Some(x), Some(y)] = [p.first().and_then(|v| v.as_i64()), p.get(1).and_then(|v| v.as_i64())] {
            parts.extend(crate::tools::point_label([x as i32, y as i32]));
        }
    }
    parts.join(" ")
}

/// What the laptop thinks of an action, whoever sent it.
/// Ctrl+Alt+Del, Win+L, Win+X, Win+R, Ctrl+Shift+Esc: never by voice. Same rule as `safety.py`.
fn system_combo(keys: &[&str]) -> bool {
    let has = |k: &str| keys.contains(&k);
    (has("ctrl") && has("alt") && (has("del") || has("delete") || has("end")))
        || (has("win") && (has("l") || has("x") || has("r")))
        || (has("ctrl") && has("shift") && has("esc"))
}

pub fn check(action: &Action) -> Verdict {
    match action.tool {
        Tool::TypeText => {
            let field = action.str_arg("field").unwrap_or_default();
            if secret_field().is_match(field) {
                return Verdict::Block("Passwords and codes are for you to type. I'll wait.".into());
            }
        }
        Tool::Click => {
            let text = target_text(action);
            if text.to_lowercase().contains("captcha") {
                return Verdict::Block("Please solve this check yourself. I'll wait.".into());
            }
            if irreversible().is_match(&text) {
                return Verdict::Confirm;
            }
        }
        Tool::PressKeys => {
            let combo: Vec<String> = action
                .args
                .get("keys")
                .and_then(|v| v.as_array())
                .map(|a| a.iter().filter_map(|k| k.as_str()).map(str::to_lowercase).collect())
                .unwrap_or_default();
            let combo: Vec<&str> = combo.iter().map(String::as_str).collect();
            if system_combo(&combo) {
                return Verdict::Block("I don't press system keys like that.".into());
            }
            if matches!(combo.as_slice(), ["ctrl", "shift", "delete"] | ["shift", "delete"]) {
                return Verdict::Confirm;
            }
            let sends = action.args.get("sends").and_then(|v| v.as_bool()).unwrap_or(false);
            if sends && matches!(combo.as_slice(), ["enter"] | ["ctrl", "enter"]) {
                return Verdict::Confirm;
            }
        }
        Tool::OpenApp | Tool::FocusApp => {
            if !safe_launch_name(action.str_arg("name").unwrap_or_default()) {
                return Verdict::Block("I don't open that kind of program by voice.".into());
            }
        }
        Tool::OpenUrl => {
            let url = action.str_arg("url").unwrap_or_default().trim().to_lowercase();
            if !(url.starts_with("https://") || url.starts_with("http://")) {
                return Verdict::Block("I only open web links.".into());
            }
        }
        _ => {}
    }
    Verdict::Allow
}

/// How long a spoken or clicked "yes" stays valid for the action it confirmed.
const YES_VALID_FOR: Duration = Duration::from_secs(60);

/// Tracks the user's own answers to confirmation questions. One "yes" lets exactly one
/// irreversible action through; the server's `needs_confirmation` flag alone is not enough.
#[derive(Debug, Default)]
pub struct ConfirmGate {
    asking: bool,
    yes_at: Option<Instant>,
    /// The yes the last confirmed action used, in case that action did nothing.
    used: Option<Instant>,
}

impl ConfirmGate {
    /// A confirmation question is on screen.
    pub fn asked(&mut self) {
        self.asking = true;
        self.yes_at = None;
    }

    /// The question went away without an answer (task done, cancelled, failed).
    pub fn closed(&mut self) {
        self.asking = false;
    }

    /// The user answered (typed, clicked Yes/No, or spoke). Returns true if it was a yes.
    pub fn answered(&mut self, text: &str) -> bool {
        if !self.asking {
            return false;
        }
        self.asking = false;
        let ok = is_yes(text);
        if ok {
            self.yes_at = Some(Instant::now());
        }
        ok
    }

    /// Use up the last yes, if it is recent enough.
    pub fn take_yes(&mut self) -> bool {
        match self.yes_at.take() {
            Some(t) => {
                self.used = Some(t);
                t.elapsed() <= YES_VALID_FOR
            }
            None => false,
        }
    }

    /// The confirmed action found nothing to act on ("not_found"): the yes still stands for
    /// the same click made by sight, within the same time limit.
    pub fn give_back(&mut self) {
        if let Some(t) = self.used.take() {
            self.yes_at = Some(t);
        }
    }

    /// Run the laptop's checks. Ok(true) when the action used up the user's yes; Err carries
    /// the reason to speak and report to the server.
    pub fn enforce(&mut self, action: &Action) -> Result<bool, String> {
        match check(action) {
            Verdict::Allow => Ok(false),
            Verdict::Block(msg) => Err(msg),
            Verdict::Confirm if self.take_yes() => Ok(true),
            Verdict::Confirm => Err("This needs your yes first, and I didn't hear one.".into()),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::{json, Map, Value};

    fn act(tool: Tool, args: Value) -> Action {
        let args: Map<String, Value> = serde_json::from_value(args).unwrap();
        Action { tool, args, say: None, needs_confirmation: false }
    }

    #[test]
    fn system_keys_are_blocked_but_close_window_is_not() {
        let k = |keys: Value| act(Tool::PressKeys, json!({ "keys": keys }));
        assert!(matches!(check(&k(json!(["ctrl", "alt", "del"]))), Verdict::Block(_)));
        assert!(matches!(check(&k(json!(["win", "l"]))), Verdict::Block(_)));
        assert!(matches!(check(&k(json!(["alt", "f4"]))), Verdict::Allow));
        assert!(matches!(check(&k(json!(["win", "d"]))), Verdict::Allow));
    }

    fn click(name: &str) -> Action {
        act(Tool::Click, json!({ "target": { "name_contains": name } }))
    }

    #[test]
    fn irreversible_clicks_need_confirmation() {
        for name in ["Send", "send karo", "भेजो", "Delete file", "Pay now", "Place order"] {
            assert_eq!(check(&click(name)), Verdict::Confirm, "{name}");
        }
        for name in ["Sender name", "Settings", "Inbox", "Pause"] {
            assert_eq!(check(&click(name)), Verdict::Allow, "{name}");
        }
    }

    #[test]
    fn secrets_and_captchas_are_blocked() {
        let typing = act(Tool::TypeText, json!({ "text": "1234", "field": "One-time password" }));
        assert!(matches!(check(&typing), Verdict::Block(_)));
        assert!(matches!(check(&click("I'm not a robot captcha")), Verdict::Block(_)));
    }

    #[test]
    fn shells_scripts_and_paths_are_blocked() {
        for name in ["cmd", "PowerShell.exe", "C:\\x\\run.exe", "evil.bat", "..\\a", "file:///c:/x",
                     "%COMSPEC%", "search-ms:query", "wt"] {
            let a = act(Tool::OpenApp, json!({ "name": name }));
            assert!(matches!(check(&a), Verdict::Block(_)), "{name}");
        }
        for name in ["notepad", "whatsapp:", "ms-settings:", "chrome", "some unknown app"] {
            assert_eq!(check(&act(Tool::OpenApp, json!({ "name": name }))), Verdict::Allow, "{name}");
        }
        let bad_url = act(Tool::OpenUrl, json!({ "url": "file:///C:/Windows/System32/cmd.exe" }));
        assert!(matches!(check(&bad_url), Verdict::Block(_)));
    }

    #[test]
    fn one_yes_confirms_one_action() {
        let mut gate = ConfirmGate::default();
        let send = click("Send");
        // The server says it confirmed, but the user never answered: refused.
        let mut flagged = send.clone();
        flagged.needs_confirmation = true;
        assert!(gate.enforce(&flagged).is_err());

        gate.asked();
        assert!(gate.answered("हाँ"));
        assert!(gate.enforce(&send).is_ok());
        assert!(gate.enforce(&send).is_err(), "a yes is used up by one action");

        gate.asked();
        assert!(!gate.answered("nahi"));
        assert!(gate.enforce(&send).is_err());

        // An answer with no question open counts for nothing.
        assert!(!gate.answered("yes"));
        assert!(gate.enforce(&send).is_err());
    }

    #[test]
    fn a_yes_comes_back_when_the_action_found_nothing() {
        let mut gate = ConfirmGate::default();
        let send = click("Send");
        gate.give_back();
        assert!(gate.enforce(&send).is_err(), "nothing to give back before any yes");
        gate.asked();
        assert!(gate.answered("haan"));
        assert!(gate.enforce(&send).is_ok());
        gate.give_back(); // the click by name found nothing
        assert!(gate.enforce(&send).is_ok(), "the same yes, for the click by sight");
        gate.give_back();
        gate.give_back();
        assert!(gate.enforce(&send).is_ok());
        assert!(gate.enforce(&send).is_err(), "given back once, used once");
    }

    #[test]
    fn yes_words() {
        for t in ["yes", "Haan ji", "हाँ", "ठीक है", "OK."] {
            assert!(is_yes(t), "{t}");
        }
        for t in ["no", "nahi", "नहीं", "yes send it to everyone"] {
            assert!(!is_yes(t), "{t}");
        }
    }
}
