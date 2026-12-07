#!/usr/bin/env python3
"""Astral Age Sprint — make the pilot video + keyframes sheet.

Everything is generated procedurally (numpy + PIL + ffmpeg): original
characters, visuals and audio, nothing borrowed. 8 shots, 60.5 s total,
vertical 720x1280, H.264 + AAC. The sheet is built with the exact
ffmpeg commands from the bounty rules.
"""
import math
import os
import subprocess
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageChops

W, H = 720, 1280
FPS = 30
SHOT = 8.0          # seconds per shot
FADE = 0.5          # crossfade seconds
N_SHOTS = 8
DUR = N_SHOTS * SHOT - (N_SHOTS - 1) * FADE  # 60.5 s

HERE = os.path.dirname(os.path.abspath(__file__))


# ---------------------------------------------------------------- helpers
def rng(seed):
    return np.random.default_rng(seed)


def vgrad(w, h, stops):
    """Vertical gradient. stops: list of (pos 0..1, (r,g,b))."""
    ys = np.linspace(0, 1, h)
    arr = np.zeros((h, w, 3), dtype=np.float32)
    for c in range(3):
        xs = [s[0] for s in stops]
        vs = [s[1][c] for s in stops]
        arr[:, :, c] = np.interp(ys, xs, vs)[:, None]
    return Image.fromarray(arr.astype(np.uint8), "RGB")


def nebula(base, seed, palette, strength=0.75, blobs=3):
    """Airbrushed nebula clouds screen-blended over base."""
    r = rng(seed)
    w, h = base.size
    cloud = np.zeros((h, w, 3), dtype=np.float32)
    for b in range(blobs):
        # low-res random field, blurred -> soft cloud
        lw, lh = 48, 85
        field = r.random((lh, lw)).astype(np.float32)
        fimg = Image.fromarray((field * 255).astype(np.uint8)).resize(
            (w, h), Image.BICUBIC).filter(ImageFilter.GaussianBlur(28))
        f = np.asarray(fimg, dtype=np.float32) / 255.0
        f = np.clip((f - 0.35) * 2.2, 0, 1)  # threshold -> wisps
        f = f ** 1.6
        col = np.array(palette[b % len(palette)], dtype=np.float32)
        cloud += f[:, :, None] * col[None, None, :]
    cloud = np.clip(cloud, 0, 255)
    cimg = Image.fromarray(cloud.astype(np.uint8), "RGB")
    out = ImageChops.screen(base, cimg)
    return Image.blend(base, out, strength)


def add_stars(img, seed, n=650, bright=14):
    r = rng(seed)
    w, h = img.size
    layer = Image.new("RGB", (w, h), (0, 0, 0))
    d = ImageDraw.Draw(layer)
    xs = r.integers(0, w, n)
    ys = r.integers(0, h, n)
    bs = r.random(n) ** 3
    for x, y, b in zip(xs, ys, bs):
        v = int(60 + 195 * b)
        s = 1 if b < 0.92 else 2
        d.ellipse([x, y, x + s, y + s], fill=(v, v, int(v * 0.95)))
    for _ in range(bright):
        x, y = int(r.integers(30, w - 30)), int(r.integers(30, h - 30))
        v = int(r.integers(200, 256))
        L = int(r.integers(6, 14))
        d.line([x - L, y, x + L, y], fill=(v, v, v), width=1)
        d.line([x, y - L, x, y + L], fill=(v, v, v), width=1)
        d.ellipse([x - 2, y - 2, x + 2, y + 2], fill=(255, 255, 255))
    layer = layer.filter(ImageFilter.GaussianBlur(0.6))
    return ImageChops.add(img, layer)


def glow(img, shapes, blur=18, strength=1.0):
    """shapes: fn(ImageDraw) drawing bright shapes on black; blurred + added."""
    layer = Image.new("RGB", img.size, (0, 0, 0))
    d = ImageDraw.Draw(layer)
    shapes(d)
    layer = layer.filter(ImageFilter.GaussianBlur(blur))
    out = ImageChops.add(img, layer)
    return Image.blend(img, out, strength) if strength < 1 else out


