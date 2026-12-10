//! Windows shell actions: launching, switching, scrolling, and describing the foreground window.

use std::{mem::size_of, thread::sleep, time::Duration};

use windows::{
    core::{w, BOOL, HSTRING, PCWSTR, PWSTR},
    Win32::{
        Foundation::{CloseHandle, HWND, LPARAM, RECT},
        System::Threading::{
            OpenProcess, QueryFullProcessImageNameW, PROCESS_NAME_WIN32,
            PROCESS_QUERY_LIMITED_INFORMATION,
        },
        UI::{
            Input::KeyboardAndMouse::*,
            Shell::ShellExecuteW,
            WindowsAndMessaging::*,
        },
    },
};

use super::keys;
use crate::protocol::{Action, Outcome, ScreenSummary, Tool};

fn shell_open(target: &str) -> bool {
    let r = unsafe {
        ShellExecuteW(
            None,
            w!("open"),
            &HSTRING::from(target),
            PCWSTR::null(),
            PCWSTR::null(),
            SW_SHOWNORMAL,
        )
    };
    r.0 as isize > 32
}

pub fn open_url(url: &str) -> Outcome {
    if !(url.starts_with("https://") || url.starts_with("http://")) {
        return Outcome::fail("only web links can be opened");
    }
    if shell_open(url) {
        Outcome::ok()
    } else {
        Outcome::fail("couldn't open the link")
    }
}

/// Start an app by exe, URI or shell name; if Windows doesn't know it, search the Start menu.
pub fn open_app(name: &str) -> Outcome {
    if name.is_empty() {
        return Outcome::fail("no app name");
    }
    if !safe_launch_name(name) {
        return Outcome::fail("I don't open that kind of program by voice");
    }
    if shell_open(name) {
        return Outcome::ok();
    }
    // Fallback: Start menu search, the way a person would do it.
    let win = |k: &[&str]| keys::press(&chord(k));
    win(&["win"]);
    sleep(Duration::from_millis(450));
    keys::type_text(name);
    sleep(Duration::from_millis(700));
    win(&["enter"]);
    Outcome::ok()
}

/// Names only: no paths, no scripts, no shells. A web page can never talk Sangam into
/// running a file it downloaded.
fn safe_launch_name(name: &str) -> bool {
    const BLOCKED: &[&str] = &[
        "cmd", "powershell", "pwsh", "wscript", "cscript", "mshta", "rundll32", "regsvr32",
        "regedit", "reg", "certutil", "bitsadmin", "msiexec", "schtasks", "wmic",
    ];
    const BLOCKED_EXT: &[&str] = &[".bat", ".cmd", ".ps1", ".vbs", ".js", ".hta", ".scr", ".msi"];
    let n = name.trim().to_lowercase();
    let stem = n.trim_end_matches(".exe");
    !(n.contains('\\') || n.contains('/') || n.contains("..")
        || BLOCKED.contains(&stem)
        || BLOCKED_EXT.iter().any(|e| n.ends_with(e))
        || n.starts_with("file:"))
}

fn chord(k: &[&str]) -> Action {
    let mut args = serde_json::Map::new();
    args.insert("keys".into(), serde_json::json!(k));
    Action { tool: Tool::PressKeys, args, say: None, needs_confirmation: false }
}

struct Found {
    query: String,
    hwnd: Option<HWND>,
}

unsafe extern "system" fn enum_cb(hwnd: HWND, lp: LPARAM) -> BOOL {
    let found = &mut *(lp.0 as *mut Found);
    if !IsWindowVisible(hwnd).as_bool() || GetWindowTextLengthW(hwnd) == 0 {
        return true.into();
    }
    let title = window_title(hwnd).to_lowercase();
    let exe = process_name(hwnd).unwrap_or_default().to_lowercase();
    if title.contains(&found.query) || exe.trim_end_matches(".exe").contains(&found.query) {
        found.hwnd = Some(hwnd);
        return false.into(); // stop: windows are enumerated top-most first
    }
    true.into()
}

