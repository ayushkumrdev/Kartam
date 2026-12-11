"""Kartam brand assets from the logo artwork (docs/brand/kartam-logo-original.webp).

Writes:
  docs/brand/kartam-mark.png     the mark on a transparent background (1024 px)
  docs/brand/kartam-icon.png     the app tile: mark on a white rounded square
  desktop/src/lib/kartam-mark.png  the mark for the overlay (256 px)
  desktop/src/lib/petals/petal-N.png  each petal alone on the full canvas (384 px), clockwise
                                 from the top, so the app can move every petal on its own
  desktop/src-tauri/icons/*      every app icon size

Run from the repo root:
  uv run --project server --with pillow --with numpy --with scipy python docs/brand/make_icons.py
Add --petals-only to rewrite only the petals.
"""

import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

BRAND = Path("docs/brand")
ICONS = Path("desktop/src-tauri/icons")
OVERLAY = Path("desktop/src/lib/kartam-mark.png")
PETALS = Path("desktop/src/lib/petals")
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


def petals(m: Image.Image, px: int = 384) -> None:
    """Split the mark into its six petals (they never touch), ordered clockwise from the top.

    Faint edge pixels belong to the nearest petal, so the six layers add up to the whole mark.
    """
    from scipy import ndimage

    a = np.asarray(m)
    alpha = a[..., 3]
    lab, n = ndimage.label(alpha > 4)
    sizes = ndimage.sum(np.ones_like(alpha), lab, range(1, n + 1))
    keep = np.argsort(sizes)[::-1][:6] + 1
    core = np.where(np.isin(lab, keep), lab, 0)
    _, (iy, ix) = ndimage.distance_transform_edt(core == 0, return_indices=True)
    owner = core[iy, ix]
    angles = []
    for k in keep:
        ys, xs = np.nonzero(core == k)
        angles.append((np.degrees(np.arctan2(xs.mean() - S / 2, S / 2 - ys.mean())) % 360, k))
    PETALS.mkdir(parents=True, exist_ok=True)
    for i, (_, k) in enumerate(sorted(angles)):
        layer = a.copy()
        layer[..., 3] = np.where(owner == k, alpha, 0)
        solid(Image.fromarray(layer, "RGBA"), 1.6).resize((px, px), Image.LANCZOS).save(
            PETALS / f"petal-{i}.png", optimize=True)


m = mark()
if "--petals-only" in sys.argv:
    petals(m)
    print("ok")
    sys.exit()
m.save(BRAND / "kartam-mark.png")
petals(m)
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
