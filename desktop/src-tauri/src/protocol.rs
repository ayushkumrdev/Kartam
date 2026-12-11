//! Wire protocol. Mirrors `server/kartam_server/protocol.py`; keep the two in step.

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};

pub const PROTOCOL_VERSION: u32 = 1;

/// Capability: this desktop runs the matcher and saved plans itself (see `local`).
pub const LOCAL_ROUTING: &str = "local_routing";

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Tool {
    OpenApp,
    FocusApp,
    OpenUrl,
    PressKeys,
    Click,
    TypeText,
    Scroll,
    Drag,
    ReadScreen,
    WaitFor,
    /// Wait a moment, then report what is on screen (numbered), without doing anything.
    Look,
    /// Set the speaker volume to an exact level, 0-100 (Windows Core Audio).
    SetVolume,
    /// A picture of the foreground window for the vision fallback. Refused unless the user
    /// switched vision on.
    Capture,
    AskUser,
    Done,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct Target {
    pub name: Option<String>,
    pub name_contains: Option<String>,
    pub role: Option<String>,
    pub automation_id: Option<String>,
    #[serde(default)]
    pub index: usize,
    pub description: Option<String>,
    /// Number from the last "Things on screen" list (1-based): the surest way to click.
    #[serde(default)]
    pub element: Option<usize>,
    /// Where the vision model saw it: x, y on a 0-1000 scale of the last capture.
    #[serde(default)]
    pub point: Option<[i32; 2]>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Action {
    pub tool: Tool,
    #[serde(default)]
    pub args: Map<String, Value>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub say: Option<String>,
    #[serde(default)]
    pub needs_confirmation: bool,
}

impl Action {
    pub fn str_arg(&self, key: &str) -> Option<&str> {
        self.args.get(key).and_then(Value::as_str)
    }
    pub fn int_arg(&self, key: &str, default: i64) -> i64 {
        self.args.get(key).and_then(Value::as_i64).unwrap_or(default)
    }
    pub fn target_arg(&self, key: &str) -> Option<Target> {
        self.args.get(key).and_then(|v| serde_json::from_value(v.clone()).ok())
    }
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct ScreenSummary {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub app: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub title: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub url: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub text: Option<String>,
}

// ── Client → server ──────────────────────────────────────────────────────────────────────

#[derive(Debug, Serialize)]
#[serde(tag = "type", rename_all = "snake_case")]
pub enum ClientMsg {
    Hello {
        protocol: u32,
        client_version: String,
        os: String,
        reply_language: String,
        capabilities: Vec<String>,
        /// Languages the user speaks, theirs first; English is always heard too.
        speech_languages: Vec<String>,
        /// The user allows a picture of the window when the list has no match.
        vision: bool,
    },
    /// A setting changed in the main window. Only the fields given change.
    Prefs {
        #[serde(skip_serializing_if = "Option::is_none")]
        reply_language: Option<String>,
        #[serde(skip_serializing_if = "Option::is_none")]
        speech_languages: Option<Vec<String>>,
        #[serde(skip_serializing_if = "Option::is_none")]
        vision: Option<bool>,
    },
    AudioStart { codec: String, sample_rate: u32 },
    AudioEnd,
    Transcript { text: String },
    Observation {
        action_id: String,
        ok: bool,
        #[serde(skip_serializing_if = "Option::is_none")]
        error: Option<String>,
        #[serde(skip_serializing_if = "Option::is_none")]
        screen: Option<ScreenSummary>,
        #[serde(skip_serializing_if = "Option::is_none")]
        data: Option<Value>,
    },
    Cancel {
        /// The kill switch: stop without saying anything.
        #[serde(default)]
        quiet: bool,
    },
}

// ── Server → client ──────────────────────────────────────────────────────────────────────

#[derive(Debug, Deserialize)]
#[serde(tag = "type", rename_all = "snake_case")]
pub enum ServerMsg {
    Status { state: String, text: Option<String> },
    Heard { text: String, #[serde(rename = "final")] is_final: bool },
    Action { action_id: String, action: Action },
    Say { text: String, clip: Option<String> },
    Done {
        ok: bool,
        text: String,
        route: String,
        /// A conversational answer: listen again once it has been spoken.
        #[serde(default)]
        follow_up: bool,
    },
}

/// What a tool returns to the server.
#[derive(Debug, Default)]
pub struct Outcome {
    pub ok: bool,
    pub error: Option<String>,
    pub screen: Option<ScreenSummary>,
    pub data: Option<Value>,
}

impl Outcome {
    pub fn ok() -> Self {
        Self { ok: true, ..Default::default() }
    }
    pub fn fail(msg: impl Into<String>) -> Self {
        Self { ok: false, error: Some(msg.into()), ..Default::default() }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_server_action() {
        let raw = r#"{"type":"action","action_id":"a1","action":{"tool":"press_keys",
            "args":{"keys":["ctrl","t"],"repeat":1},"needs_confirmation":false}}"#;
        match serde_json::from_str::<ServerMsg>(raw).unwrap() {
            ServerMsg::Action { action, .. } => assert_eq!(action.tool, Tool::PressKeys),
            _ => panic!("wrong variant"),
        }
    }

    #[test]
    fn hello_announces_local_routing() {
        let m = ClientMsg::Hello {
            protocol: PROTOCOL_VERSION,
            client_version: "0.1.0".into(),
            os: "windows".into(),
            reply_language: "hi".into(),
            capabilities: vec![LOCAL_ROUTING.into()],
            speech_languages: vec!["hi".into()],
            vision: false,
        };
        let v = serde_json::to_value(&m).unwrap();
        assert_eq!(v["type"], "hello");
        assert_eq!(v["capabilities"][0], "local_routing");
    }

    #[test]
    fn serialises_observation() {
        let m = ClientMsg::Observation {
            action_id: "a1".into(), ok: true, error: None, screen: None, data: None,
        };
        assert_eq!(serde_json::to_string(&m).unwrap(),
                   r#"{"type":"observation","action_id":"a1","ok":true}"#);
    }
}
