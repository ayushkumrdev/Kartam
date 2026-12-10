"""Render the Kartam mark (same geometry as docs/brand/kartam-mark.svg) into app icons."""
import sys
from PIL import Image, ImageDraw, ImageFilter
OUT = sys.argv[1]
S = 1024
def lerp(a, b, t): return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))
STOPS = [(0, (0x8B, 0x7B, 0xFF)), (.55, (0xC4, 0x6B, 0xFF)), (1, (0xFF, 0x9A, 0x4D))]
def grad(t):
    for (t0, c0), (t1, c1) in zip(STOPS, STOPS[1:]):
        if t <= t1: return lerp(c0, c1, (t - t0) / (t1 - t0))
    return STOPS[-1][1]
def mark(size, pad):
    """Gradient mark on transparent, the 64-unit design mapped into size with pad."""
    k = (size - 2 * pad) / 64
    P = lambda x, y: (pad + x * k, pad + y * k)
    m = Image.new("L", (size, size), 0); d = ImageDraw.Draw(m)
    w = 7.5 * k
    for pts in [[(19, 13), (19, 51)], [(45, 13), (27, 32), (39.5, 44.5)]]:
        d.line([P(*q) for q in pts], fill=255, width=round(w), joint="curve")
        for c in (pts[0], pts[-1]):
            x, y = P(*c); d.ellipse([x - w / 2, y - w / 2, x + w / 2, y + w / 2], fill=255)
    dot = Image.new("L", (size, size), 0)
    x, y = P(47, 51); r = 4.8 * k; ImageDraw.Draw(dot).ellipse([x - r, y - r, x + r, y + r], fill=255)
    g = Image.new("RGB", (size, size))
    gp = g.load()
    for yy in range(size):
        for xx in range(size):
            gp[xx, yy] = grad(min(1, max(0, ((xx + yy) / (2 * size) - 0.24) / 0.46)))
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0)); out.paste(g, (0, 0), m)
    out.paste(Image.new("RGB", (size, size), (0xFF, 0x9A, 0x4D)), (0, 0), dot)
    both = Image.new("L", (size, size), 0); both.paste(255, (0, 0), m); both.paste(255, (0, 0), dot)
    return out, both
def tile():
    t = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    bg = Image.new("RGBA", (S, S)); bp = bg.load()
    for y in range(S):
        c = lerp((0x1A, 0x1A, 0x33), (0x0A, 0x0A, 0x14), y / S)
        for x in range(S): bp[x, y] = (*c, 255)
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, S - 1, S - 1], radius=round(S * .23), fill=255)
    t.paste(bg, (0, 0), mask)
    # soft glow behind the mark, then the mark
    mk, m = mark(S, round(S * .18))
    glow = Image.new("RGBA", (S, S), (150, 100, 255, 0)); glow.putalpha(m.filter(ImageFilter.GaussianBlur(S * .04)).point(lambda v: v * .55))
    t.alpha_composite(glow); t.alpha_composite(mk)
    # inner hairline highlight
    hl = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(hl).rounded_rectangle([3, 3, S - 4, S - 4], radius=round(S * .23) - 3, outline=(255, 255, 255, 28), width=4)
    t.alpha_composite(hl)
    return t
big = tile()
big.save(f"{OUT}/icon.png")
for name, px in [("32x32.png", 32), ("64x64.png", 64), ("128x128.png", 128), ("128x128@2x.png", 256),
                 ("Square30x30Logo.png", 30), ("Square44x44Logo.png", 44), ("Square71x71Logo.png", 71),
                 ("Square89x89Logo.png", 89), ("Square107x107Logo.png", 107), ("Square142x142Logo.png", 142),
                 ("Square150x150Logo.png", 150), ("Square284x284Logo.png", 284), ("Square310x310Logo.png", 310),
                 ("StoreLogo.png", 50)]:
    big.resize((px, px), Image.LANCZOS).save(f"{OUT}/{name}")
big.save(f"{OUT}/icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
big.save(f"{OUT}/icon.icns")
print("ok")
