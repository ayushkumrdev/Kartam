//! A picture of the foreground window, for OCR on the device and, only with the user's vision
//! switch on, for the vision model. Kept in memory for one step; never stored or logged.

use std::mem::size_of;

use windows::Win32::{
    Foundation::RECT,
    Graphics::Gdi::{
        CreateCompatibleBitmap, CreateCompatibleDC, DeleteDC, DeleteObject, GetDC, GetDIBits, ReleaseDC,
        SelectObject, BITMAPINFO, BITMAPINFOHEADER, BI_RGB, DIB_RGB_COLORS,
    },
    Storage::Xps::{PrintWindow, PRINT_WINDOW_FLAGS},
    UI::WindowsAndMessaging::{GetForegroundWindow, GetWindowRect, PW_RENDERFULLCONTENT},
};

use super::image::Shot;

/// The window in front, as it draws itself (also when partly covered). None for windows that
/// are too small, minimised or refuse to draw.
pub fn foreground() -> Option<Shot> {
    unsafe {
        let hwnd = GetForegroundWindow();
        let mut r = RECT::default();
        GetWindowRect(hwnd, &mut r).ok()?;
        let (w, h) = (r.right - r.left, r.bottom - r.top);
        if !(8..=16_384).contains(&w) || !(8..=16_384).contains(&h) {
            return None;
        }
        let screen = GetDC(None);
        let dc = CreateCompatibleDC(Some(screen));
        let bmp = CreateCompatibleBitmap(screen, w, h);
        let old = SelectObject(dc, bmp.into());
        // PW_RENDERFULLCONTENT: Chrome, Edge and other GPU-drawn windows render too.
        let drawn = PrintWindow(hwnd, dc, PRINT_WINDOW_FLAGS(PW_RENDERFULLCONTENT)).as_bool();
        let mut info = BITMAPINFO {
            bmiHeader: BITMAPINFOHEADER {
                biSize: size_of::<BITMAPINFOHEADER>() as u32,
                biWidth: w,
                biHeight: -h, // top row first
                biPlanes: 1,
                biBitCount: 32,
                biCompression: BI_RGB.0,
                ..Default::default()
            },
            ..Default::default()
        };
        let mut bgra = vec![0u8; (w * h * 4) as usize];
        let rows = GetDIBits(dc, bmp, 0, h as u32, Some(bgra.as_mut_ptr().cast()), &mut info, DIB_RGB_COLORS);
        SelectObject(dc, old);
        let _ = DeleteObject(bmp.into());
        let _ = DeleteDC(dc);
        ReleaseDC(None, screen);
        if !drawn || rows != h {
            return None;
        }
        Some(Shot {
            window: hwnd.0 as isize,
            rect: (r.left, r.top, r.right, r.bottom),
            width: w as u32,
            height: h as u32,
            bgra,
        })
    }
}

/// Is this still the window in front? A click by picture is only right on the same window.
pub fn still_in_front(window: isize) -> bool {
    unsafe { GetForegroundWindow().0 as isize == window }
}
