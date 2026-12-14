#!/usr/bin/env python3
"""kstudio: one-command studio jobs for a small shop (KoiKit).

Subcommands (each is one command; most take a folder or a job file so N variants run at once):
  lint      check caption/listing text for UK spellings and banned words BEFORE rendering
  calibrate measure a blank product photo once and save it in blanks.json
  logoswap  put a logo on a product blank (print / etch / frost / burn), batch-capable
  frame     put a finished photo on a 4:5 (or any) canvas with a label and tag
  sheet     contact sheet of a folder
  promo     short promo video from stills with ffmpeg (Ken Burns, captions, music)
  check     local QA: size, blank/black, softness, logo placement, text (OCR), video black/freeze
  render    GPU jobs: reads a manifest, writes ONE PowerShell file to run on the studio PC
  run       job file -> lint + logoswap + frame + check + sheet + REPORT.md (no GPU)

Pure Python 3 with Pillow, numpy, opencv. promo/check(video) also need ffmpeg/ffprobe on PATH.

Windows paths (scripts folder, lock file, Python, ComfyUI) come from CLI flags, manifest
keys, or environment variables. Defaults are relative: .\\scripts, .\\outputs\\RENDERING.lock,
python, .\\ComfyUI.
"""
import argparse, difflib, glob, json, math, os, re, shutil, subprocess, sys, tempfile
import numpy as np, cv2
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))

def studio_default(env_name, fallback):
    v = os.environ.get(env_name)
    return v if v else fallback

def studio_paths():
    """Neutral defaults. A manifest key or a render CLI flag overrides the environment."""
    return dict(
        scripts=studio_default('KSTUDIO_SCRIPTS', r'.\scripts'),
        lock=studio_default('KSTUDIO_LOCK', r'.\outputs\RENDERING.lock'),
        python=studio_default('KSTUDIO_PYTHON', 'python'),
        comfy=studio_default('KSTUDIO_COMFY', r'.\ComfyUI'),
    )
IMG_EXT = ('.png', '.jpg', '.jpeg', '.webp')
VID_EXT = ('.mp4', '.mov', '.webm', '.mkv')

# ---------------------------------------------------------------- small helpers
def log(*a): print(*a, flush=True)
def load_json(p, default=None):
    if p and os.path.exists(p):
        with open(p, encoding='utf-8') as f: return json.load(f)
    return default
def save_json(p, obj):
    os.makedirs(os.path.dirname(os.path.abspath(p)), exist_ok=True)
    with open(p, 'w', encoding='utf-8') as f: json.dump(obj, f, indent=2, ensure_ascii=False)
def slug(s): return re.sub(r'[^a-z0-9]+', '-', s.lower()).strip('-') or 'x'
def parse_wh(s):
    m = re.match(r'^(\d+)\s*[x,]\s*(\d+)$', s.strip())
    if not m: raise SystemExit('bad size %r (use WxH)' % s)
    return int(m.group(1)), int(m.group(2))
def parse_ratio(s):
    a, b = re.split(r'[:/]', s); return float(a) / float(b)
def list_files(path, exts):
    if os.path.isdir(path): return sorted(f for f in glob.glob(os.path.join(path, '*')) if f.lower().endswith(exts))
    g = sorted(glob.glob(path)); return [f for f in g if f.lower().endswith(exts)] or ([path] if os.path.exists(path) else [])
def find_font(size):
    for p in ('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf', 'C:/Windows/Fonts/arialbd.ttf', 'C:/Windows/Fonts/arial.ttf',
              '/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf'):
        if os.path.exists(p): return ImageFont.truetype(p, size)
    try: return ImageFont.load_default(size)
    except Exception: return ImageFont.load_default()
def font_path():
    for p in ('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf', 'C:/Windows/Fonts/arialbd.ttf', '/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf'):
        if os.path.exists(p): return p
    return None
def _ff_path(p):
    return p.replace('\\', '/').replace(':', '\\:').replace("'", r"\'")
def _text_width(font, s):
    if not s: return 0.0
    if hasattr(font, 'getlength'): return float(font.getlength(s))
    return float(font.getbbox(s)[2])
def _wrap_caption(text, font, max_w, break_words=False):
    """Word-wrap onto lines of at most max_w. Returns None if a word itself is wider, unless break_words."""
    words = text.split()
    if not words: return []
    lines, cur = [], ''
    def flush():
        nonlocal cur
        if cur: lines.append(cur); cur = ''
    for w in words:
        if _text_width(font, w) > max_w:
            if not break_words: return None
            flush(); buf = ''
            for ch in w:
                if buf and _text_width(font, buf + ch) > max_w:
                    lines.append(buf); buf = ch
                else: buf += ch
            cur = buf
            continue
        nxt = w if not cur else cur + ' ' + w
        if _text_width(font, nxt) <= max_w: cur = nxt
        else: flush(); cur = w
    flush()
    return lines
