//! Pictures of a window as the vision model gets them: shrunk to a sensible size, PNG, and the
//! 0-1000 coordinates the model answers in mapped back to screen pixels. Pure code, every OS.

use base64::Engine;

/// A window's pixels as Windows gives them: BGRA, top row first.
pub struct Shot {
    /// The window's raw handle, to check it is still the one in front before a click.
    pub window: isize,
    /// Screen rectangle in physical pixels: left, top, right, bottom.
    pub rect: (i32, i32, i32, i32),
    pub width: u32,
    pub height: u32,
    pub bgra: Vec<u8>,
}

/// PNG of the shot, shrunk until its longer side is at most `max_side` (each pixel the average
/// of the pixels it covers, so text stays readable). Returns base64, width and height sent.
pub fn encode_png(shot: &Shot, max_side: u32) -> anyhow::Result<(String, u32, u32)> {
    let (sw, sh) = (shot.width, shot.height);
    anyhow::ensure!(sw > 0 && sh > 0 && shot.bgra.len() >= (sw * sh * 4) as usize, "empty picture");
    let longer = sw.max(sh);
    let max_side = max_side.max(1);
    let (w, h) = if longer <= max_side {
        (sw, sh)
    } else {
        (
            ((u64::from(sw) * u64::from(max_side) / u64::from(longer)) as u32).max(1),
            ((u64::from(sh) * u64::from(max_side) / u64::from(longer)) as u32).max(1),
        )
    };
    let span = |i: u32, out: u32, src: u32| {
        let a = (u64::from(i) * u64::from(src) / u64::from(out)) as u32;
        let b = ((u64::from(i + 1) * u64::from(src)).div_ceil(u64::from(out)) as u32).min(src);
        (a, b.max(a + 1))
    };
    let mut rgb = Vec::with_capacity((w * h * 3) as usize);
    if (w, h) == (sw, sh) {
        // Small enough already: only BGRA → RGB.
        for px in shot.bgra.chunks_exact(4).take((sw * sh) as usize) {
            rgb.extend([px[2], px[1], px[0]]);
        }
        return finish_png(rgb, w, h);
    }
    for y in 0..h {
        let (y0, y1) = span(y, h, sh);
        for x in 0..w {
            let (x0, x1) = span(x, w, sw);
            let (mut r, mut g, mut b) = (0u32, 0u32, 0u32);
            for yy in y0..y1 {
                for xx in x0..x1 {
                    let i = ((yy * sw + xx) * 4) as usize;
                    b += u32::from(shot.bgra[i]);
                    g += u32::from(shot.bgra[i + 1]);
                    r += u32::from(shot.bgra[i + 2]);
                }
            }
            let n = (y1 - y0) * (x1 - x0);
            rgb.extend([(r / n) as u8, (g / n) as u8, (b / n) as u8]);
        }
    }
    finish_png(rgb, w, h)
}

fn finish_png(rgb: Vec<u8>, w: u32, h: u32) -> anyhow::Result<(String, u32, u32)> {
    let mut png = Vec::new();
    let mut enc = png::Encoder::new(&mut png, w, h);
    enc.set_color(png::ColorType::Rgb);
    enc.set_depth(png::BitDepth::Eight);
    enc.set_compression(png::Compression::Fast);
    enc.write_header()?.write_image_data(&rgb)?;
    Ok((base64::engine::general_purpose::STANDARD.encode(png), w, h))
}

/// A point the model gave on a 0-1000 scale of the picture, in screen pixels of the window.
pub fn to_screen(rect: (i32, i32, i32, i32), point: [i32; 2]) -> (i32, i32) {
    let (l, t, r, b) = rect;
    let x = point[0].clamp(0, 1000) as i64;
    let y = point[1].clamp(0, 1000) as i64;
    (l + (x * (r - l) as i64 / 1000) as i32, t + (y * (b - t) as i64 / 1000) as i32)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn shot(w: u32, h: u32) -> Shot {
        Shot { window: 0, rect: (100, 50, 100 + w as i32, 50 + h as i32), width: w, height: h, bgra: vec![200; (w * h * 4) as usize] }
    }

    #[test]
    fn big_windows_are_shrunk_small_ones_kept() {
        let (_, w, h) = encode_png(&shot(3840, 2000), 1600).unwrap();
        assert_eq!((w, h), (1600, 833));
        let (_, w, h) = encode_png(&shot(1918, 1018), 1600).unwrap();
        assert_eq!((w, h), (1600, 849));
        let (b64, w, h) = encode_png(&shot(800, 600), 1600).unwrap();
        assert_eq!((w, h), (800, 600));
        let png = base64::engine::general_purpose::STANDARD.decode(b64).unwrap();
        assert_eq!(&png[1..4], b"PNG");
        // Colours survive both paths: BGRA (10, 20, 30) is RGB (30, 20, 10).
        let mut small = shot(2, 2);
        small.bgra = [10, 20, 30, 255].repeat(4);
        let mut big = shot(4, 4);
        big.bgra = [10, 20, 30, 255].repeat(16);
        for (s, max) in [(small, 16), (big, 2)] {
            let (b64, _, _) = encode_png(&s, max).unwrap();
            let bytes = base64::engine::general_purpose::STANDARD.decode(b64).unwrap();
            let mut reader = png::Decoder::new(std::io::Cursor::new(bytes)).read_info().unwrap();
            let mut buf = vec![0; reader.output_buffer_size().unwrap()];
            reader.next_frame(&mut buf).unwrap();
            assert_eq!(&buf[..3], &[30, 20, 10]);
        }
    }

    #[test]
    fn model_points_map_to_the_window_on_screen() {
        let rect = (100, 50, 1100, 650);
        assert_eq!(to_screen(rect, [0, 0]), (100, 50));
        assert_eq!(to_screen(rect, [500, 500]), (600, 350));
        assert_eq!(to_screen(rect, [1000, 1000]), (1100, 650));
        assert_eq!(to_screen(rect, [1500, -20]), (1100, 50)); // never outside the window
    }
}
