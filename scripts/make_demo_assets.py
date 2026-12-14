#!/usr/bin/env python3
"""Draw the synthetic blanks and fictional logos used by the sample job and the tests.

No real product photos and no real business logos. Run from anywhere:

    python scripts/make_demo_assets.py

The mug job's hand-set body box is printed at the end. sample-job.json and the
tests use that same box: 360,240,900,1080 on samples/blank-mug.png.
"""
import os
import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, 'samples')
MUG_BODY = (360, 240, 900, 1080)  # keep in sync with sample-job.json and tests

def font(size, bold=True):
    names = (
        ('DejaVuSans-Bold.ttf', 'DejaVuSans.ttf'),
        ('arialbd.ttf', 'arial.ttf'),
        ('LiberationSans-Bold.ttf', 'LiberationSans-Regular.ttf'),
    )
    dirs = (
        '/usr/share/fonts/truetype/dejavu',
        '/usr/share/fonts/truetype/liberation',
        r'C:\Windows\Fonts',
        '/Library/Fonts',
    )
    want = 0 if bold else 1
    for d in dirs:
        for pair in names:
            p = os.path.join(d, pair[want])
            if os.path.exists(p):
                return ImageFont.truetype(p, size)
    return ImageFont.load_default()

def shade(mask, dark, light, shift=-0.18):
    m = np.asarray(mask).astype(np.float32) / 255.0
    h, w = m.shape
    xs = np.linspace(-1, 1, w)
    across = np.clip(0.28 + 0.72 * np.cos((xs - shift) * np.pi / 2.0), 0, 1)
    down = np.linspace(1.0, 0.78, h)[:, None]
    mix = across[None, :] * down
    rgb = np.array(dark, np.float32) + (np.array(light, np.float32) - np.array(dark, np.float32)) * mix[..., None]
    out = np.zeros((h, w, 4), np.float32)
    out[..., :3] = rgb
    out[..., 3] = m * 255.0
    return Image.fromarray(out.astype(np.uint8), 'RGBA')

def blank_canvas(w, h, color):
    arr = np.empty((h, w, 3), np.uint8)
    arr[:] = color
    return Image.fromarray(arr, 'RGB')

def paste_shaded(base, mask, dark, light, shift=-0.18):
    layer = shade(mask, dark, light, shift)
    base.paste(layer, (0, 0), layer)

def rounded_mask(size, box, radius):
    im = Image.new('L', size, 0)
    ImageDraw.Draw(im).rounded_rectangle(box, radius=radius, fill=255)
    return im

def ellipse_mask(size, box):
    im = Image.new('L', size, 0)
    ImageDraw.Draw(im).ellipse(box, fill=255)
    return im

def poly_mask(size, pts):
    im = Image.new('L', size, 0)
    ImageDraw.Draw(im).polygon(pts, fill=255)
    return im

def unite(*masks):
    acc = np.zeros_like(np.asarray(masks[0]))
    for m in masks:
        acc = np.maximum(acc, np.asarray(m))
    return Image.fromarray(acc)

def save_png(im, name):
    path = os.path.join(OUT, name)
    im.save(path, compress_level=6)
    return path

def draw_tracked(draw, text, fnt, xy, fill, tracking):
    x, y = xy
    for ch in text:
        draw.text((x, y), ch, font=fnt, fill=fill)
        x += draw.textlength(ch, font=fnt) + tracking
    return x

def text_width(draw, text, fnt, tracking):
    if not text:
        return 0
    return sum(draw.textlength(ch, font=fnt) for ch in text) + tracking * (len(text) - 1)

def make_tumbler():
    w, h = 1200, 1600
    bar = 72
    im = blank_canvas(w, h, (186, 178, 168))
    body = rounded_mask(im.size, (430, 210, 770, 1420), 170)
    paste_shaded(im, body, (78, 84, 94), (228, 232, 236), shift=-0.22)
    d = ImageDraw.Draw(im)
    d.arc((448, 230, 752, 360), 200, 340, fill=(250, 252, 255), width=10)
    d.rounded_rectangle((455, 248, 745, 300), radius=24, outline=(52, 56, 62), width=8)
    arr = np.asarray(im).copy()
    arr[:bar] = 0
    arr[-bar:] = 0
    save_png(Image.fromarray(arr, 'RGB'), 'blank-tumbler.png')

def make_stemless():
    # Stemless: a wide bowl on a short thick foot, no stem.
    w, h = 1200, 1500
    im = blank_canvas(w, h, (198, 206, 214))
    bowl = ellipse_mask(im.size, (220, 200, 980, 1080))
    foot = ellipse_mask(im.size, (340, 980, 860, 1160))
    paste_shaded(im, unite(bowl, foot), (136, 156, 172), (236, 242, 246), shift=-0.2)
    d = ImageDraw.Draw(im)
    d.arc((260, 240, 940, 560), 200, 340, fill=(255, 255, 255), width=8)
    d.arc((250, 220, 950, 480), 20, 160, fill=(70, 84, 98), width=14)
    save_png(im, 'blank-stemless.png')

