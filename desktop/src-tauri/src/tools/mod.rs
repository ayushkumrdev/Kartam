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

/// The user's vision switch. Off: no picture of the screen is ever taken, whatever the server
/// asks for (the device's own lock, like the safety checks).
static VISION: AtomicBool = AtomicBool::new(false);

pub fn allow_vision(on: bool) {
    VISION.store(on, SeqCst);
}

pub fn vision_allowed() -> bool {
    VISION.load(SeqCst)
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

/// Text lines read by OCR, added to the list as `text` elements where nothing listed already
/// covers them. A big control around a line (a document, a text area) doesn't count: only one
/// about the line's own size, like a button with that label.
pub fn merge_text_lines(list: &mut Vec<Element>, lines: Vec<(String, (i32, i32, i32, i32))>, max: usize) {
    for (text, rect) in lines {
        if list.len() >= max {
            break;
        }
        let (cx, cy) = ((rect.0 + rect.2) / 2, (rect.1 + rect.3) / 2);
        let line_h = (rect.3 - rect.1).max(1);
        let covered = list.iter().any(|e| {
            let (l, t, r, b) = e.rect;
            l <= cx && cx <= r && t <= cy && cy <= b && b - t <= 3 * line_h
        });
        let name: String = text.split_whitespace().collect::<Vec<_>>().join(" ").chars().take(80).collect();
        if covered || name.is_empty() {
            continue;
        }
        list.push(Element { name, role: "text".into(), rect });
    }
}

/// The last picture sent to the vision model: which window, where it was, and when. A point
/// the model gives is only good on that window, where it was then, once, and for a short while.
static LAST_SHOT: std::sync::Mutex<Option<Shot>> = std::sync::Mutex::new(None);

#[derive(Clone, Copy)]
struct Shot {
    window: isize,
    rect: (i32, i32, i32, i32),
    at: std::time::Instant,
}

/// A point the vision model gives is for the click the server makes right after it.
const POINT_VALID_FOR: std::time::Duration = std::time::Duration::from_secs(20);

fn remember_shot(window: isize, rect: (i32, i32, i32, i32)) {
    let shot = Shot { window, rect, at: std::time::Instant::now() };
    *LAST_SHOT.lock().unwrap_or_else(|e| e.into_inner()) = Some(shot);
}

/// The last picture, if still fresh. `take`: use it up (the click itself).
fn last_shot(take: bool) -> Option<Shot> {
    let mut slot = LAST_SHOT.lock().unwrap_or_else(|e| e.into_inner());
    let shot = if take { slot.take() } else { *slot };
    shot.filter(|s| s.at.elapsed() <= POINT_VALID_FOR)
}

/// "role name" of what is under a vision point, for the safety checks: a point that lands on
/// "Send" needs a yes, whatever the description said.
pub fn point_label(point: [i32; 2]) -> Option<String> {
    let shot = last_shot(false)?;
    #[cfg(windows)]
    {
        let (x, y) = image::to_screen(shot.rect, point);
        uia::label_at(x, y)
    }
    #[cfg(not(windows))]
    {
        let _ = (shot, point);
        None
    }
}

/// Big enough for icons to be seen, small enough to send in a moment.
#[cfg(windows)]
const VISION_MAX_SIDE: u32 = 1600;

/// Fewer clickable things than this and the tree is thin: read the window's text with OCR too.
#[cfg(windows)]
const THIN_LIST: usize = 8;

/// A picture of the window in front for the vision model. Only called with the switch on.
#[cfg(windows)]
fn capture_for_vision() -> Outcome {
    let Some(shot) = capture::foreground() else {
        return Outcome::fail("couldn't see the window");
    };
    match image::encode_png(&shot, VISION_MAX_SIDE) {
        Ok((png, w, h)) => {
            remember_shot(shot.window, shot.rect);
            Outcome {
                ok: true,
                data: Some(serde_json::json!({"image": png, "width": w, "height": h})),
                // The list stays as it was: nothing on screen changed.
                screen: Some(win::screen_summary()),
                ..Default::default()
            }
        }
        Err(e) => Outcome::fail(format!("couldn't encode the picture: {e}")),
    }
}

/// Click where the vision model pointed, if the window is still the one in the picture.
#[cfg(windows)]
fn click_point(point: [i32; 2]) -> Outcome {
    let Some(shot) = last_shot(true) else {
        return Outcome::fail("no fresh picture of the screen for that point");
    };
    if !capture::still_in_front(shot.window) {
        return Outcome::fail("the window changed; look again");
    }
    let (x, y) = image::to_screen(shot.rect, point);
    if win::click_at(x, y) {
        Outcome::ok()
    } else {
        Outcome::fail("couldn't click there")
    }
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
mod capture;
#[cfg_attr(not(windows), allow(dead_code))]
mod image;
#[cfg(windows)]
mod keys;
#[cfg(windows)]
mod ocr;
#[cfg(windows)]
mod sound;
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
                Some(t) => match t.point {
                    Some(p) if vision_allowed() => click_point(p),
                    Some(_) => Outcome::fail("vision is off"),
                    None => uia::click(&t),
                },
                None => Outcome::fail("click needs a target"),
            },
            Tool::WaitFor => match action.target_arg("target") {
                Some(t) => uia::wait_for(&t, action.int_arg("timeout_ms", 5000) as u64),
                None => Outcome::fail("wait_for needs a target"),
            },
            Tool::ReadScreen => uia::read_screen(action.str_arg("scope").unwrap_or("window")),
            Tool::Look => Outcome::ok(),
            Tool::SetVolume => match action.args.get("level").and_then(|v| v.as_i64()) {
                Some(level) => sound::set_volume(level),
                None => Outcome::fail("set_volume needs a level"),
            },
            Tool::Capture if !vision_allowed() => Outcome::fail("vision is off"),
            Tool::Capture => capture_for_vision(),
            Tool::Drag => Outcome::fail("drag is not supported yet"),
            // Handled by the overlay / server, never executed here.
            Tool::AskUser | Tool::Done => Outcome::ok(),
        };
        if out.screen.is_none() {
            // After every action: what is on screen now, numbered, so the next step can click
            // anything by number, the way a sighted person would point at it.
            std::thread::sleep(std::time::Duration::from_millis(settle_ms(action.tool)));
            let mut screen = win::screen_summary();
            let mut list = uia::list_elements(MAX_ELEMENTS);
            // Plain text and custom-drawn apps are invisible to UI Automation: read them with
            // Windows' own OCR. On the device; only the text joins the list, no picture leaves.
            if action.tool == Tool::Look || list.len() < THIN_LIST {
                if let Some(shot) = capture::foreground() {
                    let lines = ocr::lines(&shot).into_iter().map(|l| (l.text, l.rect)).collect();
                    merge_text_lines(&mut list, lines, MAX_ELEMENTS);
                }
            }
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
    fn a_vision_point_is_used_once() {
        remember_shot(7, (0, 0, 100, 100));
        assert!(last_shot(false).is_some(), "the safety check looks without using it up");
        assert_eq!(last_shot(true).map(|s| s.window), Some(7));
        assert!(last_shot(true).is_none(), "a second click needs a new picture");
    }

    #[test]
    fn ocr_lines_join_the_list_where_nothing_covers_them() {
        let mut list = vec![
            Element { name: "Save".into(), role: "button".into(), rect: (0, 0, 60, 24) },
            Element { name: String::new(), role: "edit".into(), rect: (0, 40, 800, 600) },
        ];
        let lines = vec![
            ("Save".to_string(), (5, 4, 40, 20)),             // the button's own label: skipped
            ("Total  due: 450".to_string(), (10, 60, 200, 80)), // inside the big text area: kept
            ("   ".to_string(), (300, 300, 310, 310)),         // nothing readable: skipped
            ("Settings".to_string(), (700, 0, 780, 20)),
        ];
        merge_text_lines(&mut list, lines, 80);
        let names: Vec<_> = list.iter().map(|e| (e.role.as_str(), e.name.as_str())).collect();
        assert_eq!(names[2..], [("text", "Total due: 450"), ("text", "Settings")]);
        let mut full = list.clone();
        merge_text_lines(&mut full, vec![("More".into(), (0, 700, 50, 720))], 4);
        assert_eq!(full.len(), 4, "never past the cap");
    }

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

/// On a real desktop: `cargo test -- --ignored --nocapture`. Prints sizes and timings only,
/// never what is on screen.
#[cfg(all(test, windows))]
mod live {
    use super::*;

    #[test]
    #[ignore]
    fn capture_and_ocr_the_window_in_front() {
        let t = std::time::Instant::now();
        let shot = capture::foreground().expect("a window in front");
        let grab = t.elapsed();
        let t = std::time::Instant::now();
        let lines = ocr::lines(&shot);
        let read = t.elapsed();
        let t = std::time::Instant::now();
        let (png, w, h) = image::encode_png(&shot, VISION_MAX_SIDE).unwrap();
        let enc = t.elapsed();
        println!(
            "window {}x{}: capture {grab:?}, OCR {} lines in {read:?}, PNG {w}x{h} {} KB in {enc:?}",
            shot.width,
            shot.height,
            lines.len(),
            png.len() * 3 / 4 / 1024
        );
        assert!(!lines.is_empty(), "OCR read nothing");
        let elements = uia::list_elements(MAX_ELEMENTS);
        println!("UIA elements: {}", elements.len());
    }
}