def planet(img, cx, cy, rad, base_col, glow_col, seed=0):
    """Airbrushed planet disc with terminator shadow + halo."""
    r = rng(seed)
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    # halo
    halo = Image.new("RGBA", img.size, (0, 0, 0, 0))
    dh = ImageDraw.Draw(halo)
    dh.ellipse([cx - rad * 1.5, cy - rad * 1.5, cx + rad * 1.5, cy + rad * 1.5],
               fill=glow_col[:3] + (60,))
    halo = halo.filter(ImageFilter.GaussianBlur(40))
    img = Image.alpha_composite(img.convert("RGBA"), halo)
    # disc: radial shading via concentric ellipses
    for i in range(rad, 0, -3):
        t = i / rad
        shade = 0.35 + 0.65 * (1 - t)
        col = tuple(min(255, int(c * shade)) for c in base_col)
        d.ellipse([cx - i, cy - i, cx + i, cy + i], fill=col + (255,))
    # terminator shadow: dark crescent on lower-right
    sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ds = ImageDraw.Draw(sh)
    ds.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], fill=(8, 6, 24, 130))
    ds.ellipse([cx - rad - rad * 0.55, cy - rad - rad * 0.25,
                cx + rad - rad * 0.55, cy + rad - rad * 0.25],
               fill=(0, 0, 0, 0))
    sh = sh.filter(ImageFilter.GaussianBlur(6))
    img = Image.alpha_composite(img, sh)
    img = Image.alpha_composite(img, layer)
    # bands
    d2 = ImageDraw.Draw(img)
    for k, off in enumerate((-0.3, 0.05, 0.4)):
        y = cy + rad * off
        d2.arc([cx - rad * 0.95, y - rad * 0.12, cx + rad * 0.95, y + rad * 0.12],
               200, 340, fill=(255, 255, 255, 60), width=3)
    return img.convert("RGB")


def sigil(img, cx, cy, rad, col, seed=1, spokes=12):
    """Glowing geometric sigil: rings, spokes, rune ticks."""
    r = rng(seed)
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    c = col + (255,)
    for rr, wdt in ((rad, 3), (rad * 0.78, 2), (rad * 0.45, 2)):
        d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], outline=c, width=wdt)
    for k in range(spokes):
        a = 2 * math.pi * k / spokes
        x1 = cx + math.cos(a) * rad * 0.78
        y1 = cy + math.sin(a) * rad * 0.78
        x2 = cx + math.cos(a) * rad
        y2 = cy + math.sin(a) * rad
        d.line([x1, y1, x2, y2], fill=c, width=2)
    for k in range(spokes):
        a = 2 * math.pi * (k + 0.5) / spokes
        x = cx + math.cos(a) * rad * 0.62
        y = cy + math.sin(a) * rad * 0.62
        d.line([x - 6, y, x + 6, y], fill=c, width=2)
        d.line([x, y - 6, x, y + 6], fill=c, width=2)
    # inner triangle
    pts = []
    for k in range(3):
        a = -math.pi / 2 + 2 * math.pi * k / 3
        pts.append((cx + math.cos(a) * rad * 0.45, cy + math.sin(a) * rad * 0.45))
    d.polygon(pts, outline=c, width=2)
    glow_l = layer.filter(ImageFilter.GaussianBlur(6))
    img = Image.alpha_composite(img.convert("RGBA"), glow_l)
    img = Image.alpha_composite(img, layer)
    return img.convert("RGB")


