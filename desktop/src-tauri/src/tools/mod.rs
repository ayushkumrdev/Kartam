//! The action layer: the only things Kartam ever does on the desktop.
//!
//! Every tool is blocking and short; the client runs them on a blocking thread and reports
//! an `Outcome` (plus a summary of the foreground window) back to the server.

use std::sync::atomic::{AtomicBool, Ordering::SeqCst};

use crate::protocol::{Action, Outcome, Tool};

/// The kill switch. While set, no action runs and typing stops mid-text. Cleared when the
/// user gives a new command.
static HALTED: AtomicBool = AtomicBool::new(false);

/// Stop every action now, and let go of anything Kartam is holding down.
pub fn halt() {
    HALTED.store(true, SeqCst);
    #[cfg(windows)]
    keys::release_all();
}

/// A new command from the user: actions may run again.
pub fn resume() {
    HALTED.store(false, SeqCst);
}

pub fn halted() -> bool {
    HALTED.load(SeqCst)
}

/// One thing on screen the user (or the planner) can click or type into.
#[derive(Debug, Clone, PartialEq)]
pub struct Element {
    pub name: String,
    pub role: String,
    /// Screen rectangle in physical pixels: left, top, right, bottom.
    pub rect: (i32, i32, i32, i32),
}

/// The numbered list the planner last saw. `[3]` in that list is `elements()[2]`.
static ELEMENTS: std::sync::Mutex<Vec<Element>> = std::sync::Mutex::new(Vec::new());

pub fn remember_elements(list: Vec<Element>) {
    *ELEMENTS.lock().unwrap_or_else(|e| e.into_inner()) = list;
}

/// Element number `n` (1-based) from the last list.
pub fn element(n: usize) -> Option<Element> {
    let list = ELEMENTS.lock().unwrap_or_else(|e| e.into_inner());
    n.checked_sub(1).and_then(|i| list.get(i).cloned())
}

/// "role name" of element `n`, for the safety checks ("button Send" needs a yes).
pub fn element_label(n: usize) -> Option<String> {
    element(n).map(|e| format!("{} {}", e.role, e.name))
}

/// The list as the planner reads it: `[1] button "Pay now"`.
pub fn describe(list: &[Element]) -> String {
    let mut out = String::from("Things on screen (click by number):\n");
    for (i, e) in list.iter().enumerate() {
        if e.name.is_empty() {
            out.push_str(&format!("[{}] {}\n", i + 1, e.role));
        } else {
            out.push_str(&format!("[{}] {} \"{}\"\n", i + 1, e.role, e.name));
        }
    }
    out
}

/// How long the UI usually needs to settle after an action before it is worth looking.
fn settle_ms(tool: Tool) -> u64 {
    match tool {
        Tool::Look => 700,
        Tool::OpenApp | Tool::OpenUrl | Tool::FocusApp => 900,
        Tool::Click | Tool::PressKeys => 350,
        _ => 120,
    }
}

#[cfg(windows)]
mod keys;
#[cfg(windows)]
mod uia;
#[cfg(windows)]
mod win;

/// Enough for a page or dialog; more would slow the planner down.
#[cfg(windows)]
const MAX_ELEMENTS: usize = 80;

pub fn execute(action: &Action) -> Outcome {
    if halted() {
        return Outcome::fail("stopped");
    }
    #[cfg(windows)]
    {
        let mut out = match action.tool {
            Tool::OpenApp => win::open_app(action.str_arg("name").unwrap_or_default()),
            Tool::FocusApp => win::focus_app(action.str_arg("name").unwrap_or_default()),
            Tool::OpenUrl => win::open_url(action.str_arg("url").unwrap_or_default()),
            Tool::PressKeys => keys::press(action),
            Tool::TypeText if uia::focused_is_secret() => {
                Outcome::fail("Passwords and codes are for you to type. I'll wait.")
            }
            Tool::TypeText => keys::type_text(action.str_arg("text").unwrap_or_default()),
            Tool::Scroll => win::scroll(
                action.str_arg("direction").unwrap_or("down"),
                action.int_arg("amount", 5),
            ),
            Tool::Click => match action.target_arg("target") {
                Some(t) => uia::click(&t),
                None => Outcome::fail("click needs a target"),
            },
            Tool::WaitFor => match action.target_arg("target") {
                Some(t) => uia::wait_for(&t, action.int_arg("timeout_ms", 5000) as u64),
                None => Outcome::fail("wait_for needs a target"),
            },
            Tool::ReadScreen => uia::read_screen(),
            Tool::Look => Outcome::ok(),
            Tool::Drag => Outcome::fail("drag is not supported yet"),
            // Handled by the overlay / server, never executed here.
            Tool::AskUser | Tool::Done => Outcome::ok(),
        };
        if out.screen.is_none() {
            // After every action: what is on screen now, numbered, so the next step can click
            // anything by number, the way a sighted person would point at it.
            std::thread::sleep(std::time::Duration::from_millis(settle_ms(action.tool)));
            let mut screen = win::screen_summary();
            let list = uia::list_elements(MAX_ELEMENTS);
            if !list.is_empty() {
                screen.text = Some(describe(&list));
            }
            remember_elements(list);
            out.screen = Some(screen);
        }
        out
    }
    #[cfg(not(windows))]
    {
        let _ = (action, Tool::Done);
        Outcome::fail("Kartam's desktop actions run on Windows only")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn elements_are_numbered_from_one() {
        remember_elements(vec![
            Element { name: "Ayush".into(), role: "button".into(), rect: (0, 0, 10, 10) },
            Element { name: String::new(), role: "edit".into(), rect: (0, 20, 10, 30) },
        ]);
        assert_eq!(element(1).unwrap().name, "Ayush");
        assert!(element(0).is_none() && element(3).is_none());
        assert_eq!(element_label(1).as_deref(), Some("button Ayush"));
        let text = describe(&[element(1).unwrap(), element(2).unwrap()]);
        assert!(text.contains("[1] button \"Ayush\"") && text.contains("[2] edit"));
    }
}
