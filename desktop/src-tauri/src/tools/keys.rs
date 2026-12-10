//! Keyboard: shortcuts, media keys and Unicode typing (Hindi included) via SendInput.

use std::{mem::size_of, thread::sleep, time::Duration};

use windows::Win32::UI::Input::KeyboardAndMouse::*;

use crate::protocol::{Action, Outcome};

fn vk(name: &str) -> Option<(VIRTUAL_KEY, bool)> {
    // (key, is_extended)
    let k = match name.to_ascii_lowercase().as_str() {
        "ctrl" | "control" => (VK_CONTROL, false),
        "alt" => (VK_MENU, false),
        "shift" => (VK_SHIFT, false),
        "win" | "windows" | "meta" => (VK_LWIN, true),
        "enter" | "return" => (VK_RETURN, false),
        "tab" => (VK_TAB, false),
        "esc" | "escape" => (VK_ESCAPE, false),
        "space" => (VK_SPACE, false),
        "backspace" => (VK_BACK, false),
        "delete" | "del" => (VK_DELETE, true),
        "home" => (VK_HOME, true),
        "end" => (VK_END, true),
        "pageup" | "page_up" => (VK_PRIOR, true),
        "pagedown" | "page_down" => (VK_NEXT, true),
        "left" => (VK_LEFT, true),
        "right" => (VK_RIGHT, true),
        "up" => (VK_UP, true),
        "down" => (VK_DOWN, true),
        "media_play_pause" => (VK_MEDIA_PLAY_PAUSE, true),
        "media_next_track" => (VK_MEDIA_NEXT_TRACK, true),
        "media_prev_track" => (VK_MEDIA_PREV_TRACK, true),
        "volume_up" => (VK_VOLUME_UP, true),
        "volume_down" => (VK_VOLUME_DOWN, true),
        "volume_mute" => (VK_VOLUME_MUTE, true),
        // The +/= and -/_ keys: ctrl+plus and ctrl+minus zoom in browsers and Office.
        "plus" | "+" | "=" | "equals" => (VK_OEM_PLUS, false),
        "minus" | "-" => (VK_OEM_MINUS, false),
        s if s.len() == 1 => {
            let c = s.as_bytes()[0].to_ascii_uppercase();
            if c.is_ascii_alphanumeric() {
                (VIRTUAL_KEY(c as u16), false)
            } else {
                return None;
            }
        }
        s if s.starts_with('f') && s[1..].parse::<u16>().is_ok_and(|n| (1..=24).contains(&n)) => {
            (VIRTUAL_KEY(VK_F1.0 + s[1..].parse::<u16>().unwrap() - 1), false)
        }
        _ => return None,
    };
    Some(k)
}

fn key_input(key: VIRTUAL_KEY, extended: bool, up: bool) -> INPUT {
    let mut flags = KEYBD_EVENT_FLAGS(0);
    if extended {
        flags |= KEYEVENTF_EXTENDEDKEY;
    }
    if up {
        flags |= KEYEVENTF_KEYUP;
    }
    INPUT {
        r#type: INPUT_KEYBOARD,
        Anonymous: INPUT_0 {
            ki: KEYBDINPUT { wVk: key, wScan: 0, dwFlags: flags, time: 0, dwExtraInfo: 0 },
        },
    }
}

fn send(inputs: &[INPUT]) -> bool {
    let sent = unsafe { SendInput(inputs, size_of::<INPUT>() as i32) };
    sent as usize == inputs.len()
}

/// Press a chord (all keys down in order, then up in reverse), `repeat` times.
pub fn press(action: &Action) -> Outcome {
    let names: Vec<String> = action
        .args
        .get("keys")
        .and_then(|v| v.as_array())
        .map(|a| a.iter().filter_map(|k| k.as_str().map(String::from)).collect())
        .unwrap_or_default();
    let mut chord = Vec::with_capacity(names.len());
    for n in &names {
        match vk(n) {
            Some(k) => chord.push(k),
            None => return Outcome::fail(format!("unknown key: {n}")),
        }
    }
    if chord.is_empty() {
        return Outcome::fail("no keys given");
    }
    let repeat = action.int_arg("repeat", 1).clamp(1, 50);
    for i in 0..repeat {
        let mut inputs: Vec<INPUT> = chord.iter().map(|&(k, e)| key_input(k, e, false)).collect();
        inputs.extend(chord.iter().rev().map(|&(k, e)| key_input(k, e, true)));
        if !send(&inputs) {
            return Outcome::fail("the keyboard input was blocked");
        }
        if i + 1 < repeat {
            sleep(Duration::from_millis(15));
        }
    }
    Outcome::ok()
}

/// Type any text, in any script, into the focused box. Uses KEYEVENTF_UNICODE, so it does not
/// depend on the user's keyboard layout.
pub fn type_text(text: &str) -> Outcome {
    if text.is_empty() {
        return Outcome::ok();
    }
    let mut inputs = Vec::with_capacity(text.len() * 4);
    for unit in text.encode_utf16() {
        for up in [false, true] {
            let mut flags = KEYEVENTF_UNICODE;
            if up {
                flags |= KEYEVENTF_KEYUP;
            }
            inputs.push(INPUT {
                r#type: INPUT_KEYBOARD,
                Anonymous: INPUT_0 {
                    ki: KEYBDINPUT {
                        wVk: VIRTUAL_KEY(0),
                        wScan: unit,
                        dwFlags: flags,
                        time: 0,
                        dwExtraInfo: 0,
                    },
                },
            });
        }
    }
    // Send in small batches so slow apps don't drop characters, and so the kill switch can
    // cut a long text off part-way.
    for chunk in inputs.chunks(64) {
        if super::halted() {
            return Outcome::fail("stopped");
        }
        if !send(chunk) {
            return Outcome::fail("the keyboard input was blocked");
        }
        sleep(Duration::from_millis(5));
    }
    Outcome::ok()
}

/// Key-up for every modifier and a left-button-up: nothing stays held after the kill switch.
pub fn release_all() {
    let mut inputs: Vec<INPUT> = [VK_CONTROL, VK_SHIFT, VK_MENU, VK_LWIN, VK_RWIN]
        .into_iter()
        .map(|k| key_input(k, k == VK_LWIN || k == VK_RWIN, true))
        .collect();
    inputs.push(INPUT {
        r#type: INPUT_MOUSE,
        Anonymous: INPUT_0 {
            mi: MOUSEINPUT {
                dx: 0,
                dy: 0,
                mouseData: 0,
                dwFlags: MOUSEEVENTF_LEFTUP,
                time: 0,
                dwExtraInfo: 0,
            },
        },
    });
    send(&inputs);
}
