//! Text on screen that UI Automation can't see (plain text, custom-drawn apps, images of
//! text), read on the device with Windows' own OCR. No model, nothing leaves the device.

use windows::{
    Graphics::Imaging::{BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap},
    Media::Ocr::OcrEngine,
    Storage::Streams::DataWriter,
    Win32::System::Com::{CoInitializeEx, COINIT_MULTITHREADED},
};

use super::image::Shot;

pub struct Line {
    pub text: String,
    /// Screen rectangle: left, top, right, bottom.
    pub rect: (i32, i32, i32, i32),
}

/// Every line of text in the picture, in reading order, in the languages of the user's
/// Windows profile (Hindi too, when its OCR pack is installed).
pub fn lines(shot: &Shot) -> Vec<Line> {
    let run = || -> windows::core::Result<Vec<Line>> {
        let _ = unsafe { CoInitializeEx(None, COINIT_MULTITHREADED) };
        let engine = OcrEngine::TryCreateFromUserProfileLanguages()?;
        let max = OcrEngine::MaxImageDimension()?;
        if shot.width > max || shot.height > max {
            return Ok(Vec::new());
        }
        let writer = DataWriter::new()?;
        writer.WriteBytes(&shot.bgra)?;
        let bitmap = SoftwareBitmap::CreateCopyWithAlphaFromBuffer(
            &writer.DetachBuffer()?,
            BitmapPixelFormat::Bgra8,
            shot.width as i32,
            shot.height as i32,
            BitmapAlphaMode::Ignore,
        )?;
        let result = engine.RecognizeAsync(&bitmap)?.get()?;
        let found = result.Lines()?;
        let (ox, oy) = (shot.rect.0, shot.rect.1);
        let mut out = Vec::new();
        for i in 0..found.Size()? {
            let line = found.GetAt(i)?;
            let text = line.Text()?.to_string();
            let words = line.Words()?;
            let (mut l, mut t, mut r, mut b) = (f32::MAX, f32::MAX, f32::MIN, f32::MIN);
            for j in 0..words.Size()? {
                let w = words.GetAt(j)?.BoundingRect()?;
                l = l.min(w.X);
                t = t.min(w.Y);
                r = r.max(w.X + w.Width);
                b = b.max(w.Y + w.Height);
            }
            if text.trim().is_empty() || r <= l || b <= t {
                continue;
            }
            out.push(Line { text, rect: (ox + l as i32, oy + t as i32, ox + r as i32, oy + b as i32) });
        }
        Ok(out)
    };
    run().unwrap_or_else(|e| {
        log::warn!("OCR: {e}");
        Vec::new()
    })
}
