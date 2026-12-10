"""Kartam brand assets from the logo artwork (docs/brand/kartam-logo-original.webp).

Writes:
  docs/brand/kartam-mark.png     the mark on a transparent background (1024 px)
  docs/brand/kartam-icon.png     the app tile: mark on a white rounded square
  desktop/src/lib/kartam-mark.png  the mark for the overlay (256 px)
  desktop/src-tauri/icons/*      every app icon size

Run from the repo root:  uv run --project server --with pillow --with numpy python docs/brand/make_icons.py
"""

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

BRAND = Path("docs/brand")
ICONS = Path("desktop/src-tauri/icons")
OVERLAY = Path("desktop/src/lib/kartam-mark.png")
S = 1024


def mark() -> Image.Image:
    """Cut the mark out of its near-white background (colour-to-alpha against white)."""
    src = Image.open(BRAND / "kartam-logo-original.webp").convert("RGB")
    a = np.asarray(src).astype(np.float32)
    ys, xs = np.where(a.min(axis=2) < 235)
    cx, cy = (xs.min() + xs.max()) / 2, (ys.min() + ys.max()) / 2
    half = max(xs.max() - xs.min(), ys.max() - ys.min()) / 2 + 12
    box = tuple(int(round(v)) for v in (cx - half, cy - half, cx + half, cy + half))
    a = np.asarray(src.crop(box)).astype(np.float32)
    bg = 254.0
    alpha = np.clip((bg - a).max(axis=2) / bg, 0, 1)
    alpha = np.where(alpha < 0.02, 0, alpha)  # paper noise
    safe = np.maximum(alpha, 1e-3)[..., None]
    rgb = np.clip(bg - (bg - a) / safe, 0, 255)
    out = np.dstack([rgb, alpha * 255]).astype(np.uint8)
    return Image.fromarray(out, "RGBA").resize((S, S), Image.LANCZOS)


def solid(m: Image.Image, gain: float) -> Image.Image:
    """Denser copy for small sizes, where pale petals would vanish."""
    r, g, b, al = m.split()
    al = al.point(lambda v: min(255, int(v * gain)))
    return Image.merge("RGBA", (r, g, b, al))


def tile(m: Image.Image) -> Image.Image:
    t = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(t).rounded_rectangle([0, 0, S - 1, S - 1], radius=round(S * 0.22), fill=(255, 255, 255, 255))
    inner = round(S * 0.8)
    t.alpha_composite(solid(m, 1.6).resize((inner, inner), Image.LANCZOS), ((S - inner) // 2, (S - inner) // 2))
    return t


m = mark()
m.save(BRAND / "kartam-mark.png")
solid(m, 1.5).resize((256, 256), Image.LANCZOS).save(OVERLAY)
big = tile(m)
big.save(BRAND / "kartam-icon.png")
big.save(ICONS / "icon.png")
for name, px in [("32x32.png", 32), ("64x64.png", 64), ("128x128.png", 128), ("128x128@2x.png", 256),
                 ("Square30x30Logo.png", 30), ("Square44x44Logo.png", 44), ("Square71x71Logo.png", 71),
                 ("Square89x89Logo.png", 89), ("Square107x107Logo.png", 107), ("Square142x142Logo.png", 142),
                 ("Square150x150Logo.png", 150), ("Square284x284Logo.png", 284), ("Square310x310Logo.png", 310),
                 ("StoreLogo.png", 50)]:
    big.resize((px, px), Image.LANCZOS).save(ICONS / name)
big.save(ICONS / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
big.save(ICONS / "icon.icns")
print("ok")