pub fn focus_app(name: &str) -> Outcome {
    let mut found = Found { query: name.to_lowercase(), hwnd: None };
    unsafe {
        let _ = EnumWindows(Some(enum_cb), LPARAM(&mut found as *mut _ as isize));
    }
    let Some(hwnd) = found.hwnd else {
        // Not running: open it instead.
        return open_app(name);
    };
    unsafe {
        if IsIconic(hwnd).as_bool() {
            let _ = ShowWindow(hwnd, SW_RESTORE);
        }
        // Windows only lets the foreground app hand over focus; a lone Alt tap unlocks it.
        keys::press(&chord(&["alt"]));
        if !SetForegroundWindow(hwnd).as_bool() {
            return Outcome::fail("Windows didn't let me switch to that window");
        }
    }
    Outcome::ok()
}

pub fn scroll(direction: &str, amount: i64) -> Outcome {
    let notches = amount.clamp(1, 30) as i32;
    let (flags, delta) = match direction {
        "up" => (MOUSEEVENTF_WHEEL, WHEEL_DELTA as i32 * notches),
        "down" => (MOUSEEVENTF_WHEEL, -(WHEEL_DELTA as i32) * notches),
        "left" => (MOUSEEVENTF_HWHEEL, -(WHEEL_DELTA as i32) * notches),
        "right" => (MOUSEEVENTF_HWHEEL, WHEEL_DELTA as i32 * notches),
        _ => return Outcome::fail("scroll direction must be up, down, left or right"),
    };
    // The wheel scrolls the window under the pointer, so put it over the foreground window.
    unsafe {
        let hwnd = GetForegroundWindow();
        let mut r = RECT::default();
        if GetWindowRect(hwnd, &mut r).is_ok() {
            let _ = SetCursorPos((r.left + r.right) / 2, (r.top + r.bottom) / 2);
        }
        let input = INPUT {
            r#type: INPUT_MOUSE,
            Anonymous: INPUT_0 {
                mi: MOUSEINPUT {
                    dx: 0,
                    dy: 0,
                    mouseData: delta as _,
                    dwFlags: flags,
                    time: 0,
                    dwExtraInfo: 0,
                },
            },
        };
        SendInput(&[input], size_of::<INPUT>() as i32);
    }
    Outcome::ok()
}

pub fn click_at(x: i32, y: i32) -> bool {
    unsafe {
        if SetCursorPos(x, y).is_err() {
            return false;
        }
        let ev = |f| INPUT {
            r#type: INPUT_MOUSE,
            Anonymous: INPUT_0 {
                mi: MOUSEINPUT { dx: 0, dy: 0, mouseData: 0, dwFlags: f, time: 0, dwExtraInfo: 0 },
            },
        };
        let inputs = [ev(MOUSEEVENTF_LEFTDOWN), ev(MOUSEEVENTF_LEFTUP)];
        SendInput(&inputs, size_of::<INPUT>() as i32) == 2
    }
}

pub fn window_title(hwnd: HWND) -> String {
    let mut buf = [0u16; 512];
    let n = unsafe { GetWindowTextW(hwnd, &mut buf) };
    String::from_utf16_lossy(&buf[..n.max(0) as usize])
}

pub fn process_name(hwnd: HWND) -> Option<String> {
    unsafe {
        let mut pid = 0u32;
        GetWindowThreadProcessId(hwnd, Some(&mut pid));
        let h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid).ok()?;
        let mut buf = [0u16; 512];
        let mut len = buf.len() as u32;
        let ok = QueryFullProcessImageNameW(h, PROCESS_NAME_WIN32, PWSTR(buf.as_mut_ptr()), &mut len);
        let _ = CloseHandle(h);
        ok.ok()?;
        let path = String::from_utf16_lossy(&buf[..len as usize]);
        path.rsplit('\\').next().map(String::from)
    }
}

pub fn screen_summary() -> ScreenSummary {
    let hwnd = unsafe { GetForegroundWindow() };
    ScreenSummary {
        app: process_name(hwnd),
        title: Some(window_title(hwnd)).filter(|t| !t.is_empty()),
        url: None,
        text: None,
    }
}