def crystal(img, cx, cy, wdt, hgt, cols, seed=2):
    """Faceted crystal shard cluster."""
    r = rng(seed)
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    n = 5
    for k in range(n):
        off = (k - n // 2) * wdt * 0.55
        cw = wdt * r.uniform(0.5, 0.8)
        ch = hgt * r.uniform(0.55, 1.0)
        top = (cx + off, cy - ch)
        base_y = cy + hgt * 0.25
        pts = [(cx + off - cw / 2, base_y), (cx + off + cw / 2, base_y), top]
        col = cols[k % len(cols)]
        d.polygon(pts, fill=col + (235,))
        # facet line
        d.line([top, (cx + off, base_y)], fill=(255, 255, 255, 160), width=2)
        d.line([top, (cx + off - cw / 2, base_y)], fill=(255, 255, 255, 90), width=1)
    glow_l = layer.filter(ImageFilter.GaussianBlur(10))
    img = Image.alpha_composite(img.convert("RGBA"), glow_l)
    img = Image.alpha_composite(img, layer)
    return img.convert("RGB")


def traveller(img, x, y, s, rim=(255, 190, 120), cloak=(10, 8, 26)):
    """Hooded traveller silhouette, back to viewer, staff in hand.

    (x, y) = ground point under the figure; s = height in px.
    """
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    u = s / 100.0  # unit
    # cloak: wide trapezoid with wavy hem
    hem_y = y
    sh_y = y - s * 0.62
    pts = [
        (x - 16 * u, sh_y + 6 * u),
        (x + 16 * u, sh_y + 6 * u),
        (x + 26 * u, hem_y - 4 * u),
        (x + 18 * u, hem_y),
        (x + 8 * u, hem_y - 3 * u),
        (x - 2 * u, hem_y + 1 * u),
        (x - 12 * u, hem_y - 2 * u),
        (x - 24 * u, hem_y - 4 * u),
    ]
    d.polygon(pts, fill=cloak + (255,))
    # hood: rounded triangle + face shadow
    hood_cx, hood_cy = x, y - s * 0.78
    d.ellipse([hood_cx - 13 * u, hood_cy - 13 * u,
               hood_cx + 13 * u, hood_cy + 10 * u], fill=cloak + (255,))
    d.polygon([(hood_cx - 12 * u, hood_cy - 2 * u),
               (hood_cx + 12 * u, hood_cy - 2 * u),
               (hood_cx, hood_cy - 24 * u)], fill=cloak + (255,))
    d.ellipse([hood_cx - 7 * u, hood_cy - 7 * u,
               hood_cx + 7 * u, hood_cy + 5 * u], fill=(2, 2, 8, 255))
    # staff: line + glowing orb
    sx = x + 30 * u
    d.line([sx, y - s * 0.95, sx, y], fill=(30, 22, 44, 255), width=max(2, int(2 * u)))
    d.ellipse([sx - 5 * u, y - s * 1.02, sx + 5 * u, y - s * 0.92],
              fill=(255, 220, 150, 255))
    # rim light on the cloak's lit edge
    d.line([x + 16 * u, sh_y + 6 * u, x + 26 * u, hem_y - 4 * u],
           fill=rim + (220,), width=max(2, int(2 * u)))
    d.arc([hood_cx - 13 * u, hood_cy - 13 * u, hood_cx + 13 * u, hood_cy + 10 * u],
          -60, 60, fill=rim + (220,), width=max(2, int(2 * u)))
    glow_l = layer.filter(ImageFilter.GaussianBlur(4))
    img = Image.alpha_composite(img.convert("RGBA"), glow_l)
    img = Image.alpha_composite(img, layer)
    return img.convert("RGB")


def ground(img, y, col_top, col_bot):
    """Soft dark ground haze band from y to bottom."""
    w, h = img.size
    band = vgrad(w, h - y, [(0, col_top), (1, col_bot)])
    img.paste(band, (0, y))
    return img


# ---------------------------------------------------------------- shots
# Each shot returns a 720x1280 RGB image. Shot 1 and shot 8 both feature
# the hooded traveller, so the character is met in the opening and
# remembered by the end.

def shot1():
    # Opening grabber: traveller on a ridge under a huge ringed planet and
    # a glowing sigil in a magenta nebula sky.
    img = vgrad(W, H, [(0.0, (8, 5, 32)), (0.45, (48, 16, 88)),
                        (0.75, (120, 30, 90)), (1.0, (30, 8, 40))])
    img = nebula(img, 11, [(190, 60, 160), (90, 40, 180), (255, 120, 90)], 0.8)
    img = add_stars(img, 12, 700)
    img = planet(img, 500, 300, 150, (232, 190, 220), (200, 90, 160, 255), seed=13)
    img = sigil(img, 200, 420, 110, (255, 200, 120), seed=14)
    img = ground(img, 980, (26, 10, 46), (6, 3, 16))
    # ridge glow on horizon
    img = glow(img, lambda d: d.ellipse([60, 950, 660, 1010],
                                        fill=(255, 110, 80)), blur=26)
    img = traveller(img, 360, 1120, 340, rim=(255, 190, 120))
    return img


def shot2():
    # Chrome monolith: floating chrome pyramid over a teal sea of light.
    img = vgrad(W, H, [(0.0, (4, 14, 34)), (0.5, (10, 60, 90)),
                        (1.0, (4, 8, 24))])
    img = nebula(img, 21, [(40, 160, 200), (120, 80, 220)], 0.7)
    img = add_stars(img, 22, 600)
    img = planet(img, 150, 210, 80, (180, 220, 235), (60, 180, 220, 255), seed=23)
    # chrome pyramid: gradient facets
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    apex = (360, 380)
    base = [(180, 900), (540, 900)]
    left = [(180, 900), apex, (360, 900)]
    right = [(540, 900), apex, (360, 900)]
    d.polygon(left, fill=(200, 220, 235, 255))
    d.polygon(right, fill=(90, 110, 140, 255))
    d.line([apex, (360, 900)], fill=(255, 255, 255, 200), width=3)
    d.line([apex, base[0]], fill=(255, 255, 255, 160), width=2)
    d.line([apex, base[1]], fill=(255, 255, 255, 160), width=2)
    img = Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB")
    img = glow(img, lambda d: d.ellipse([300, 340, 420, 460],
                                        fill=(120, 220, 255)), blur=30)
    img = sigil(img, 360, 640, 90, (120, 230, 255), seed=24, spokes=8)
    img = ground(img, 900, (10, 26, 44), (2, 4, 14))
    # reflection shimmer
    img = glow(img, lambda d: d.ellipse([180, 900, 540, 960],
                                        fill=(60, 160, 200)), blur=22)
    return img


def shot3():
    # Crystal cavern: giant glowing crystals under a violet aurora sky.
    img = vgrad(W, H, [(0.0, (16, 6, 44)), (0.5, (64, 22, 110)),
                        (1.0, (10, 4, 26))])
    img = nebula(img, 31, [(150, 60, 220), (60, 200, 220)], 0.75)
    img = add_stars(img, 32, 500)
    # aurora bands
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    for k, (yy, col) in enumerate(((240, (80, 255, 190, 90)),
                                   (300, (140, 120, 255, 80)),
                                   (360, (255, 120, 220, 70)))):
        pts = [(0, yy + 40), (180, yy - 30), (360, yy + 20),
               (540, yy - 40), (720, yy + 30), (720, yy + 90),
               (540, yy + 20), (360, yy + 80), (180, yy + 30), (0, yy + 100)]
        d.polygon(pts, fill=col)
    layer = layer.filter(ImageFilter.GaussianBlur(18))
    img = Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB")
    img = ground(img, 860, (30, 12, 56), (6, 3, 16))
    img = crystal(img, 360, 700, 260, 480,
                  [(150, 220, 255), (200, 140, 255), (120, 240, 220),
                   (255, 170, 220), (170, 180, 255)], seed=33)
    img = glow(img, lambda d: d.ellipse([280, 180, 440, 300],
                                        fill=(190, 140, 255)), blur=34)
    return img


def shot4():
    # Starlit bridge: traveller crossing a bridge of light between
    # floating islands under a pink-blue nebula.
    img = vgrad(W, H, [(0.0, (10, 8, 46)), (0.5, (90, 40, 130)),
                        (1.0, (20, 6, 36))])
    img = nebula(img, 41, [(255, 110, 170), (80, 120, 255), (255, 190, 120)], 0.8)
    img = add_stars(img, 42, 800)
    img = planet(img, 580, 240, 95, (250, 200, 160), (255, 150, 90, 255), seed=43)
    # floating islands: flat lit tops, tapered rocky undersides, crystal spires
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    for (ix, iy, iw) in ((120, 700, 150), (480, 620, 170), (300, 860, 190)):
        d.polygon([(ix - iw // 2, iy), (ix + iw // 2, iy),
                   (ix + iw // 6, iy + 110), (ix - iw // 6, iy + 110)],
                  fill=(20, 13, 46, 255))
        d.polygon([(ix - iw // 2, iy), (ix + iw // 2, iy),
                   (ix + iw // 2 - 14, iy + 12), (ix - iw // 2 + 14, iy + 12)],
                  fill=(96, 70, 150, 255))
        d.polygon([(ix - 8, iy), (ix + 8, iy), (ix, iy - 46)],
                  fill=(150, 230, 255, 255))
    img = Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB")
    # bridge of light: glowing arc from lower-left to traveller
    img = glow(img, lambda d: (d.arc([80, 780, 640, 1180], 200, 340,
                                     fill=(255, 190, 130), width=16),
                               d.arc([80, 780, 640, 1180], 200, 340,
                                     fill=(255, 240, 210), width=5)), blur=12)
    img = ground(img, 1080, (22, 10, 44), (5, 3, 14))
    img = traveller(img, 430, 1060, 260, rim=(255, 200, 150))
    return img


def shot5():
    # Nebula heart: a swirling galaxy spiral with orbiting rune rings.
    img = vgrad(W, H, [(0.0, (6, 4, 30)), (0.5, (70, 18, 100)),
                        (1.0, (16, 4, 30))])
    img = nebula(img, 51, [(255, 90, 140), (255, 160, 80), (140, 80, 255)], 0.85)
    img = add_stars(img, 52, 900, bright=20)
    # spiral arms: arcs of glowing dots
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    r = rng(53)
    cx, cy = 360, 620
    for k in range(420):
        t = r.random() * 4.6
        rad = 20 + t * 62
        a = t * 1.35
        x = cx + math.cos(a) * rad * 0.9
        y = cy + math.sin(a) * rad * 0.55
        v = int(170 + 85 * (1 - rad / 320))
        s = 2 if rad > 150 else 3
        d.ellipse([x, y, x + s, y + s], fill=(v, int(v * 0.75), 255, 255))
    layer = layer.filter(ImageFilter.GaussianBlur(1.2))
    img = Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB")
    img = glow(img, lambda d: d.ellipse([260, 520, 460, 720],
                                        fill=(255, 140, 180)), blur=40)
    img = sigil(img, 360, 620, 150, (255, 210, 140), seed=54)
    img = ground(img, 1060, (20, 8, 40), (4, 2, 12))
    return img


def shot6():
    # The portal: a chrome ring opens over a mirror sea, traveller reaching.
    img = vgrad(W, H, [(0.0, (6, 20, 44)), (0.55, (20, 70, 120)),
                        (1.0, (4, 8, 22))])
    img = nebula(img, 61, [(60, 200, 255), (150, 100, 255)], 0.7)
    img = add_stars(img, 62, 650)
    # portal disc first (deep colours), then the chrome ring ON TOP of it
    inner = vgrad(270, 270, [(0, (70, 140, 220)), (0.5, (150, 80, 220)),
                             (1, (220, 110, 90))])
    mask = Image.new("L", (270, 270), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, 270, 270], fill=255)
    img.paste(inner, (225, 345), mask)
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.ellipse([210, 330, 510, 630], outline=(240, 248, 255, 255), width=18)
    d.ellipse([228, 348, 492, 612], outline=(140, 210, 255, 200), width=6)
    img = Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB")
    img = glow(img, lambda d: d.ellipse([210, 330, 510, 630],
                                        outline=(110, 180, 255), width=12), blur=22)
    img = ground(img, 900, (12, 30, 52), (3, 5, 16))
    # mirror reflection of the ring
    img = glow(img, lambda d: d.ellipse([230, 900, 490, 1120],
                                        fill=(90, 170, 230)), blur=24)
    img = traveller(img, 360, 1140, 280, rim=(160, 220, 255))
    return img


def shot7():
    # Sigil mandala burst: radiant geometry, gold and magenta, stars flare.
    img = vgrad(W, H, [(0.0, (30, 6, 40)), (0.5, (110, 24, 90)),
                        (1.0, (14, 4, 26))])
    img = nebula(img, 71, [(255, 170, 60), (255, 80, 160), (255, 220, 130)], 0.8)
    img = add_stars(img, 72, 750, bright=18)
    img = sigil(img, 360, 560, 260, (255, 215, 130), seed=73, spokes=16)
    img = sigil(img, 360, 560, 130, (255, 140, 200), seed=74, spokes=8)
    img = glow(img, lambda d: d.ellipse([300, 500, 420, 620],
                                        fill=(255, 230, 170)), blur=30)
    img = ground(img, 1000, (28, 10, 44), (6, 3, 14))
    img = crystal(img, 180, 900, 150, 260,
                  [(255, 200, 120), (255, 140, 200)], seed=75)
    img = crystal(img, 540, 900, 150, 260,
                  [(255, 200, 120), (200, 160, 255)], seed=76)
    return img


def shot8():
    # Finale: the traveller again, facing a radiant dawn portal — the
    # character met in the opening, remembered by the last.
    img = vgrad(W, H, [(0.0, (12, 8, 44)), (0.45, (120, 40, 110)),
                        (0.8, (255, 130, 70)), (1.0, (40, 10, 40))])
    img = nebula(img, 81, [(255, 150, 90), (255, 90, 170), (140, 90, 255)], 0.85)
    img = add_stars(img, 82, 700)
    # rising dawn sun
    img = glow(img, lambda d: d.ellipse([260, 300, 460, 500],
                                        fill=(255, 220, 150)), blur=44)
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.ellipse([300, 340, 420, 460], fill=(255, 240, 200, 255))
    img = Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB")
    img = sigil(img, 360, 400, 130, (255, 220, 150), seed=83)
    img = ground(img, 980, (30, 12, 48), (6, 3, 16))
    img = glow(img, lambda d: d.ellipse([60, 950, 660, 1010],
                                        fill=(255, 150, 90)), blur=26)
    img = traveller(img, 360, 1120, 340, rim=(255, 210, 140))
    return img


SHOTS = [shot1, shot2, shot3, shot4, shot5, shot6, shot7, shot8]


# ---------------------------------------------------------------- audio
NOTE = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def freq(name, octave):
    n = NOTE[name[0]] + (1 if "#" in name else 0)
    midi = 12 * (octave + 1) + n
    return 440.0 * 2 ** ((midi - 69) / 12)


def make_audio(path, dur=DUR + 0.6, sr=44100):
    """Original synth-pad score: slow chord pads + pentatonic plucks."""
    r = rng(99)
    t = np.arange(int(dur * sr)) / sr
    # 8 chords, one per shot: dreamy 80s New Age progression
    chords = [
        ["A3", "C4", "E4", "G4", "B4"],      # Am9
        ["F3", "A3", "C4", "E4", "G4"],      # Fmaj9
        ["C3", "E3", "G3", "B3", "D4"],      # Cmaj9
        ["G3", "B3", "D4", "F4", "A4"],      # G9
        ["E3", "G3", "B3", "D4", "F4"],      # Em9
        ["D3", "F3", "A3", "C4", "E4"],      # Dm9
        ["F3", "A3", "C4", "G4", "E4"],      # Fmaj7 add6
        ["A3", "C4", "E4", "B4", "G4"],      # Am9 return
    ]
    sig = np.zeros_like(t)
    seg = dur / len(chords)
    for ci, chord in enumerate(chords):
        lo, hi = ci * seg, (ci + 1) * seg
        m = (t >= lo) & (t < hi)
        tt = t[m] - lo
        env = np.minimum(1, tt / 2.5) * np.minimum(1, (seg - tt) / 3.0)
        env = np.clip(env, 0, 1) ** 1.5
        pad = np.zeros_like(tt)
        for note in chord:
            f = freq(note[:-1], int(note[-1]))
            pad += 0.22 * np.sin(2 * np.pi * f * tt)
            pad += 0.08 * np.sin(2 * np.pi * f * 2 * tt + 0.4)
        # slow shimmer tremolo
        pad *= 0.85 + 0.15 * np.sin(2 * np.pi * 0.11 * tt)
        sig[m] += pad * env
    # pentatonic plucks: A C D E G across octaves 5-6
    pent = ["A5", "C6", "D6", "E6", "G6", "A6", "G5", "E5"]
    pluck_times = np.arange(1.0, dur - 2, 1.5) + r.uniform(-0.3, 0.3, 40)[:len(np.arange(1.0, dur - 2, 1.5))]
    for pt in pluck_times:
        note = pent[int(r.integers(0, len(pent)))]
        f = freq(note[:-1], int(note[-1]))
        idx = (t >= pt) & (t < pt + 2.2)
        tt = t[idx] - pt
        env = np.exp(-tt * 2.2)
        sig[idx] += 0.16 * env * np.sin(2 * np.pi * f * tt)
        sig[idx] += 0.05 * env * np.sin(2 * np.pi * f * 2 * tt)
    # soft wind: filtered noise swell
    noise = r.standard_normal(len(t))
    k = np.ones(512) / 512
    noise = np.convolve(noise, k, mode="same")
    swell = 0.5 + 0.5 * np.sin(2 * np.pi * t / 15.0)
    sig += 0.05 * noise * swell
    # stereo: gentle width via delayed copy
    delay = int(0.012 * sr)
    left = sig.copy()
    right = np.concatenate([np.zeros(delay), sig[:-delay]])
    stereo = np.stack([left, right], axis=1)
    peak = np.max(np.abs(stereo))
    stereo = (stereo / peak * 0.85 * 32767).astype(np.int16)
    import wave
    with wave.open(path, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(stereo.tobytes())
    return path


# ---------------------------------------------------------------- build
def run(cmd, **kw):
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True, **kw)


def main():
    os.makedirs(os.path.join(HERE, "frames"), exist_ok=True)
    stills = []
    for i, fn in enumerate(SHOTS):
        img = fn()
        p = os.path.join(HERE, "frames", f"shot-{i}.png")
        img.save(p)
        stills.append(p)
        print(f"shot {i}: {p}", flush=True)

    # audio
    wav = os.path.join(HERE, "frames", "score.wav")
    make_audio(wav)

    # video: slow zoom per shot + crossfades
    inputs = []
    filters = []
    for i, p in enumerate(stills):
        inputs += ["-loop", "1", "-t", str(SHOT), "-i", p]
        filters.append(
            f"[{i}:v]zoompan=z='min(zoom+0.00045,1.12)':d={int(SHOT * FPS)}"
            f":s={W}x{H}:fps={FPS},format=yuv420p[v{i}]")
    chain = "[v0]"
    cur = "v0"
    for k in range(1, N_SHOTS):
        off = k * SHOT - k * FADE
        filters.append(f"[{cur}][v{k}]xfade=transition=fade:duration={FADE}"
                       f":offset={off:.3f}[x{k}]")
        cur = f"x{k}"
    filt = ";".join(filters)
    out = os.path.join(HERE, "video.mp4")
    run(["ffmpeg", "-v", "error", "-y", *inputs, "-i", wav,
         "-filter_complex", filt,
         "-map", f"[{cur}]", "-map", f"{N_SHOTS}:a",
         "-c:v", "libx264", "-preset", "medium", "-crf", "20",
         "-pix_fmt", "yuv420p", "-r", str(FPS),
         "-c:a", "aac", "-b:a", "160k", "-shortest", out])

    # sheet with the EXACT commands from the bounty rules
    os.chdir(HERE)
    d = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", "video.mp4"],
        capture_output=True, text=True, check=True).stdout.strip()
    for i in range(8):
        tt = subprocess.run(
            ["awk", "-v", f"i={i}", "-v", f"d={d}",
             "BEGIN { printf \"%.3f\", (i + 0.5) * d / 8 }"],
            capture_output=True, text=True, check=True).stdout.strip()
        run(["ffmpeg", "-v", "error", "-y", "-ss", tt, "-i", "video.mp4",
             "-frames:v", "1",
             "-vf", "scale=248:441:force_original_aspect_ratio=decrease,"
                    "pad=248:441:(ow-iw)/2:(oh-ih)/2:black",
             f"still-{i}.png"])
    run(["ffmpeg", "-v", "error", "-y", "-i", "still-%d.png",
         "-vf", "tile=4x2:padding=4:color=black",
         "-frames:v", "1", "-q:v", "3", "keyframes.jpg"])
    for i in range(8):
        os.remove(f"still-{i}.png")

    # verify
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "format=duration,size", "-show_entries", "stream=codec_type,codec_name,width,height",
         "-of", "json", "video.mp4"],
        capture_output=True, text=True, check=True).stdout
    print(probe)
    print("keyframes.jpg bytes:", os.path.getsize("keyframes.jpg"))
    print("video.mp4 bytes:", os.path.getsize("video.mp4"))
    print("DONE")


if __name__ == "__main__":
    main()