def layout_caption(text, W, H, fontfile):
    """Wrap the caption and shrink the font until the box sits inside the frame with a margin.
    Returns (fontsize, lines, boxborder, y) where y is the top of the first line, or None."""
    if not (text or '').split() or W < 16 or H < 16: return None
    margin = max(12, int(round(min(W, H) * 0.03)))
    boxborder = 14
    max_w = W - 2 * margin - 2 * boxborder - 2  # 2px spare: ffmpeg measures about 1px wider than Pillow
    if max_w < 8:
        margin, boxborder = 4, 4
        max_w = max(8, W - 2 * margin - 2 * boxborder - 2)
    fs = max(8, int(H * 0.04))
    while fs >= 8:
        font = ImageFont.truetype(fontfile, fs) if fontfile else find_font(fs)
        lines = _wrap_caption(text, font, max_w, break_words=(fs == 8))
        if not lines:
            fs -= 1; continue
        try: ascent, descent = font.getmetrics()
        except Exception: ascent, descent = fs, max(1, fs // 5)
        stride = max(1, ascent + descent)
        block_below = len(lines) * stride
        if block_below <= H - 2 * margin - 2 * boxborder:
            y_pref = int(round(H * 0.84))
            y_min = margin + boxborder
            y_max = H - margin - boxborder - block_below
            if y_max < y_min:
                fs -= 1; continue
            return fs, lines, boxborder, min(max(y_pref, y_min), y_max)
        fs -= 1
    return None

# ---------------------------------------------------------------- lint
def cmd_lint(a):
    rules = load_json(a.rules or os.path.join(HERE, 'lint-rules.json'), {})
    texts = []
    if a.text: texts.append(('--text', a.text))
    for f in (a.files or []):
        with open(f, encoding='utf-8', errors='replace') as fh: texts.append((f, fh.read()))
    res = lint_texts(texts, rules)
    for r in res: log(('FAIL ' if r['level'] == 'FAIL' else 'WARN ') + '%s: "%s" -> %s' % (r['src'], r['hit'], r['fix']))
    n_fail = sum(1 for r in res if r['level'] == 'FAIL')
    log('lint: %d fail, %d warn' % (n_fail, len(res) - n_fail))
    return 1 if n_fail else 0

def lint_texts(texts, rules):
    out = []
    for src, t in texts:
        low = t.lower()
        for bad, good in (rules.get('uk_to_us') or {}).items():
            for m in re.finditer(r'\b' + re.escape(bad) + r'\b', low):
                out.append(dict(src=src, level='FAIL', hit=t[m.start():m.end()], fix=good))
        for bad in rules.get('banned_fail', []):
            if re.search(r'\b' + re.escape(bad.lower()) + r'\b', low): out.append(dict(src=src, level='FAIL', hit=bad, fix='remove (on the banned list)'))
        for bad in rules.get('banned_warn', []):
            if re.search(r'\b' + re.escape(bad.lower()) + r'\b', low): out.append(dict(src=src, level='WARN', hit=bad, fix='check the brief allows it'))
    return out

# ---------------------------------------------------------------- logo + blank handling
def clean_logo(im, notes):
    """RGBA logo. If it has no transparency, key out the border colour. Crop to ink."""
    im = im.convert('RGBA'); a = np.asarray(im).astype(np.float32)
    if a[..., 3].min() > 250:
        border = np.concatenate([a[0, :, :3], a[-1, :, :3], a[:, 0, :3], a[:, -1, :3]])
        bg = np.median(border, 0); d = np.abs(a[..., :3] - bg).max(2)
        alpha = np.clip((d - 18) / 30.0, 0, 1) * 255
        a[..., 3] = alpha; notes.append('keyed_background(%s)' % ','.join(str(int(v)) for v in bg))
    ys, xs = np.where(a[..., 3] > 8)
    if len(xs) == 0: raise SystemExit('logo has no visible ink after cleanup')
    a = a[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    return Image.fromarray(a.astype(np.uint8), 'RGBA')

def trim_bars(rgb):
    """black letterbox bars (common on AI renders) would fool the background estimate: find the inner box."""
    g = rgb.astype(np.float32).mean(2); H, W = g.shape
    def dark(a): return (a.mean(1) < 16) & (a.std(1) < 4)
    r = dark(g); t = 0
    while t < H - 1 and r[t]: t += 1
    b = H
    while b > t + 1 and r[b - 1]: b -= 1
    c = dark(g.T); l = 0
    while l < W - 1 and c[l]: l += 1
    rr = W
    while rr > l + 1 and c[rr - 1]: rr -= 1
    return l, t, rr, b

def find_body(rgb, thr=14):
    """product bbox + full-size mask, ignoring black bars. Returns (bbox, mask, warnings)."""
    l, t, rr, b = trim_bars(rgb)
    bb, m, w = _find_body_core(rgb[t:b, l:rr], thr)
    full = np.zeros(rgb.shape[:2], np.uint8); full[t:b, l:rr] = m
    if (l, t, rr, b) != (0, 0, rgb.shape[1], rgb.shape[0]): w = w + ['trimmed_black_bars(%d,%d,%d,%d)' % (l, t, rr, b)]
    return (bb[0] + l, bb[1] + t, bb[2] + l, bb[3] + t), full, w

def _find_body_core(rgb, thr=14):
    a = rgb.astype(np.float32); H, W = a.shape[:2]
    border = np.concatenate([a[:6].reshape(-1, 3), a[-6:].reshape(-1, 3), a[:, :6].reshape(-1, 3), a[:, -6:].reshape(-1, 3)])
    bg = np.median(border, 0); d = np.abs(a - bg).max(2); d = cv2.GaussianBlur(d, (0, 0), 1.5)
    m = (d > thr).astype(np.uint8); m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    n, lab, st, _ = cv2.connectedComponentsWithStats(m, 8)
    warns = []
    if n < 2: raise SystemExit('could not find a product on this blank (flat image?). Pass --body x0,y0,x1,y1.')
    i = 1 + int(np.argmax(st[1:, 4])); mask = (lab == i).astype(np.uint8)
    ff = mask.copy(); mm = np.zeros((H + 2, W + 2), np.uint8); cv2.floodFill(ff, mm, (0, 0), 2); mask = ((ff != 2) | (mask > 0)).astype(np.uint8)
    ys, xs = np.where(mask); bbox = (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)
    frac = mask.sum() / float(H * W)
    if frac < 0.03 or frac > 0.9: warns.append('body_mask_suspicious(area=%.2f): white-on-white? set --body by hand' % frac)
    return bbox, mask, warns

def row_width(mask, bbox, y):
    row = np.where(mask[int(y)] > 0)[0]
    return (int(row.min()), int(row.max()) + 1) if len(row) else (bbox[0], bbox[2])

def get_blank(path, registry, name=None, body=None):
    """returns rgb uint8, body bbox, mask or None, warnings"""
    rgb = np.asarray(Image.open(path).convert('RGB'))
    reg = (registry or {}).get(name or os.path.basename(path)) or (registry or {}).get(os.path.basename(path))
    if body: return rgb, tuple(body), None, ['body_set_by_hand']
    if reg and reg.get('body'): return rgb, tuple(reg['body']), None, ['body_from_registry']
    bbox, mask, w = find_body(rgb); return rgb, bbox, mask, w

FINISH = {  # tuned by eye on the Dec 13 tiles only: re-tune per product
    'print': dict(mode='multiply', alpha=0.95),
    'etch':  dict(mode='flat', color=(205, 212, 222), alpha=0.88, shade=0.30, groove=0.35),
    'frost': dict(mode='flat', color=(221, 229, 238), alpha=0.82, shade=0.25, groove=0.45),
    'burn':  dict(mode='multiply_flat', color=(58, 36, 20), alpha=0.85),
}

def warp_logo(logo, shape, cx, cy, target_w, flat_w, R, sag, ss=2):
    """Cylinder warp of the logo into a full-size RGBA float image (premultiplied)."""
    H, W = shape[:2]; lw, lh = logo.size
    th = target_w * lh / lw; fh = flat_w * lh / lw
    src = np.asarray(logo.resize((max(2, int(flat_w * ss)), max(2, int(fh * ss))), Image.LANCZOS)).astype(np.float32) / 255
    src[..., :3] *= src[..., 3:4]
    x0 = int(max(0, cx - target_w / 2 - 12)); x1 = int(min(W, cx + target_w / 2 + 12))
    y0 = int(max(0, cy - th / 2 - sag - 12)); y1 = int(min(H, cy + th / 2 + sag + 12))
    xs = (np.arange((x1 - x0) * ss) + 0.5) / ss + x0; ys = (np.arange((y1 - y0) * ss) + 0.5) / ss + y0
    gx, gy = np.meshgrid(xs, ys)
    if R > 0:
        theta = np.arcsin(np.clip((gx - cx) / R, -0.999, 0.999)); u = R * theta; v = (gy - cy) + sag * (1 - np.cos(theta))
    else:
        u = gx - cx; v = gy - cy
    mx = ((u + flat_w / 2) / flat_w * src.shape[1]).astype(np.float32); my = ((v + fh / 2) / fh * src.shape[0]).astype(np.float32)
    w_ = cv2.remap(src, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    w_ = cv2.resize(w_, (x1 - x0, y1 - y0), interpolation=cv2.INTER_AREA)
    full = np.zeros((H, W, 4), np.float32); full[y0:y1, x0:x1] = w_
    return full

def apply_finish(base, warp, finish, sigma=0.6):
    f = FINISH[finish]; b = base.astype(np.float32) / 255
    al = cv2.GaussianBlur(warp[..., 3], (0, 0), sigma)[..., None] * f['alpha']
    ink = np.where(warp[..., 3:4] > 1e-4, warp[..., :3] / np.maximum(warp[..., 3:4], 1e-4), 0)
    if f['mode'] == 'multiply':
        out = b * (1 - al) + (b * (0.08 + 0.92 * ink)) * al
    elif f['mode'] == 'multiply_flat':
        out = b * (1 - al) + (b * (np.array(f['color']) / 255.0)) * al
    else:
        lum = cv2.GaussianBlur(b.mean(2), (0, 0), 25); lum = lum / max(float(np.percentile(lum, 95)), 1e-3)
        col = (np.array(f['color']) / 255.0)[None, None] * (1 - f['shade'] + f['shade'] * np.clip(lum, 0.3, 1.1))[..., None]
        out = b
        if f.get('groove'):
            sh = np.roll(np.roll(al, 1, 0), 1, 1); out = out * (1 - sh * f['groove'] * 0.6)
        out = out * (1 - al) + col * al
    return np.clip(out * 255, 0, 255).astype(np.uint8)

def do_logoswap(blank_path, logo_path, preset, out_path, registry=None, blank_name=None, body=None, logo_w=None, finish=None, off=(0, 0)):
    notes = []
    rgb, bb, mask, w = get_blank(blank_path, registry, blank_name, body); notes += w
    logo = clean_logo(Image.open(logo_path), notes)
    p = dict(preset)
    if logo_w: p['logo_w'] = logo_w
    if finish: p['finish'] = finish
    x0, y0, x1, y1 = bb; bh = y1 - y0
    cy = y0 + p.get('cy', 0.5) * bh
    if mask is not None: lx0, lx1 = row_width(mask, bb, min(max(cy, y0), y1 - 1))
    else: lx0, lx1 = x0, x1
    vis_w = lx1 - lx0; cx = (lx0 + lx1) / 2 + off[0] * vis_w; cy += off[1] * bh
    target_w = vis_w * p['logo_w']
    lw, lh = logo.size
    if target_w * lh / lw > bh * p.get('max_h', 0.5):
        target_w = bh * p.get('max_h', 0.5) * lw / lh; notes.append('shrunk_to_max_h')
    R = (vis_w / 2) if p.get('curve', 0) > 0 else 0
    flat_w = target_w
    if R and target_w < 2 * R * 0.98: flat_w = 2 * R * math.asin(min(0.999, target_w / (2 * R)))
    sag = p.get('curve', 0) * (vis_w / 2) * 0.10
    warp = warp_logo(logo, rgb.shape, cx, cy, target_w, flat_w, R, sag)
    out = apply_finish(rgb, warp, p['finish'])
    scale_up = target_w / lw
    if scale_up > 1.6: notes.append('logo_soft: needs %.1fx upscale (run Real-ESRGAN x4 first)' % scale_up)
    ys, xs = np.where(warp[..., 3] > 0.05)
    ink_on = None
    if mask is not None:
        ink = warp[..., 3] > 0.3
        hull = np.zeros(mask.shape, np.uint8); cs, _ = cv2.findContours((mask > 0).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if cs: cv2.fillPoly(hull, [cv2.convexHull(np.vstack(cs))], 1)  # clear glass: only the outline is 'product', so test against the filled hull
        ink_on = round(float((hull > 0)[ink].mean()), 3) if ink.any() else None
    placed = (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1) if len(xs) else None
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    Image.fromarray(out).save(out_path)
    return dict(out=out_path, blank=blank_path, logo=logo_path, preset=p, body=list(bb), placed_bbox=list(placed) if placed else None,
                placed_w_frac_of_body=round((placed[2] - placed[0]) / float(vis_w), 3) if placed else None,
                centre_offset_px=[round(((placed[0] + placed[2]) / 2 - (lx0 + lx1) / 2), 1), round(((placed[1] + placed[3]) / 2 - cy), 1)] if placed else None,
                logo_native_w=lw, scale_up=round(scale_up, 2), ink_on_product_frac=ink_on, notes=notes)

def cmd_calibrate(a):
    reg = load_json(a.registry, {})
    for f in list_files(a.blank, IMG_EXT):
        rgb = np.asarray(Image.open(f).convert('RGB'))
        if a.body: bb = tuple(int(v) for v in a.body.split(',')); warns = ['body_set_by_hand']
        else: bb, _, warns = find_body(rgb)
        name = a.name if (a.name and not os.path.isdir(a.blank)) else os.path.basename(f)
        reg[name] = dict(path=os.path.abspath(f), body=list(bb), size=[rgb.shape[1], rgb.shape[0]], kind=a.kind or '', notes=warns)
        log('calibrated', name, 'body', bb, warns)
    save_json(a.registry, reg); return 0

def load_presets(p=None): return load_json(p or os.path.join(HERE, 'presets.json'), {})

def cmd_logoswap(a):
    presets = load_presets(a.presets); registry = load_json(a.registry, {})
    if a.preset not in presets: raise SystemExit('unknown preset %r. Have: %s' % (a.preset, ', '.join(sorted(k for k in presets if not k.startswith('_')))))
    blanks = list_files(a.blank, IMG_EXT); logos = list_files(a.logo, IMG_EXT)
    if not blanks or not logos: raise SystemExit('no blank or logo files found')
    os.makedirs(a.out, exist_ok=True); results = []
    body = [int(v) for v in a.body.split(',')] if a.body else None
    for b in blanks:
        for l in logos:
            name = '%s__%s__%s.png' % (slug(os.path.splitext(os.path.basename(l))[0]), slug(os.path.splitext(os.path.basename(b))[0]), a.preset)
            r = do_logoswap(b, l, presets[a.preset], os.path.join(a.out, name), registry, os.path.basename(b), body, a.logo_w, a.finish, (a.dx, a.dy))
            results.append(r); log('ok', name, 'w_frac', r['placed_w_frac_of_body'], r['notes'])
    save_json(os.path.join(a.out, 'swap-manifest.json'), results); log('wrote', len(results), 'files + swap-manifest.json'); return 0

# ---------------------------------------------------------------- frame + sheet
def frame_image(path, out, size=(1600, 2000), bg=(20, 17, 12), label=None, tag=None, margin=0.07):
    W, H = size; im = Image.open(path).convert('RGB')
    l, t, r_, b_ = trim_bars(np.asarray(im))
    if (l, t, r_, b_) != (0, 0, im.width, im.height): im = im.crop((l, t, r_, b_))  # drop black letterbox bars
    canvas = Image.new('RGB', (W, H), bg)
    box_w = int(W * (1 - 2 * margin)); box_h = int(H * 0.76); s = min(box_w / im.width, box_h / im.height)
    im2 = im.resize((int(im.width * s), int(im.height * s)), Image.LANCZOS)
    top = int(H * 0.06); canvas.paste(im2, ((W - im2.width) // 2, top))
    d = ImageDraw.Draw(canvas); y = top + im2.height + int(H * 0.035)
    if label:
        f = find_font(int(W * 0.035)); tw = d.textlength(label, font=f); d.text(((W - tw) / 2, y), label, fill=(241, 237, 228), font=f); y += int(W * 0.06)
    if tag:
        f = find_font(int(W * 0.022)); tw = d.textlength(tag, font=f); d.text(((W - tw) / 2, y), tag, fill=(220, 190, 123), font=f)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True); canvas.save(out); return out

def cmd_frame(a):
    bg = tuple(int(v) for v in a.bg.split(','))
    for f in list_files(a.input, IMG_EXT):
        o = os.path.join(a.out, os.path.splitext(os.path.basename(f))[0] + '-framed.png')
        frame_image(f, o, parse_wh(a.size), bg, a.label, a.tag); log('framed', o)
    return 0

def make_sheet(files, out, cols=4, thumb=(400, 500), labels=True):
    tw, th = thumb; rows = math.ceil(len(files) / cols); pad = 8; lab_h = 22 if labels else 0
    sheet = Image.new('RGB', (cols * (tw + pad) + pad, rows * (th + lab_h + pad) + pad), (30, 30, 30)); d = ImageDraw.Draw(sheet); f = find_font(13)
    for i, p in enumerate(files):
        im = Image.open(p).convert('RGB'); im.thumbnail((tw, th), Image.LANCZOS)
        x = pad + (i % cols) * (tw + pad); y = pad + (i // cols) * (th + lab_h + pad)
        sheet.paste(im, (x + (tw - im.width) // 2, y + (th - im.height) // 2))
        if labels: d.text((x, y + th + 3), os.path.basename(p)[:int(tw / 7.5)], fill=(220, 220, 220), font=f)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    if out.lower().endswith(('.jpg', '.jpeg')): sheet.save(out, quality=88)
    else: sheet.save(out)
    return out

def cmd_sheet(a):
    files = list_files(a.input, IMG_EXT)
    if not files: raise SystemExit('no images')
    make_sheet(files, a.out, a.cols, parse_wh(a.thumb), not a.no_labels); log('sheet', a.out, len(files), 'images'); return 0

# ---------------------------------------------------------------- promo (ffmpeg)
RATIOS = {'reel': (720, 1280), 'wide': (1280, 720), 'square': (1080, 1080), 'gig-video': (1280, 720)}
PAD_MARGIN = 0.04  # pad/none: gap on every side of the fitted image, as a fraction of the frame (so a zoom up to ~1.08 cuts nothing)

def _img_size(path):
    with Image.open(path) as im: return im.size

def promo_cmd(stills, out, ratio='reel', seconds=4.0, fade=0.4, caption=None, music=None, fps=30, fit='crop', zoom=1.18, pad_color=None):
    """fit: crop (fill the frame, centre-crop, Ken Burns zoom) | pad (whole image visible, padded with a blurred copy or --pad-color)
    | none (same framing as pad, no zoom). In pad/none the zoom is capped so the image edges are never cut."""
    W, H = RATIOS[ratio]; n = len(stills); per = seconds / n if n > 1 else seconds
    seg = per + (fade if n > 1 else 0); inputs = []; parts = []; notes = []
    for i, s in enumerate(stills):
        inputs += ['-i', s]; frames = max(2, int(seg * fps))
        if fit == 'crop':
            z = max(1.0, zoom)
            step = (z - 1.0) / (frames - 1) if z > 1.0 else 0.0
            zt = "1" if z <= 1.0 else "min(zoom+%.6f,%s)" % (max(step, 0.0012) if abs(z - 1.18) < 1e-9 else step, ('%.4f' % z))
            if z > 1.0 and abs(z - 1.18) < 1e-9: zt = "min(zoom+0.0012,1.18)"
            parts.append("[%d:v]scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,setsar=1,zoompan=z='%s':d=%d:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=%dx%d:fps=%d,format=yuv420p[v%d]" % (i, W * 2, H * 2, W * 2, H * 2, zt, frames, W, H, fps, i))
            continue
        # pad / none: fit the whole image inside the frame with a margin, then pad
        iw, ih = _img_size(s)
        m = PAD_MARGIN
        bw, bh = W * (1 - 2 * m), H * (1 - 2 * m)
        k = min(bw / iw, bh / ih); fw, fh = iw * k, ih * k
        safe = min(W / fw, H / fh) * 0.995  # largest zoom that still shows the whole image
        z = 1.0 if fit == 'none' else max(1.0, zoom)
        if z > safe:
            notes.append('%s: zoom %.2f capped to %.3f so the image edges stay visible' % (os.path.basename(s), z, safe)); z = safe
        W2, H2 = W * 2, H * 2
        fw2, fh2 = int(round(fw * 2)) // 2 * 2, int(round(fh * 2)) // 2 * 2
        if pad_color:
            bg = "color=c=%s:s=%dx%d:r=%d[bg%d]" % (pad_color, W2, H2, fps, i)
            pre = "[%d:v]scale=%d:%d,setsar=1[fg%d];%s;" % (i, fw2, fh2, i, bg)
        else:
            pre = "[%d:v]split[a%d][b%d];[a%d]scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,boxblur=24:2,setsar=1[bg%d];[b%d]scale=%d:%d,setsar=1[fg%d];" % (i, i, i, i, W2, H2, W2, H2, i, i, fw2, fh2, i)
        if fit == 'none':
            # static, unless there is spare room inside the margin: then a slow pan that stays within the padding
            room_x = (W / z - fw) / 2.0; room_y = (H / z - fh) / 2.0
            if room_x > 6:
                px = min(room_x * 0.8, 40) * 2
                xx = "(iw-iw/zoom)/2+(on/%d)*%.2f-%.2f" % (frames - 1, px, px / 2); yy = "(ih-ih/zoom)/2"
            elif room_y > 6:
                py = min(room_y * 0.8, 40) * 2
                xx = "(iw-iw/zoom)/2"; yy = "(ih-ih/zoom)/2+(on/%d)*%.2f-%.2f" % (frames - 1, py, py / 2)
            else:
                xx = "(iw-iw/zoom)/2"; yy = "(ih-ih/zoom)/2"
            zp = "zoompan=z='%.4f':d=%d:x='%s':y='%s':s=%dx%d:fps=%d" % (z, frames, xx, yy, W, H, fps)
        else:
            step = (z - 1.0) / (frames - 1) if z > 1.0 else 0.0
            zt = "1" if z <= 1.0 else "min(zoom+%.6f,%.4f)" % (step, z)
            zp = "zoompan=z='%s':d=%d:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=%dx%d:fps=%d" % (zt, frames, W, H, fps)
        parts.append(pre + "[bg%d][fg%d]overlay=(W-w)/2:(H-h)/2,%s,format=yuv420p[v%d]" % (i, i, zp, i))
    last = 'v0'
    for i in range(1, n):
        parts.append('[%s][v%d]xfade=transition=fade:duration=%.2f:offset=%.2f[x%d]' % (last, i, fade, i * per, i)); last = 'x%d' % i
    cap_file = None
    if caption:
        fp = font_path(); lay = layout_caption(caption, W, H, fp)
        if lay:
            fs, lines, border, y = lay
            fd, cap_file = tempfile.mkstemp(prefix='koikit-cap-', suffix='.txt'); os.close(fd)
            with open(cap_file, 'w', encoding='utf-8') as fh: fh.write('\n'.join(lines) + '\n')
            ff = ("fontfile='%s':" % _ff_path(fp)) if fp else ''
            parts.append("[%s]drawtext=%stextfile='%s':expansion=none:text_align=center:fontcolor=white:fontsize=%d:box=1:boxcolor=black@0.55:boxborderw=%d:x=(w-text_w)/2:y=%d[vout]" % (last, ff, _ff_path(cap_file), fs, border, y)); last = 'vout'
    cmd = ['ffmpeg', '-y', '-hide_banner', '-loglevel', 'error'] + inputs
    if music: cmd += ['-i', music]
    cmd += ['-filter_complex', ';'.join(parts), '-map', '[%s]' % last]
    if music: cmd += ['-map', '%d:a' % n, '-af', 'afade=t=out:st=%.2f:d=0.8' % max(0, seconds - 0.8), '-shortest', '-c:a', 'aac']
    cmd += ['-t', '%.2f' % seconds, '-r', str(fps), '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-movflags', '+faststart', out]
    return cmd, notes, cap_file

def cmd_promo(a):
    stills = []
    for s in a.stills: stills += list_files(s, IMG_EXT)
    if not stills: raise SystemExit('no stills')
    if a.engine == 'wan':
        log('Wan engine: add a "wan" block to the render manifest. It calls generate_video.ps1 from the scripts folder (manifest scripts_dir, or KSTUDIO_SCRIPTS, default .\\scripts).'); return 2
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    if a.zoom <= 0: raise SystemExit('--zoom must be > 0 (1.0 = no zoom)')
    cmd, notes, cap_file = promo_cmd(stills, a.out, a.ratio, a.seconds, a.fade, a.caption, a.music, fit=a.fit, zoom=a.zoom, pad_color=a.pad_color)
    try:
        for nt in notes: log('note:', nt)
        if a.dry_run: log(' '.join('"%s"' % c if ' ' in c else c for c in cmd)); return 0
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode: log(r.stderr[-1500:]); return 1
        log('wrote', a.out); return 0
    finally:
        if cap_file and not a.dry_run:
            try: os.remove(cap_file)
            except OSError: pass

# ---------------------------------------------------------------- check
def ocr_text(path):
    """returns (engine, text) or (None, reason). Tries tesseract, rapidocr, Windows built-in OCR."""
    if shutil.which('tesseract'):
        r = subprocess.run(['tesseract', path, '-', '--psm', '6'], capture_output=True, text=True)
        if r.returncode == 0: return 'tesseract', r.stdout
    try:
        from rapidocr_onnxruntime import RapidOCR  # type: ignore
        res, _ = RapidOCR()(path); return 'rapidocr', ' '.join(x[1] for x in (res or []))
    except Exception: pass
    ps = os.path.join(HERE, 'ocr-windows.ps1')
    if os.name == 'nt' and os.path.exists(ps):
        r = subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', ps, '-Path', os.path.abspath(path)], capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip(): return 'windows-ocr', r.stdout
    return None, 'no OCR engine found (tesseract, rapidocr_onnxruntime or Windows OCR)'

def norm_txt(s): return re.sub(r'[^A-Z0-9]', '', s.upper())

def template_match(im, logo_path):
    g = cv2.Canny(np.asarray(im.convert('L')), 60, 160); H, W = g.shape
    lg = clean_logo(Image.open(logo_path), []); a = np.asarray(lg)[..., 3]; best = (-1.0, 0, 0.0)
    for frac in np.geomspace(0.15, 0.9, 12):
        tw = int(W * frac); th = int(tw * lg.height / lg.width)
        if th < 12 or th >= H or tw >= W: continue
        t = cv2.Canny(cv2.resize(a, (tw, th), interpolation=cv2.INTER_AREA), 60, 160)
        if t.sum() == 0: continue
        r = cv2.matchTemplate(g, t, cv2.TM_CCOEFF_NORMED); _, mx, _, ml = cv2.minMaxLoc(r)
        if mx > best[0]: best = (float(mx), int(ml[0]), float(frac))
    return best

def check_image(path, o):
    res = []; im = Image.open(path).convert('RGB'); W, H = im.size
    def add(name, status, msg): res.append(dict(check=name, status=status, msg=msg))
    if o.get('min_size'):
        mw, mh = o['min_size']; add('size', 'PASS' if (W >= mw and H >= mh) else 'FAIL', '%dx%d (min %dx%d)' % (W, H, mw, mh))
    if o.get('exact_size'):
        ew, eh = o['exact_size']; add('exact_size', 'PASS' if (W, H) == (ew, eh) else 'FAIL', '%dx%d (want %dx%d)' % (W, H, ew, eh))
    if o.get('ratio'):
        r = parse_ratio(o['ratio']); add('aspect', 'PASS' if abs(W / H - r) / r < 0.01 else 'FAIL', '%.3f (want %.3f)' % (W / H, r))
    g = np.asarray(im.convert('L')).astype(np.float32); mean, std = float(g.mean()), float(g.std())
    if mean < 10 and std < 6: add('not_black', 'FAIL', 'near-black frame (mean %.1f)' % mean)
    elif std < 3.0: add('not_blank', 'FAIL', 'flat/blank image (std %.2f)' % std)
    else: add('not_blank', 'PASS', 'mean %.0f std %.1f' % (mean, std))
    sm = g if max(W, H) <= 1000 else cv2.resize(g, (int(W * 1000 / max(W, H)), int(H * 1000 / max(W, H))), interpolation=cv2.INTER_AREA)
    lap = float(cv2.Laplacian(sm, cv2.CV_32F).var()); ml = o.get('min_lap', 25)
    add('sharpness', 'WARN' if lap < ml else 'PASS', 'laplacian var %.0f (WARN below %d; soft logos are common, look only if WARN)' % (lap, ml))
    sw = o.get('swap')
    if sw and sw.get('placed_bbox') and sw.get('blank') and os.path.exists(sw['blank']):
        bl = Image.open(sw['blank']).convert('RGB')
        if bl.size == im.size:
            diff = np.abs(np.asarray(im).astype(np.int16) - np.asarray(bl).astype(np.int16)).max(2)
            x0, y0, x1, y1 = sw['placed_bbox']; inside = diff[y0:y1, x0:x1]; m = np.ones(diff.shape, bool); m[max(0, y0 - 6):y1 + 6, max(0, x0 - 6):x1 + 6] = False
            ink = float((inside > 12).mean()); outside = float((diff[m] > 12).mean()) if m.any() else 0.0
            add('logo_present', 'PASS' if ink > 0.04 else 'FAIL', '%.1f%% of the placement box changed vs the blank' % (ink * 100))
            add('nothing_else_changed', 'PASS' if outside < 0.002 else 'FAIL', '%.3f%% of pixels outside the box differ from the blank' % (outside * 100))
            fr = sw.get('placed_w_frac_of_body')
            if o.get('want_w_frac') and fr: add('logo_size', 'PASS' if abs(fr - o['want_w_frac']) <= o.get('w_tol', 0.06) else 'FAIL', 'logo is %.0f%% of product width (want %.0f%%)' % (fr * 100, o['want_w_frac'] * 100))
            co = sw.get('centre_offset_px')
            if co: add('logo_centred', 'PASS' if abs(co[0]) <= 0.04 * W else 'WARN', 'off-centre by %.0f px' % co[0])
            for n in sw.get('notes', []):
                if n.startswith('logo_soft'): add('logo_resolution', 'WARN', n)
                if n.startswith('body_mask_suspicious'): add('product_found', 'FAIL', 'product not detected cleanly; set --body or run calibrate (placement cannot be trusted)')
            if sw.get('ink_on_product_frac') is not None: add('logo_on_product', 'PASS' if sw['ink_on_product_frac'] >= 0.9 else 'FAIL', '%.0f%% of logo ink lies on the product' % (sw['ink_on_product_frac'] * 100))
        else: add('logo_present', 'WARN', 'blank size differs; skipped diff check')
    elif o.get('logo') and os.path.exists(o['logo']):
        sc, loc, fr = template_match(im, o['logo']); add('logo_template_match', 'PASS' if sc >= o.get('match_min', 0.30) else 'WARN', 'best edge match %.2f at scale %.2f of width (crude; WARN means look, not fail)' % (sc, fr))
    if o.get('expect_text'):
        eng, txt = ocr_text(path)
        if eng is None: add('text_ocr', 'WARN', txt + ' (text NOT verified)')
        else:
            want = norm_txt(o['expect_text']); got = norm_txt(txt); ratio = difflib.SequenceMatcher(None, want, got).find_longest_match(0, len(want), 0, len(got)).size / max(1, len(want))
            add('text_ocr', 'PASS' if (want in got or ratio >= 0.9) else 'FAIL', '%s read %r; wanted %r' % (eng, txt.strip()[:80], o['expect_text']))
    return res

def ffprobe(path):
    r = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_type,width,height,duration:format=duration', '-of', 'json', path], capture_output=True, text=True)
    return json.loads(r.stdout or '{}')

def check_video(path, o):
    res = []
    def add(name, status, msg): res.append(dict(check=name, status=status, msg=msg))
    j = ffprobe(path); vs = [s for s in j.get('streams', []) if s.get('codec_type') == 'video']
    if not vs: add('video_stream', 'FAIL', 'no video stream'); return res
    W, H = vs[0]['width'], vs[0]['height']; dur = float(j.get('format', {}).get('duration') or 0)
    add('size', 'PASS' if (not o.get('min_size') or (W >= o['min_size'][0] and H >= o['min_size'][1])) else 'FAIL', '%dx%d' % (W, H))
    if o.get('ratio'): r = parse_ratio(o['ratio']); add('aspect', 'PASS' if abs(W / H - r) / r < 0.01 else 'FAIL', '%.3f (want %.3f)' % (W / H, r))
    lo, hi = o.get('seconds') or (1.0, 75.0); add('duration', 'PASS' if lo <= dur <= hi else 'FAIL', '%.1fs (allowed %.0f-%.0f)' % (dur, lo, hi))
    r = subprocess.run(['ffmpeg', '-hide_banner', '-nostats', '-i', path, '-vf', 'blackdetect=d=0.4:pix_th=0.08,freezedetect=n=-55dB:d=1.5', '-an', '-f', 'null', '-'], capture_output=True, text=True)
    blk = sum(float(x) for x in re.findall(r'black_duration:([\d.]+)', r.stderr)); frz = sum(float(x) for x in re.findall(r'freeze_duration:\s*([\d.]+)', r.stderr))
    add('no_black_frames', 'PASS' if blk < 0.5 else 'FAIL', '%.1fs black' % blk)
    add('not_frozen', 'PASS' if frz < max(1.5, 0.5 * dur) else 'WARN', '%.1fs frozen' % frz)
    return res

def status_of(res): return 'FAIL' if any(r['status'] == 'FAIL' for r in res) else ('WARN' if any(r['status'] == 'WARN' for r in res) else 'PASS')

def write_report_md(report, path, title='Local check report'):
    L = ['# ' + title, '', '| file | status | what the script found |', '|---|---|---|']
    for r in report:
        notes = '; '.join('%s: %s' % (x['check'], x['msg']) for x in r['results'] if x['status'] != 'PASS') or 'all checks passed'
        L.append('| %s | %s | %s |' % (os.path.basename(r['file']), r['status'], notes.replace('|', '/')))
    open(path, 'w', encoding='utf-8').write('\n'.join(L) + '\n')

def cmd_check(a):
    o = dict(min_size=parse_wh(a.min_size) if a.min_size else None, exact_size=parse_wh(a.exact_size) if a.exact_size else None, ratio=a.ratio,
             logo=a.logo, expect_text=a.expect_text, want_w_frac=a.want_w_frac)
    if a.seconds: lo, hi = a.seconds.split('-'); o['seconds'] = (float(lo), float(hi))
    swaps = {os.path.basename(s['out']): s for s in (load_json(a.swap_manifest, []) or [])} if a.swap_manifest else {}
    files = []
    for p in a.paths: files.extend(list_files(p, IMG_EXT + VID_EXT))
    report = []; fails = 0
    for f in files:
        oo = dict(o); oo['swap'] = swaps.get(os.path.basename(f))
        try: res = check_video(f, oo) if f.lower().endswith(VID_EXT) else check_image(f, oo)
        except Exception as e: res = [dict(check='open', status='FAIL', msg=str(e)[:200])]
        st = status_of(res); fails += st == 'FAIL'; report.append(dict(file=f, status=st, results=res)); log('%-4s %s' % (st, os.path.basename(f)))
        for r in res:
            if r['status'] != 'PASS': log('     %s %s: %s' % (r['status'], r['check'], r['msg']))
    if a.report: save_json(a.report, report); write_report_md(report, os.path.splitext(a.report)[0] + '.md')
    log('checked %d: %d FAIL' % (len(files), fails)); return 1 if fails else 0

# ---------------------------------------------------------------- render (emit PowerShell for the studio PC)
def ps_q(s): return "'" + str(s).replace("'", "''") + "'"
BT = chr(96)

LOCK_PS = r"""
# ---- lock + idle guard -------------------------------------------------------
# Rules: never delete a lock this script did not create. The lock is taken with an
# atomic create-new (fails if it already exists) and gets OUR id written into it.
# It is removed only if $Owned is true AND the file still contains OUR id.
$Owned = $false
$LockId = 'kstudio-' + [guid]::NewGuid().ToString('N')
function Get-GpuStat {
  # returns @{Util; Temp; Apps} or $null if nvidia-smi is unavailable
  try {
    $q = & nvidia-smi --query-gpu=utilization.gpu,temperature.gpu --format=csv,noheader,nounits 2>$null | Select-Object -First 1
    if (-not $q) { return $null }
    $p = ([string]$q).Split(','); $apps = 0
    try { $apps = @(& nvidia-smi --query-compute-apps=pid --format=csv,noheader 2>$null | Where-Object { ([string]$_).Trim() -match '^\d+$' }).Count } catch { $apps = 0 }
    return @{ Util = [int]$p[0].Trim(); Temp = [int]$p[1].Trim(); Apps = $apps }
  } catch { return $null }
}
function Wait-GpuIdle {
  # wait until no lock exists AND the GPU is idle (util <= $IdleUtil, no other GPU compute app) for 2 checks in a row
  if ($WaitIdleMin -le 0) { return $true }
  $deadline = (Get-Date).AddMinutes($WaitIdleMin); $ok = 0
  while ($true) {
    $busy = $null
    if (Test-Path -LiteralPath $Lock) { $busy = 'RENDERING.lock held: ' + ((Get-Content -LiteralPath $Lock -Raw -ErrorAction SilentlyContinue) -replace '\s+', ' ') }
    else {
      $g = Get-GpuStat
      if ($g -ne $null) {
        if ($g.Util -gt $IdleUtil) { $busy = ('GPU busy: ' + $g.Util + '% util') }
        elseif ($g.Apps -gt 0 -and -not $ComfyRunning) { $busy = ('GPU has ' + $g.Apps + ' compute app(s) and ComfyUI is not running (another program, e.g. Blender?)') }
      }
    }
    if ($busy -eq $null) { $ok++; if ($ok -ge 2) { return $true } } else { $ok = 0; Write-Host ('waiting for idle GPU: ' + $busy) }
    if ((Get-Date) -gt $deadline) { return $false }
    Start-Sleep -Seconds $PollSec
  }
}
function Acquire-Lock {
  try {
    $fs = [System.IO.File]::Open($Lock, [System.IO.FileMode]::CreateNew, [System.IO.FileAccess]::Write, [System.IO.FileShare]::None)
  } catch { return $false }
  try { $sw = New-Object System.IO.StreamWriter($fs); $sw.Write($LockId + ' kstudio ' + $JobName + ' pid=' + $PID + ' ' + (Get-Date -Format s)); $sw.Close() } finally { $fs.Close() }
  return $true
}
function Release-Lock {
  if (-not $Owned) { return }
  if (Test-Path -LiteralPath $Lock) {
    $cur = ''
    try { $cur = [string](Get-Content -LiteralPath $Lock -Raw -ErrorAction Stop) } catch { $cur = '' }
    if ($cur.Contains($LockId)) { Remove-Item -LiteralPath $Lock -ErrorAction SilentlyContinue; Write-Output 'lock released (ours)' }
    else { Write-Output 'NOTE: RENDERING.lock is no longer ours; left it alone' }
  }
  $script:Owned = $false
}
function Wait-Cool { $g = Get-GpuStat; if ($g -ne $null -and $g.Temp -ge 80) { while ($g -ne $null -and $g.Temp -gt 72) { Start-Sleep -Seconds 20; $g = Get-GpuStat } } }
function Invoke-Child([scriptblock]$Call) {
  # Runs a child script/exe. Its stderr (e.g. "Done in ...") must never be fatal: in Windows PowerShell 5.1 a stderr
  # line captured with 2>&1 becomes an ErrorRecord and, under 'Stop', a terminating NativeCommandError.
  # So: 'Continue' around the call, and every line (ErrorRecord or not) turned into a plain string.
  # Success/failure is decided ONLY by the exit code ($LASTEXITCODE) and by whether an output file exists.
  $prev = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  $prevNative = $null
  if (Test-Path variable:PSNativeCommandUseErrorActionPreference) { $prevNative = $PSNativeCommandUseErrorActionPreference; $PSNativeCommandUseErrorActionPreference = $false }
  $global:LASTEXITCODE = 0
  $lines = New-Object System.Collections.Generic.List[string]
  try {
    & $Call 2>&1 | ForEach-Object {
      if ($_ -is [System.Management.Automation.ErrorRecord]) { $lines.Add([string]$_.Exception.Message) } else { $lines.Add([string]$_) }
    }
    $code = $LASTEXITCODE
  } catch {
    $lines.Add('EXCEPTION: ' + [string]$_.Exception.Message); $code = 1
  } finally { $ErrorActionPreference = $prev; if ($null -ne $prevNative) { $PSNativeCommandUseErrorActionPreference = $prevNative } }
  if ($null -eq $code) { $code = 0 }
  return @{ Lines = $lines.ToArray(); Code = [int]$code }
}
function Save-ChildLog($res, $label) { Add-Content -LiteralPath (Join-Path $Out '_child-log.txt') ('=== ' + $label + ' exit=' + $res.Code); foreach ($l in $res.Lines) { Add-Content -LiteralPath (Join-Path $Out '_child-log.txt') $l } }
function Fail-Job($label, $why) { Add-Content -LiteralPath (Join-Path $Out '_FAILED.txt') ($label + ': ' + $why); Write-Output ('FAILED ' + $label + ': ' + $why) }
# -----------------------------------------------------------------------------
"""

def _wan_lines(man, split):
    L = []
    wan = man.get('wan')
    if not wan: return L
    jobs = wan.get('jobs', [])
    if wan.get('script') and 'REPLACE_WITH_REAL' in str(wan.get('script')):
        raise SystemExit('wan.script is the old placeholder; remove it. The real script is generate_video.ps1')
    for jb in jobs:
        if 'prompt' not in jb: raise SystemExit('wan job needs "prompt"')
    L.append('  # Wan 2.2 via generate_video.ps1 in $Scripts')
    for jb in jobs:
        wn = 'wan_' + jb.get('name', 'clip')
        a_ = ['-Prompt $p']
        if jb.get('image'): a_.append('-Image %s' % ps_q(jb['image']))
        a_.append('-Seconds %s' % jb.get('seconds', 4))
        if jb.get('quality'):
            if jb['quality'] not in ('draft', 'high'): raise SystemExit('wan quality must be draft or high')
            a_.append('-Quality %s' % jb['quality'])
        if jb.get('width'): a_.append('-Width %d' % int(jb['width']))
        if jb.get('height'): a_.append('-Height %d' % int(jb['height']))
        if jb.get('steps'): a_.append('-Steps %d' % int(jb['steps']))
        L.append('  Wait-Cool; $p = %s; $res = Invoke-Child { & powershell -ExecutionPolicy Bypass -File (Join-Path $Scripts "generate_video.ps1") %s }; Save-ChildLog $res %s; $got = @(Collect $res.Lines %s); if ($res.Code -ne 0) { Fail-Job %s ("exit code " + $res.Code) } elseif ($got.Count -eq 0) { Fail-Job %s "no output file" }' % (ps_q(jb['prompt']), ' '.join(a_), ps_q(wn), ps_q(wn), ps_q(wn), ps_q(wn)))
    return L

def _upscale_lines(man):
    L = []
    up = man.get('upscale')
    if not up: return L
    src = up.get('in') or up.get('in_dir')
    if not src: raise SystemExit('upscale needs "in" (file or folder)')
    a_ = ['-In %s' % ps_q(src)]
    dst = up.get('out') or up.get('out_dir')
    if dst: a_.append('-Out %s' % ps_q(dst))
    if up.get('scale'): a_.append('-Scale %s' % up['scale'])
    if up.get('model'):
        if up['model'] not in ('realesrgan-x4plus', 'realesrgan-x4plus-anime', 'realesr-animevideov3'): raise SystemExit('unknown upscale model %r' % up['model'])
        a_.append('-Model %s' % up['model'])
    L.append('  # Real-ESRGAN via upscale.ps1 in $Scripts: -In <file|folder> [-Out] [-Scale] [-Model]')
    L.append('  Wait-Cool; $res = Invoke-Child { & powershell -ExecutionPolicy Bypass -File (Join-Path $Scripts "upscale.ps1") %s }; Save-ChildLog $res "upscale"; if ($res.Code -ne 0) { Fail-Job "upscale" ("exit code " + $res.Code) } elseif (-not (Test-Path -LiteralPath %s)) { Fail-Job "upscale" "output not found" }' % (' '.join(a_), ps_q(dst or src)))
    return L

def build_ps1(man):
    paths = studio_paths()
    out = man['out']; name = man.get('name', 'kstudio-job')
    S = man.get('scripts_dir') or paths['scripts']; lock = man.get('lock') or paths['lock']
    py = man.get('python') or paths['python']; comfy = man.get('comfy_dir') or paths['comfy']
    split = '($r -split "' + BT + 'n")'
    wait_min = float(man.get('wait_idle_min', 0) or 0)
    idle_util = int(man.get('idle_util_max', 15)); poll = int(man.get('poll_sec', 30))
    L = ['# Generated by kstudio render. Run on the studio PC:  powershell -ExecutionPolicy Bypass -File <this file>',
         "# RENDERING.lock: taken atomically, tagged with our id, removed only if we created it and it still carries our id.",
         "$ErrorActionPreference = 'Stop'", '$Out = %s' % ps_q(out), '$Lock = %s' % ps_q(lock), '$Scripts = %s' % ps_q(S),
         '$JobName = %s' % ps_q(name), '$WaitIdleMin = %s' % wait_min, '$IdleUtil = %d' % idle_util, '$PollSec = %d' % poll,
         '$ComfyDir = %s' % ps_q(comfy),
         "$ComfyRunning = [bool](Get-Process python -ErrorAction SilentlyContinue | Where-Object { $_.Path -like ($ComfyDir + '*') })"]
    L += [LOCK_PS.strip('\n')]
    if wait_min > 0:
        L += ['if (-not (Wait-GpuIdle)) { Write-Output ("ABORT: GPU/lock not idle within " + $WaitIdleMin + " min; nothing was started, no lock touched"); exit 3 }']
    else:
        L += ['if (Test-Path -LiteralPath $Lock) { Write-Output ("ABORT: RENDERING.lock held by someone else: " + (Get-Content -LiteralPath $Lock -Raw)); exit 3 }']
    L += ['if (-not (Acquire-Lock)) { Write-Output ("ABORT: RENDERING.lock appeared first (held by: " + (Get-Content -LiteralPath $Lock -Raw -ErrorAction SilentlyContinue) + "); nothing deleted"); exit 3 }',
          '$Owned = $true',
          'New-Item -ItemType Directory -Force $Out | Out-Null',
          "function Collect($raw, $prefix) { $files = @(); foreach ($l in @($raw)) { $t = ([string]$l).Trim().Trim([char]34); if ($t -match '\\.(png|jpg|jpeg|mp4|webp)$' -and (Test-Path -LiteralPath $t)) { $files += $t } }; $i = 0; $got = @(); foreach ($f in $files) { $i++; $ext = [IO.Path]::GetExtension($f); $dst = Join-Path $Out ($prefix + $(if ($files.Count -gt 1) { '_v' + $i } else { '' }) + $ext); Copy-Item -LiteralPath $f $dst -Force; $got += $dst }; Add-Content (Join-Path $Out '_progress.txt') ('done ' + $prefix + ' files=' + $got.Count); return $got }",
          'try {']
    models_ok = ('flux', 'sdxl', 'qwen', 'juggernaut')
    for jb in man.get('generate', []):
        if jb.get('model', 'flux') not in models_ok: raise SystemExit('generate model %r is not a generate.ps1 model %s (new models: use the "comfy" block)' % (jb.get('model'), models_ok))
    for jb in man.get('generate', []):
        for sd in (jb.get('seeds') or [None]):
            nm = jb['name'] + ('__s%s' % sd if sd is not None else '')
            args = ['-Model %s' % jb.get('model', 'flux'), '-Width %d' % jb.get('w', 1024), '-Height %d' % jb.get('h', 1024), '-Count %d' % (1 if sd is not None else jb.get('count', 1)), '-Prompt $p']
            if jb.get('negative'): args.append('-Negative $n')
            if sd is not None: args.append('-Seed %d' % sd)
            if jb.get('fast'): args.append('-Fast')
            L.append('  Wait-Cool; $p = %s%s' % (ps_q(jb['prompt']), ('; $n = ' + ps_q(jb['negative'])) if jb.get('negative') else ''))
            L.append('  $res = Invoke-Child { & powershell -ExecutionPolicy Bypass -File (Join-Path $Scripts "generate.ps1") %s }; Save-ChildLog $res %s; $got = @(Collect $res.Lines %s); if ($res.Code -ne 0) { Fail-Job %s ("exit code " + $res.Code) } elseif ($got.Count -eq 0) { Fail-Job %s "no output file" }' % (' '.join(args), ps_q(nm), ps_q(nm), ps_q(nm), ps_q(nm)))
    for jb in man.get('edit', []):
        for t in range(1, jb.get('takes', 1) + 1):
            nm = '%s_t%d' % (jb['name'], t)
            L.append('  Wait-Cool; $p = %s; $res = Invoke-Child { & (Join-Path $Scripts "edit.ps1") -In %s -Prompt $p -Megapixels %s%s }; Save-ChildLog $res %s; $got = @(Collect $res.Lines %s); if ($res.Code -ne 0) { Fail-Job %s ("exit code " + $res.Code) } elseif ($got.Count -eq 0) { Fail-Job %s "no output file" }' % (ps_q(jb['prompt']), ps_q(jb['in']), jb.get('megapixels', 1.0), ' -Fast' if jb.get('fast') else '', ps_q(nm), ps_q(nm), ps_q(nm), ps_q(nm)))
    L += _upscale_lines(man)
    L += _wan_lines(man, split)
    if man.get('comfy'):
        cj = man['comfy']
        L.append('  # ComfyUI API jobs (new models). Runs kstudio_comfy.py with the studio python.')
        L.append('  Wait-Cool; $res = Invoke-Child { & "%s" (Join-Path (Join-Path $Scripts "kstudio") "kstudio_comfy.py") --jobs %s --out $Out%s }; Save-ChildLog $res "comfy"; foreach ($l in $res.Lines) { Write-Output $l }; if ($res.Code -ne 0) { Fail-Job "comfy" ("exit code " + $res.Code) } elseif (@(Get-ChildItem -LiteralPath $Out -Filter *.png -File).Count -eq 0) { Fail-Job "comfy" "no output file" }' % (str(py).replace('"', ''), ps_q(cj['jobs_file']), ' --prefix ' + ps_q(cj['prefix']) if cj.get('prefix') else ''))
    L += ['} finally { Release-Lock }',
          'Get-ChildItem $Out | Select-Object -ExpandProperty FullName | Set-Content (Join-Path $Out "_files.txt")',
          'if (Test-Path (Join-Path $Out "_FAILED.txt")) { Write-Output "KSTUDIO: SOME JOBS FAILED (see _FAILED.txt and _child-log.txt)"; exit 2 } else { Write-Output ("KSTUDIO_DONE " + $Out) }']
    return '\r\n'.join(L) + '\r\n'

def cmd_render(a):
    man = load_json(a.manifest)
    if not man: raise SystemExit('manifest not found')
    if a.scripts_dir: man['scripts_dir'] = a.scripts_dir
    if a.lock: man['lock'] = a.lock
    if a.python: man['python'] = a.python
    if a.comfy_dir: man['comfy_dir'] = a.comfy_dir
    for j in man.get('generate', []):
        for k in ('name', 'prompt'):
            if k not in j: raise SystemExit('generate job needs %r: %s' % (k, j))
    texts = [(j['name'], j['prompt']) for j in man.get('generate', []) + man.get('edit', [])]
    bad = [r for r in lint_texts(texts, load_json(os.path.join(HERE, 'lint-rules.json'), {})) if r['level'] == 'FAIL']
    if bad and not a.force:
        for r in bad: log('FAIL prompt lint', r)
        raise SystemExit('fix the prompts first (or --force)')
    ps = build_ps1(man); n = sum(len(j.get('seeds') or [1]) for j in man.get('generate', [])) + sum(j.get('takes', 1) for j in man.get('edit', [])) + len(man.get('wan', {}).get('jobs', [])) + (24 if man.get('comfy') else 0)
    if a.dry_run: print(ps); log('# dry run: %d GPU calls' % n); return 0
    os.makedirs(os.path.dirname(os.path.abspath(a.emit_ps1)), exist_ok=True)
    with open(a.emit_ps1, 'w', encoding='utf-8', newline='') as fh: fh.write(ps)
    log('wrote', a.emit_ps1, '(%d GPU calls). Copy to the studio PC and run it once; it writes %s' % (n, man['out'])); return 0

# ---------------------------------------------------------------- run (box side pipeline)
CHECKLIST = ['One review round only. The reviewer reads REPORT.md and sheet.jpg, then lists every fix in ONE message.',
 'Every FAIL/WARN in the table is already known: do not re-check those by eye.',
 'Reviewer lists all issues at once (logo size, spelling, crop, wrong product). No drip fixes.',
 'Apply all fixes with ONE re-run (edit the job file, run the same command).']

def cmd_run(a):
    job = load_json(a.job)
    if not job: raise SystemExit('job file not found')
    out = getattr(a, 'out', None) or job.get('out')
    if not out: raise SystemExit('no output folder: pass --out DIR or set "out" in the job file')
    out = os.path.abspath(out); os.makedirs(out, exist_ok=True)
    presets = load_presets(job.get('presets')); registry = load_json(job.get('registry'), {})
    texts = [(it['id'], ' '.join(filter(None, [it.get('label'), it.get('caption'), it.get('tag')]))) for it in job['items']]
    lint = lint_texts(texts, load_json(job.get('lint_rules') or os.path.join(HERE, 'lint-rules.json'), {}))
    swaps = []
    for it in job['items']:
        pre = presets[it['preset']]; raw = os.path.join(out, 'raw', it['id'] + '.png')
        blank = it['blank'] if os.path.exists(it['blank']) else job.get('blanks', {}).get(it['blank'], it['blank'])
        r = do_logoswap(blank, it['logo'], pre, raw, registry, os.path.basename(blank), it.get('body'), it.get('logo_w'), it.get('finish'), tuple(it.get('offset', (0, 0))))
        final = os.path.join(out, 'tiles', it['id'] + '.png'); fr = job.get('frame')
        if fr: frame_image(raw, final, parse_wh(fr.get('size', '1600x2000')), tuple(fr.get('bg', (20, 17, 12))), it.get('label'), it.get('tag', fr.get('tag')))
        else:
            os.makedirs(os.path.dirname(final), exist_ok=True); shutil.copy(raw, final)
        r['final'] = final; r['id'] = it['id']; r['want_w_frac'] = it.get('logo_w') or pre['logo_w']; swaps.append(r)
    save_json(os.path.join(out, 'swap-manifest.json'), swaps)
    ck = job.get('check', {}); report = []
    for r in swaps:
        it = next(i for i in job['items'] if i['id'] == r['id'])
        res = check_image(r['out'], dict(swap=r, want_w_frac=r['want_w_frac'], min_lap=ck.get('min_lap', 25)))
        o2 = dict(min_size=parse_wh(ck['min_size']) if ck.get('min_size') else None, ratio=ck.get('ratio'))
        res += [x for x in check_image(r['final'], o2) if x['check'] in ('size', 'aspect', 'not_black')]
        txt = it.get('expect_text') or ck.get('expect_text')
        if txt: res += [x for x in check_image(r['final'], dict(expect_text=txt)) if x['check'] == 'text_ocr']
        report.append(dict(file=r['final'], status=status_of(res), results=res))
    for l in lint: report.append(dict(file='text:' + l['src'], status=l['level'], results=[dict(check='text_lint', status=l['level'], msg='"%s" -> %s' % (l['hit'], l['fix']))]))
    if job.get('sheet', True): make_sheet([r['final'] for r in swaps], os.path.join(out, 'sheet.jpg'), job.get('sheet_cols', 4), (400, 500))
    save_json(os.path.join(out, 'check-report.json'), report)
    write_report_md(report, os.path.join(out, 'REPORT.md'), '%s: REPORT (%d PASS, %d WARN, %d FAIL)' % (job.get('name', 'job'), sum(r['status'] == 'PASS' for r in report), sum(r['status'] == 'WARN' for r in report), sum(r['status'] == 'FAIL' for r in report)))
    with open(os.path.join(out, 'REPORT.md'), 'a', encoding='utf-8') as fh: fh.write('\n## Review rules (one round)\n' + '\n'.join('- ' + c for c in CHECKLIST) + '\n')
    log('wrote', os.path.join(out, 'REPORT.md')); return 1 if any(r['status'] == 'FAIL' for r in report) else 0

# ---------------------------------------------------------------- cli
def main(argv=None):
    p = argparse.ArgumentParser(prog='kstudio', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); sp = p.add_subparsers(dest='cmd', required=True)
    s = sp.add_parser('lint'); s.add_argument('files', nargs='*'); s.add_argument('--text'); s.add_argument('--rules'); s.set_defaults(f=cmd_lint)
    s = sp.add_parser('calibrate'); s.add_argument('--blank', required=True); s.add_argument('--name'); s.add_argument('--kind'); s.add_argument('--body', help='x0,y0,x1,y1 (use for white-on-white blanks)'); s.add_argument('--registry', default='blanks.json'); s.set_defaults(f=cmd_calibrate)
    s = sp.add_parser('logoswap'); s.add_argument('--blank', required=True, help='file or folder'); s.add_argument('--logo', required=True, help='file or folder'); s.add_argument('--preset', required=True); s.add_argument('--out', required=True)
    s.add_argument('--registry'); s.add_argument('--presets'); s.add_argument('--body'); s.add_argument('--logo-w', type=float); s.add_argument('--finish', choices=sorted(FINISH)); s.add_argument('--dx', type=float, default=0); s.add_argument('--dy', type=float, default=0); s.set_defaults(f=cmd_logoswap)
    s = sp.add_parser('frame'); s.add_argument('input'); s.add_argument('--out', required=True); s.add_argument('--size', default='1600x2000'); s.add_argument('--bg', default='20,17,12'); s.add_argument('--label'); s.add_argument('--tag'); s.set_defaults(f=cmd_frame)
    s = sp.add_parser('sheet'); s.add_argument('input'); s.add_argument('--out', required=True); s.add_argument('--cols', type=int, default=4); s.add_argument('--thumb', default='400x500'); s.add_argument('--no-labels', action='store_true'); s.set_defaults(f=cmd_sheet)
    s = sp.add_parser('promo'); s.add_argument('stills', nargs='+'); s.add_argument('--out', required=True); s.add_argument('--ratio', choices=sorted(RATIOS), default='reel'); s.add_argument('--seconds', type=float, default=4.0); s.add_argument('--fade', type=float, default=0.4)
    s.add_argument('--caption'); s.add_argument('--music'); s.add_argument('--engine', choices=['ffmpeg', 'wan'], default='ffmpeg'); s.add_argument('--dry-run', action='store_true')
    s.add_argument('--fit', choices=['crop', 'pad', 'none'], default='crop', help='crop = fill frame and centre-crop (default, old behaviour); pad = whole image visible, padded; none = pad framing with no zoom')
    s.add_argument('--zoom', type=float, default=1.18, help='end zoom, 1.0 = no zoom (default 1.18). In pad mode it is capped so edges are never cut'); s.add_argument('--pad-color', help='pad/none: solid pad colour like 0x14110C or black (default: blurred copy of the image)'); s.set_defaults(f=cmd_promo)
    s = sp.add_parser('check'); s.add_argument('paths', nargs='+'); s.add_argument('--min-size'); s.add_argument('--exact-size'); s.add_argument('--ratio'); s.add_argument('--logo'); s.add_argument('--expect-text'); s.add_argument('--want-w-frac', type=float)
    s.add_argument('--swap-manifest'); s.add_argument('--seconds', help='video length range, e.g. 3-75'); s.add_argument('--report'); s.set_defaults(f=cmd_check)
    s = sp.add_parser('render'); s.add_argument('manifest'); s.add_argument('--emit-ps1', default='kstudio-render.ps1'); s.add_argument('--dry-run', action='store_true'); s.add_argument('--force', action='store_true')
    s.add_argument('--scripts-dir', help=r'folder of generate.ps1 and the other Windows helpers (default .\scripts, or KSTUDIO_SCRIPTS)')
    s.add_argument('--lock', help=r'RENDERING.lock path (default .\outputs\RENDERING.lock, or KSTUDIO_LOCK)')
    s.add_argument('--python', help='Python executable the .ps1 uses for ComfyUI jobs (default python, or KSTUDIO_PYTHON)')
    s.add_argument('--comfy-dir', help=r'ComfyUI install prefix, used to see if it is already running (default .\ComfyUI, or KSTUDIO_COMFY)')
    s.set_defaults(f=cmd_render)
    s = sp.add_parser('run'); s.add_argument('job'); s.add_argument('--out', help='output folder (overrides "out" in the job file; default: the job file value)'); s.set_defaults(f=cmd_run)
    a = p.parse_args(argv); return a.f(a)

if __name__ == '__main__': sys.exit(main())