def make_rocks():
    w, h = 1200, 1200
    im = blank_canvas(w, h, (196, 188, 176))
    glass = poly_mask(im.size, [(250, 260), (950, 260), (860, 980), (340, 980)])
    foot = ellipse_mask(im.size, (360, 930, 840, 1040))
    paste_shaded(im, unite(glass, foot), (112, 86, 64), (214, 196, 168), shift=-0.16)
    d = ImageDraw.Draw(im)
    d.line((270, 290, 930, 290), fill=(86, 64, 46), width=12)
    d.line((300, 330, 700, 360), fill=(245, 236, 220), width=8)
    save_png(im, 'blank-rocks.png')

def make_mug():
    # Pale mug on a near-white ground. Auto-detect still runs; the sample job
    # passes MUG_BODY by hand because pale products are the unreliable case.
    w, h = 1200, 1280
    im = blank_canvas(w, h, (247, 246, 244))
    x0, y0, x1, y1 = MUG_BODY
    body = rounded_mask(im.size, (x0, y0, x1, y1), 70)
    outer = ellipse_mask(im.size, (780, 400, 1140, 900))
    inner = ellipse_mask(im.size, (840, 470, 1080, 830))
    ring = np.clip(np.asarray(outer).astype(np.int16) - np.asarray(inner).astype(np.int16), 0, 255).astype(np.uint8)
    ring[:, :860] = 0
    handle = Image.fromarray(ring)
    paste_shaded(im, unite(body, handle), (176, 180, 188), (226, 228, 232), shift=-0.15)
    d = ImageDraw.Draw(im)
    d.arc((x0 + 30, y0 + 18, x1 - 30, y0 + 160), 200, 340, fill=(255, 255, 255), width=8)
    d.rounded_rectangle((x0 + 18, y0 + 8, x1 - 18, y0 + 36), radius=16, outline=(150, 154, 162), width=8)
    save_png(im, 'blank-mug.png')

def make_wordmark():
    w, h = 1800, 160
    im = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    fnt = font(54, bold=True)
    text = 'KOI & CO. DEMO'
    tracking = 16
    tw = text_width(d, text, fnt, tracking)
    x = (w - tw) / 2
    y = 36
    draw_tracked(d, text, fnt, (x, y), (28, 32, 38, 255), tracking)
    d.line((x, 118, x + tw, 118), fill=(28, 32, 38, 255), width=4)
    im.save(os.path.join(OUT, 'logo-wide-thin.png'))

def make_north_pier():
    w, h = 1200, 400
    im = Image.new('RGB', (w, h), (180, 180, 180))
    d = ImageDraw.Draw(im)
    ink = (32, 40, 52)
    # Stay off the outer rows and columns so background keying sees a flat grey edge.
    d.rectangle((70, 250, 150, 330), fill=ink)
    d.rectangle((150, 270, 520, 300), fill=ink)
    d.rectangle((200, 230, 230, 270), fill=ink)
    d.rectangle((280, 210, 310, 270), fill=ink)
    d.arc((520, 250, 760, 340), 200, 20, fill=ink, width=8)
    title = font(64, bold=True)
    sub = font(28, bold=False)
    d.text((80, 70), 'NORTH PIER COFFEE', font=title, fill=ink)
    d.text((80, 150), '(fictional)', font=sub, fill=(70, 74, 82))
    im.save(os.path.join(OUT, 'logo-north-pier.jpg'), quality=95)

def make_koi(path, size, subtitle):
    w, h = size
    im = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    # Simple fish shape. Not a real shop mark.
    d.polygon([(70, 160), (24, 100), (24, 220)], fill=(176, 78, 36, 255))
    d.ellipse((60, 70, 300, 250), fill=(176, 78, 36, 255))
    d.ellipse((210, 120, 250, 160), fill=(255, 244, 230, 255))
    d.ellipse((226, 134, 242, 150), fill=(30, 30, 30, 255))
    fnt = font(72 if w > 700 else 36, bold=True)
    small = font(36 if w > 700 else 18, bold=False)
    d.text((320, 90), 'Koi & Co.', font=fnt, fill=(24, 28, 34, 255))
    d.text((320, 190), subtitle, font=small, fill=(90, 70, 50, 255))
    im.save(path)

def make_tiny():
    # 122 px wide on purpose: logoswap should warn that it needs an upscale.
    im = Image.new('RGBA', (122, 56), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((1, 1, 120, 54), radius=4, outline=(20, 24, 32, 255), width=3)
    d.text((8, 8), 'PIER', font=font(28, bold=True), fill=(20, 24, 32, 255))
    im.save(os.path.join(OUT, 'logo-tiny.webp'), 'WEBP', quality=28, lossless=False)

def main():
    os.makedirs(OUT, exist_ok=True)
    make_tumbler()
    make_stemless()
    make_rocks()
    make_mug()
    make_wordmark()
    make_north_pier()
    make_koi(os.path.join(OUT, 'logo-koi.png'), (960, 320), 'Demo')
    make_koi(os.path.join(OUT, 'logo-mug.webp'), (980, 340), 'Demo')
    # webp from make_koi uses PNG-style save via extension only if PIL infers it.
    # Re-save explicitly so the mug logo is a real WebP with alpha.
    mug = Image.open(os.path.join(OUT, 'logo-mug.webp')).convert('RGBA')
    mug.save(os.path.join(OUT, 'logo-mug.webp'), 'WEBP', lossless=True)
    make_tiny()
    print('wrote', OUT)
    print('mug body (x0,y0,x1,y1): %d,%d,%d,%d' % MUG_BODY)

if __name__ == '__main__':
    main()
