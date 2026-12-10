//! The overlay window: bottom-centre, always on top, and never steals focus, so every key
//! Kartam presses lands in the user's app, not in Kartam.

use tauri::{PhysicalPosition, WebviewWindow};

pub fn place(win: &WebviewWindow) -> tauri::Result<()> {
    let monitor = match win.current_monitor()? {
        Some(m) => m,
        None => match win.primary_monitor()? {
            Some(m) => m,
            None => return Ok(()),
        },
    };
    let area = monitor.work_area(); // excludes the taskbar
    let size = win.outer_size()?;
    let x = area.position.x + (area.size.width as i32 - size.width as i32) / 2;
    let y = area.position.y + area.size.height as i32 - size.height as i32;
    win.set_position(PhysicalPosition::new(x, y))?;
    Ok(())
}

#[cfg(windows)]
mod imp {
    use std::sync::atomic::{AtomicIsize, Ordering};

    use windows::Win32::{
        Foundation::HWND,
        UI::WindowsAndMessaging::{
            GetForegroundWindow, GetWindowLongPtrW, SetForegroundWindow, SetWindowLongPtrW,
            GWL_EXSTYLE, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW,
        },
    };

    /// The window the user was in before they opened the typing box.
    static PREVIOUS: AtomicIsize = AtomicIsize::new(0);

    fn hwnd(win: &tauri::WebviewWindow) -> Option<HWND> {
        win.hwnd().ok().map(|h| HWND(h.0 as _))
    }

    pub fn set_activatable(win: &tauri::WebviewWindow, activatable: bool) {
        let Some(h) = hwnd(win) else { return };
        unsafe {
            let mut ex = GetWindowLongPtrW(h, GWL_EXSTYLE);
            ex |= WS_EX_TOOLWINDOW.0 as isize;
            if activatable {
                ex &= !(WS_EX_NOACTIVATE.0 as isize);
            } else {
                ex |= WS_EX_NOACTIVATE.0 as isize;
            }
            SetWindowLongPtrW(h, GWL_EXSTYLE, ex);
        }
    }

    pub fn remember_foreground() {
        let h = unsafe { GetForegroundWindow() };
        PREVIOUS.store(h.0 as isize, Ordering::Relaxed);
    }

    pub fn restore_foreground() {
        let h = PREVIOUS.swap(0, Ordering::Relaxed);
        if h != 0 {
            unsafe {
                let _ = SetForegroundWindow(HWND(h as _));
            }
        }
    }
}

#[cfg(not(windows))]
mod imp {
    pub fn set_activatable(_: &tauri::WebviewWindow, _: bool) {}
    pub fn remember_foreground() {}
    pub fn restore_foreground() {}
}

pub use imp::*;

/// Open the typing box: let the overlay take keyboard focus for a moment.
pub fn begin_typing(win: &WebviewWindow) {
    remember_foreground();
    set_activatable(win, true);
    let _ = win.set_focus();
}

/// Close the typing box: give focus back to the user's app.
pub fn end_typing(win: &WebviewWindow) {
    set_activatable(win, false);
    restore_foreground();
}
