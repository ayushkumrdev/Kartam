"""Render the Kartam mark into app icons. Flat: charcoal tile, white K, one saffron dot.
Same geometry as docs/brand/kartam-mark.svg."""
import sys
from PIL import Image, ImageDraw

OUT = sys.argv[1]
S = 1024
INK, WHITE, DOT = (28, 28, 30), (255, 255, 255), (200, 100, 46)


def draw_mark(d, size, pad, stroke, dot):
    k = (size - 2 * pad) / 64
    P = lambda x, y: (pad + x * k, pad + y * k)
    w = 7.5 * k
    for pts in [[(19, 13), (19, 51)], [(45, 13), (27, 32), (39.5, 44.5)]]:
        d.line([P(*q) for q in pts], fill=stroke, width=round(w), joint="curve")
        for c in (pts[0], pts[-1]):
            x, y = P(*c)
            d.ellipse([x - w / 2, y - w / 2, x + w / 2, y + w / 2], fill=stroke)
    x, y = P(47, 51)
    r = 4.8 * k
    d.ellipse([x - r, y - r, x + r, y + r], fill=dot)


def tile():
    t = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(t)
    d.rounded_rectangle([0, 0, S - 1, S - 1], radius=round(S * 0.22), fill=INK)
    draw_mark(d, S, round(S * 0.2), WHITE, DOT)
    return t


def mark_only(stroke):
    m = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    draw_mark(ImageDraw.Draw(m), S, 0, stroke, DOT)
    return m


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
if len(sys.argv) > 2:  # brand folder: tile + mark on light backgrounds
    big.save(f"{sys.argv[2]}/kartam-icon.png")
    mark_only(INK).save(f"{sys.argv[2]}/kartam-mark.png")
print("ok")
