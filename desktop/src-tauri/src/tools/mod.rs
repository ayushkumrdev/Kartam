//! The action layer: the only things Kartam ever does on the desktop.
//!
//! Every tool is blocking and short; the client runs them on a blocking thread and reports
//! an `Outcome` (plus a summary of the foreground window) back to the server.

use crate::protocol::{Action, Outcome, Tool};

#[cfg(windows)]
mod keys;
#[cfg(windows)]
mod uia;
#[cfg(windows)]
mod win;

pub fn execute(action: &Action) -> Outcome {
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
            Tool::Drag => Outcome::fail("drag is not supported yet"),
            // Handled by the overlay / server, never executed here.
            Tool::AskUser | Tool::Done => Outcome::ok(),
        };
        if out.screen.is_none() {
            out.screen = Some(win::screen_summary());
        }
        out
    }
    #[cfg(not(windows))]
    {
        let _ = (action, Tool::Done);
        Outcome::fail("Kartam's desktop actions run on Windows only")
    }
}
