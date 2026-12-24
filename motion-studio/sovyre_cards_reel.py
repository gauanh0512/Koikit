#!/usr/bin/env python3
"""
sovyre_cards_reel.py - reusable dark-glassmorphism "spring-pop cards + whip-pan" reel template.

Inspired by the @sovyre card reel (dark frosted cards, bold title + muted subtitle + right-side
badge, motion-blurred whip-pans, final summary grid). JSON-driven, CPU only (numpy + Pillow +
ffmpeg), deterministic, no browser. Works over any per-item media: video clips (.mp4/.mov/.webm),
stills (.png/.jpg/.webp, gentle Ken Burns push-in), Blender / RTX 5080 renders, screen recordings.

Visuals
  - 9:16 (1080x1920) or 16:9 (1920x1080), 30 fps (configurable)
  - dark glass card: real Gaussian frosted blur of the live frame behind the card,
    smoky fill rgba(14,16,22,~0.68), 1-2 px light rim + top specular highlight, rounded corners
  - spring-pop (scale overshoot + translateY + fade) right after each whip-pan lands
  - whip-pan transitions (~0.25 s) with directional motion-blur smear, horizontal or vertical
  - final summary grid (2x2 / 2x3 auto) with staggered spring-pops and optional thumbnails

Audio (team standard: audible music + VO from 0:00, -14 LUFS)
  - procedural pop/thwack on every card pop (incl. staggered grid pops), whoosh on every whip-pan
  - built-in procedural electronic groove from 0:00, or --music track.mp3
  - --vo voice.wav (or JSON "vo_file"): music ducks under the VO, SFX stay crisp
  - mastered with ffmpeg loudnorm to -14 LUFS, AAC 48 kHz

Usage
  python3 sovyre_cards_reel.py sovyre_example.json --out reel.mp4
  python3 sovyre_cards_reel.py cfg.json --out reel.mp4 --aspect 16:9 --music bed.mp3 --vo vo.wav
  python3 sovyre_cards_reel.py cfg.json --out reel.mp4 --keyframes sheet.jpg --keyframe-times 1.0,2.4,...
"""
import argparse
import json
import math
import os
import subprocess
import sys
import wave

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

SR = 48000
FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/sand-box/google/Inter/Inter-VariableFont_opsz,wght.ttf",
    "C:/Windows/Fonts/Inter-VariableFont_opsz,wght.ttf",
    "C:/Windows/Fonts/segoeuib.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]
FONT_REG_CANDIDATES = [
    "/usr/share/fonts/truetype/sand-box/google/Inter/Inter-VariableFont_opsz,wght.ttf",
    "C:/Windows/Fonts/segoeui.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]


def load_font(size, weight="Bold", candidates=None):
    for p in (candidates or FONT_CANDIDATES):
        if os.path.exists(p):
            f = ImageFont.truetype(p, size)
            try:
                f.set_variation_by_name(weight)
            except Exception:
                pass
            return f
    return ImageFont.load_default()


def hex_rgb(s, default=(255, 255, 255)):
    if not s:
        return default
    s = s.lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    return tuple(int(s[i:i + 2], 16) for i in (0, 2, 4))


# ------------------------------------------------------------------ media
def probe_rotation(path):
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                              "stream_side_data=rotation", "-of", "csv=p=0", path],
                             capture_output=True, text=True).stdout.strip()
        return int(float(out.split(",")[0])) if out else 0
    except Exception:
        return 0


class Media:
    """Lazily decodes a video (scaled to cover) or loads a still."""

    def __init__(self, path, W, H):
        self.path, self.W, self.H = path, W, H
        ext = os.path.splitext(path)[1].lower()
        self.is_video = ext in (".mp4", ".mov", ".webm", ".mkv", ".m4v", ".avi")
        self.frames = None
        self.still = None

    def _decode(self):
        if self.frames is not None:
            return
        import cv2
        rot = probe_rotation(self.path)
        cap = cv2.VideoCapture(self.path)
        cap.set(cv2.CAP_PROP_ORIENTATION_AUTO, 0)
        self.src_fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        fr = []
        while True:
            ok, f = cap.read()
            if not ok:
                break
            if rot in (-90, 270):
                f = cv2.rotate(f, cv2.ROTATE_90_CLOCKWISE)
            elif rot in (90, -270):
                f = cv2.rotate(f, cv2.ROTATE_90_COUNTERCLOCKWISE)
            elif abs(rot) == 180:
                f = cv2.rotate(f, cv2.ROTATE_180)
            fr.append(Image.fromarray(cv2.cvtColor(f, cv2.COLOR_BGR2RGB)))
        cap.release()
        if not fr:
            raise RuntimeError(f"no frames decoded: {self.path}")
        self.frames = fr

    def get(self, t, dur, kb=0.06):
        """Return a WxH RGB image for local time t (seconds) within a scene of length dur."""
        if self.is_video:
            self._decode()
            i = int(round(t * self.src_fps))
            img = self.frames[min(max(i, 0), len(self.frames) - 1)]
            return cover(img, self.W, self.H, 1.0, 0.5, 0.5)
        if self.still is None:
            self.still = Image.open(self.path).convert("RGB")
        z = 1.0 + kb * (t / max(dur, 1e-3))
        return cover(self.still, self.W, self.H, z, 0.5, 0.5)

    def thumb(self):
        if self.is_video:
            self._decode()
            return self.frames[len(self.frames) // 3]
        if self.still is None:
            self.still = Image.open(self.path).convert("RGB")
        return self.still


def cover(img, W, H, zoom=1.0, cx=0.5, cy=0.5):
    w, h = img.size
    s = max(W / w, H / h) * zoom
    nw, nh = max(W, int(round(w * s))), max(H, int(round(h * s)))
    im = img.resize((nw, nh), Image.LANCZOS if s < 1.5 else Image.BICUBIC)
    x = int(round((nw - W) * cx))
    y = int(round((nh - H) * cy))
    return im.crop((x, y, x + W, y + H))


# ------------------------------------------------------------------ motion curves
def spring_pop(t, dur=0.42):
    """0..1 progress -> (scale, dy_frac, opacity). Overshooting spring."""
    if t <= 0:
        return 0.80, 1.0, 0.0
    if t >= dur:
        return 1.0, 0.0, 1.0
    x = t / dur
    # damped spring on scale: starts at 0.80, overshoots to ~1.05, settles at 1
    zeta, omega = 0.42, 2 * math.pi * 1.35
    s = 1 - math.exp(-zeta * omega * 3.2 * x) * math.cos(omega * 3.2 * x * 0.9) * 0.20 / 0.20 * 0.20 * 1.0
    s = 1 - 0.20 * math.exp(-5.0 * x) * math.cos(7.2 * x)
    dy = math.exp(-5.5 * x) * math.cos(5.0 * x)
    op = min(1.0, x / 0.35)
    return s, dy, op


def whip_ease(p):
    """whip position curve: slow start, very fast middle, soft landing."""
    return 0.5 - 0.5 * math.cos(math.pi * (p ** 1.35)) if p < 1 else 1.0


def directional_blur(img, dx, dy, samples=9):
    if abs(dx) < 1.5 and abs(dy) < 1.5:
        return img
    arr = np.asarray(img, dtype=np.float32)
    acc = np.zeros_like(arr)
    n = 0
    for k in range(samples):
        f = (k / (samples - 1)) - 0.5
        ox, oy = int(round(dx * f)), int(round(dy * f))
        acc += np.roll(np.roll(arr, oy, axis=0), ox, axis=1)
        n += 1
    return Image.fromarray(np.clip(acc / n, 0, 255).astype(np.uint8))


# ------------------------------------------------------------------ glass cards
def rounded_mask(w, h, r, scale=3):
    m = Image.new("L", (w * scale, h * scale), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, w * scale - 1, h * scale - 1), r * scale, fill=255)
    return m.resize((w, h), Image.LANCZOS)


def draw_glass_card(base, box, radius, title, subtitle, badge, accent, fonts, alpha=1.0,
                    scale=1.0, thumb=None, fill_a=0.68, blur_px=22, compact=False, badge_style="star"):
    """Composite one glass card onto base (RGB PIL). box = (x, y, w, h) at rest."""
    x, y, w, h = box
    if alpha <= 0.01:
        return base
    # spring scale about card centre
    cx, cy = x + w / 2, y + h / 2
    sw, sh = max(2, int(round(w * scale))), max(2, int(round(h * scale)))
    sx, sy = int(round(cx - sw / 2)), int(round(cy - sh / 2))
    W, H = base.size
    # clip to canvas
    x0, y0 = max(0, sx), max(0, sy)
    x1, y1 = min(W, sx + sw), min(H, sy + sh)
    if x1 <= x0 or y1 <= y0:
        return base
    k = sw / w  # actual scale factor after rounding

    card = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    # frosted backdrop sampled from the live frame behind the card
    bx0, by0 = max(0, sx), max(0, sy)
    region = base.crop((bx0, by0, min(W, sx + sw), min(H, sy + sh)))
    back = Image.new("RGB", (sw, sh), (20, 22, 28))
    back.paste(region, (bx0 - sx, by0 - sy))
    back = back.filter(ImageFilter.GaussianBlur(blur_px * k))
    back = np.asarray(back, dtype=np.float32)
    # slight darken + desaturate for the smoky look
    lum = back.mean(axis=2, keepdims=True)
    back = back * 0.75 + lum * 0.25
    fill = np.array([14, 16, 22], dtype=np.float32)
    glass = back * (1 - fill_a) + fill * fill_a
    # subtle vertical sheen: lighter at top
    grad = np.linspace(1.10, 0.92, sh, dtype=np.float32)[:, None, None]
    glass = np.clip(glass * grad, 0, 255).astype(np.uint8)
    glass_img = Image.fromarray(glass).convert("RGBA")
    mask = rounded_mask(sw, sh, int(radius * k))
    card.paste(glass_img, (0, 0), mask)

    d = ImageDraw.Draw(card)
    rim = max(1, int(round(1.6 * k)))
    d.rounded_rectangle((rim // 2, rim // 2, sw - 1 - rim // 2, sh - 1 - rim // 2), int(radius * k),
                        outline=(255, 255, 255, 70), width=rim)
    # top specular highlight
    hl = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    hd = ImageDraw.Draw(hl)
    inset = int(radius * k * 0.9)
    hd.line((inset, rim + 1, sw - inset, rim + 1), fill=(255, 255, 255, 95), width=max(1, int(2 * k)))
    hl = hl.filter(ImageFilter.GaussianBlur(0.8))
    hl.putalpha(Image.fromarray(np.minimum(np.asarray(hl.getchannel("A")), np.asarray(mask))))
    card.alpha_composite(hl)

    # text layout (scaled)
    f_title, f_sub, f_badge = fonts
    pad = int((26 if not compact else 20) * k)
    ft = f_title.font_variant(size=max(8, int(f_title.size * k)))
    fs = f_sub.font_variant(size=max(8, int(f_sub.size * k)))
    fb = f_badge.font_variant(size=max(8, int(f_badge.size * k)))

    tx = pad
    if thumb is not None:
        ts = sh - 2 * int(pad * 0.7)
        th = cover(thumb, ts, ts, 1.0).convert("RGBA")
        th.putalpha(rounded_mask(ts, ts, int(14 * k)))
        card.alpha_composite(th, (int(pad * 0.7), int(pad * 0.7)))
        tx = int(pad * 0.7) + ts + int(pad * 0.8)

    # badge on the right
    badge_w = 0
    if badge:
        if badge_style == "pill":
            bb = d.textbbox((0, 0), badge, font=fb)
            bw, bh = bb[2] - bb[0] + int(26 * k), bb[3] - bb[1] + int(14 * k)
            bx1 = sw - pad
            by0b = int(sh * (0.30 if subtitle else 0.5) - bh / 2)
            d.rounded_rectangle((bx1 - bw, by0b, bx1, by0b + bh), bh // 2, fill=accent + (235,))
            d.text((bx1 - bw + int(13 * k), by0b + bh / 2), badge, font=fb, fill=(10, 12, 16, 255), anchor="lm")
            badge_w = bw + int(14 * k)
        else:
            bb = d.textbbox((0, 0), badge, font=fb)
            bw = bb[2] - bb[0]
            star = "\u2605 " if badge_style == "star" else ""
            label = star + badge
            bb = d.textbbox((0, 0), label, font=fb)
            bw = bb[2] - bb[0]
            d.text((sw - pad, sh * (0.31 if subtitle else 0.5)), label, font=fb,
                   fill=(236, 238, 242, 235), anchor="rm")
            badge_w = bw + int(16 * k)

    max_tw = sw - tx - pad - badge_w
    ft = shrink_to_fit(d, title, ft, max_tw)
    title = fit_text(d, title, ft, max_tw)
    if subtitle:
        fs = shrink_to_fit(d, subtitle, fs, sw - tx - pad, min_frac=0.72)
    sub = fit_text(d, subtitle, fs, sw - tx - pad) if subtitle else ""
    if subtitle:
        d.text((tx, sh * 0.31), title, font=ft, fill=(255, 255, 255, 255), anchor="lm")
        d.text((tx, sh * 0.70), sub, font=fs, fill=(196, 200, 208, 215), anchor="lm")
    else:
        d.text((tx, sh * 0.5), title, font=ft, fill=(255, 255, 255, 255), anchor="lm")

    if alpha < 0.999:
        card.putalpha(Image.fromarray((np.asarray(card.getchannel("A")) * alpha).astype(np.uint8)))
    out = base.convert("RGBA")
    out.alpha_composite(card, (sx, sy))
    return out.convert("RGB")


def shrink_to_fit(d, text, font, max_w, min_frac=0.62):
    """Reduce font size (down to min_frac) until text fits; fit_text() adds ellipsis only after that."""
    if not text:
        return font
    size = font.size
    floor = max(8, int(size * min_frac))
    while d.textlength(text, font=font) > max_w and font.size > floor:
        font = font.font_variant(size=font.size - 1)
    return font


def fit_text(d, text, font, max_w):
    if not text:
        return ""
    if d.textlength(text, font=font) <= max_w:
        return text
    t = text
    while t and d.textlength(t + "\u2026", font=font) > max_w:
        t = t[:-1]
    return t.rstrip() + "\u2026"


# ------------------------------------------------------------------ timeline
def build_timeline(cfg, fps):
    items = cfg["items"]
    hold = float(cfg.get("hold_s", 2.1))
    trans = float(cfg.get("transition_s", 0.25))
    holds = [float(it.get("hold_s", hold)) for it in items]
    grid_hold = float(cfg.get("summary", {}).get("hold_s", 2.8))
    scenes = []
    t = 0.0
    for i, it in enumerate(items):
        scenes.append({"kind": "item", "idx": i, "start": t, "dur": holds[i]})
        t += holds[i]
    summ = cfg.get("summary", {})
    if summ.get("enabled", True):
        scenes.append({"kind": "grid", "idx": -1, "start": t, "dur": grid_hold})
        t += grid_hold
    total = t
    # transitions are centred on each scene boundary
    trans_list = []
    for s in scenes[1:]:
        trans_list.append({"t0": s["start"] - trans / 2, "t1": s["start"] + trans / 2, "to": s})
    # card pop times: first card pops at pop_delay; later cards pop right after the whip lands
    pop_delay = float(cfg.get("pop_delay_s", 0.18))
    pops = []
    for j, s in enumerate(scenes):
        land = s["start"] if j == 0 else s["start"] + trans / 2
        if s["kind"] == "item":
            s["pop_t"] = land + pop_delay if j else pop_delay
            pops.append(s["pop_t"])
        else:
            stag = float(summ.get("stagger_s", 0.11))
            s["pop_t"] = land + 0.08
            for i in range(len(items)):
                pops.append(s["pop_t"] + i * stag)
    whooshes = [(tr["t0"] + tr["t1"]) / 2 for tr in trans_list]
    return scenes, trans_list, pops, whooshes, total, trans


# ------------------------------------------------------------------ render
def render(cfg, out, args):
    aspect = args.aspect or cfg.get("aspect", "9:16")
    W, H = (1080, 1920) if aspect == "9:16" else (1920, 1080)
    if cfg.get("size"):
        W, H = cfg["size"]
    fps = int(args.fps or cfg.get("fps", 30))
    base_dir = os.path.dirname(os.path.abspath(args.config))
    items = cfg["items"]
    accent = hex_rgb(cfg.get("accent", "#F2C879"))
    badge_style = cfg.get("badge_style", "star")
    direction = cfg.get("whip_direction", "horizontal")
    media = [Media(p if os.path.isabs(p) else os.path.join(base_dir, p), W, H)
             for p in [it["media"] for it in items]]

    scenes, trans_list, pops, whooshes, total, trans = build_timeline(cfg, fps)
    n_frames = int(round(total * fps))

    portrait = H > W
    if portrait:
        card_w, card_h = int(W * 0.86), int(H * 0.112)
        card_y = int(H * float(cfg.get("card_y", 0.70)))
    else:
        card_w, card_h = int(W * 0.50), int(H * 0.19)
        card_y = int(H * float(cfg.get("card_y", 0.70)))
    card_x = (W - card_w) // 2
    radius = int(cfg.get("radius", 30 if portrait else 28))
    fonts = (load_font(int(card_h * 0.30), "Bold"),
             load_font(int(card_h * 0.19), "Medium", FONT_REG_CANDIDATES),
             load_font(int(card_h * 0.21), "SemiBold"))

    # summary grid geometry
    n = len(items)
    summ = cfg.get("summary", {})
    cols = int(summ.get("columns", 2))
    rows = int(math.ceil(n / cols))
    show_thumbs = bool(summ.get("thumbnails", True))
    if portrait:
        g_w = int(W * 0.43)
        g_h = int(H * 0.078)
        gap_x, gap_y = int(W * 0.035), int(H * 0.030)
        thumb_over = int(g_h * 0.95) if show_thumbs else 0
    else:
        g_w = int(W * 0.40)
        g_h = int(H * 0.15)
        gap_x, gap_y = int(W * 0.03), int(H * 0.05)
        thumb_over = 0
    cell_h = g_h + thumb_over
    grid_w = cols * g_w + (cols - 1) * gap_x
    grid_h = rows * cell_h + (rows - 1) * gap_y
    gx0 = (W - grid_w) // 2
    gy0 = int(H * (0.52 if portrait else 0.5) - grid_h / 2) + (thumb_over // 2)
    title_text = summ.get("title", "")
    gfonts = (load_font(int(g_h * (0.27 if portrait else 0.28)), "Bold"),
              load_font(int(g_h * (0.18 if portrait else 0.19)), "Medium", FONT_REG_CANDIDATES),
              load_font(int(g_h * 0.20), "SemiBold"))
    f_head = load_font(int(H * (0.034 if portrait else 0.05)), "Bold")

    def scene_frame(scene, t_local):
        if scene["kind"] == "item":
            i = scene["idx"]
            it = items[i]
            bg = media[i].get(t_local + float(it.get("media_start", 0.0)), scene["dur"],
                              kb=float(it.get("ken_burns", 0.06)))
            pt = scene["pop_t"] - scene["start"]
            s, dy, op = spring_pop(t_local - pt, float(cfg.get("pop_dur_s", 0.42)))
            if t_local >= pt:
                bg = draw_glass_card(bg, (card_x, card_y + int(dy * card_h * 0.45), card_w, card_h), radius,
                                     it.get("title", ""), it.get("subtitle", ""), it.get("badge", ""),
                                     accent, fonts, alpha=op, scale=s, badge_style=badge_style,
                                     fill_a=float(cfg.get("fill_alpha", 0.68)))
            return bg
        # grid scene: darkened blurred backdrop from the last item
        bg = media[-1].get(scene["dur"] * 0.5, scene["dur"], kb=0.0)
        bg = bg.filter(ImageFilter.GaussianBlur(28))
        arr = np.asarray(bg, dtype=np.float32) * float(summ.get("backdrop_dim", 0.42))
        bg = Image.fromarray(arr.astype(np.uint8))
        if title_text:
            ov = bg.convert("RGBA")
            ImageDraw.Draw(ov).text((W / 2, gy0 - thumb_over - int(H * 0.045)), title_text, font=f_head,
                                    fill=(255, 255, 255, 240), anchor="mm")
            bg = ov.convert("RGB")
        stag = float(summ.get("stagger_s", 0.11))
        for i, it in enumerate(items):
            r, c = divmod(i, cols)
            x = gx0 + c * (g_w + gap_x)
            y = gy0 + r * (cell_h + gap_y) + thumb_over
            pt = scene["pop_t"] - scene["start"] + i * stag
            s, dy, op = spring_pop(t_local - pt, float(cfg.get("pop_dur_s", 0.42)))
            if t_local < pt:
                continue
            yy = y + int(dy * g_h * 0.5)
            if portrait and show_thumbs:
                # thumbnail tile peeking above the card (reference look)
                ts = int(thumb_over * 1.05)
                sc, _, _ = s, dy, op
                tsz = max(2, int(ts * s))
                th = cover(media[i].thumb(), tsz, tsz, 1.15).convert("RGBA")
                th.putalpha(Image.fromarray((np.asarray(rounded_mask(tsz, tsz, int(tsz * 0.22))) * op).astype(np.uint8)))
                tmp = bg.convert("RGBA")
                tmp.alpha_composite(th, (int(x + g_w / 2 - tsz / 2), int(yy - tsz * 0.86)))
                bg = tmp.convert("RGB")
            bg = draw_glass_card(bg, (x, yy, g_w, g_h), int(radius * 0.8), it.get("title", ""),
                                 it.get("subtitle", ""), it.get("badge", ""), accent, gfonts,
                                 alpha=op, scale=s, badge_style=badge_style,
                                 thumb=(media[i].thumb() if (show_thumbs and not portrait) else None),
                                 fill_a=float(cfg.get("fill_alpha", 0.68)), compact=True)
        return bg

    def frame_at(t):
        # find active transition
        for tr in trans_list:
            if tr["t0"] <= t < tr["t1"]:
                p = (t - tr["t0"]) / trans
                e = whip_ease(p)
                to_scene = tr["to"]
                j = scenes.index(to_scene)
                fr_scene = scenes[j - 1]
                a = scene_frame(fr_scene, t - fr_scene["start"])
                b = scene_frame(to_scene, t - to_scene["start"])
                # velocity for blur ~ derivative of ease
                dp = 1.0 / (trans * fps)
                vel = abs(whip_ease(min(1, p + dp)) - whip_ease(max(0, p - dp))) / 2
                canvas = Image.new("RGB", (W, H))
                if direction == "vertical":
                    off = int(round(e * H))
                    canvas.paste(a, (0, -off))
                    canvas.paste(b, (0, H - off))
                    return directional_blur(canvas, 0, vel * H * 0.9)
                off = int(round(e * W))
                canvas.paste(a, (-off, 0))
                canvas.paste(b, (W - off, 0))
                return directional_blur(canvas, vel * W * 0.9, 0)
        cur = scenes[0]
        for s in scenes:
            if t >= s["start"]:
                cur = s
        return scene_frame(cur, t - cur["start"])

    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    tmp_v = out + ".video-only.mp4"
    proc = subprocess.Popen(["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                             "-s", f"{W}x{H}", "-r", str(fps), "-i", "pipe:0", "-c:v", "libx264",
                             "-crf", str(cfg.get("crf", 17)), "-preset", "medium", "-pix_fmt", "yuv420p",
                             tmp_v], stdin=subprocess.PIPE)
    kf_times = [float(v) for v in args.keyframe_times.split(",")] if args.keyframe_times else None
    kf = {}
    for fi in range(n_frames):
        t = fi / fps
        img = frame_at(t)
        proc.stdin.write(img.tobytes())
        if kf_times:
            for kt in kf_times:
                if kt not in kf and t >= kt - 1e-6:
                    kf[kt] = img.copy()
    proc.stdin.close()
    if proc.wait() != 0:
        raise RuntimeError("video encode failed")

    # ---------------- audio
    wav = out + ".mix.wav"
    audio_info = build_audio(cfg, args, total, pops, whooshes, wav, base_dir)
    master = out + ".master.wav"
    ln = loudnorm(wav, master, float(cfg.get("target_lufs", -14.0)))
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", tmp_v, "-i", master, "-map", "0:v:0", "-map", "1:a:0",
                        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-shortest",
                        "-movflags", "+faststart", out])
    if r.returncode != 0:
        raise RuntimeError("mux failed")
    if args.keep_stems:
        pass
    else:
        for f in (tmp_v, wav, master):
            if os.path.exists(f):
                os.remove(f)
    if args.keyframes and kf_times:
        sheet = contact(kf_times, kf, args.kf_cols)
        sheet.save(args.keyframes, quality=92)
    return {"out": out, "size": [W, H], "fps": fps, "frames": n_frames, "duration_s": round(total, 3),
            "card_pop_times_s": [round(p, 3) for p in pops], "whip_times_s": [round(w, 3) for w in whooshes],
            **audio_info, **ln}


def contact(times, imgs, cols):
    cols = int(cols or 3)
    ims = [imgs[t] for t in times if t in imgs]
    w, h = ims[0].size
    tw = 540 if h > w else 640
    th = int(tw * h / w)
    rows = math.ceil(len(ims) / cols)
    sheet = Image.new("RGB", (cols * tw, rows * th), (0, 0, 0))
    d = ImageDraw.Draw(sheet)
    f = load_font(34, "Bold")
    for k, (t, im) in enumerate(zip(times, ims)):
        r, c = divmod(k, cols)
        sheet.paste(im.resize((tw, th), Image.LANCZOS), (c * tw, r * th))
        d.text((c * tw + 14, r * th + 12), f"{t:.2f}s", font=f, fill=(255, 80, 80))
    return sheet


# ------------------------------------------------------------------ audio
def write_wav(path, x):
    x = np.clip(x, -1, 1)
    with wave.open(path, "wb") as w:
        w.setnchannels(2 if x.ndim == 2 else 1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((x * 32767).astype(np.int16).tobytes())


def read_audio(path, dur=None):
    cmd = ["ffmpeg", "-v", "error", "-i", path, "-ac", "2", "-ar", str(SR), "-f", "f32le", "-"]
    raw = subprocess.run(cmd, capture_output=True).stdout
    return np.frombuffer(raw, dtype=np.float32).reshape(-1, 2).copy()


def sfx_pop(rng):
    n = int(0.16 * SR)
    t = np.arange(n) / SR
    f = 520 * np.exp(-t * 22) + 180
    body = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 34)
    click = rng.standard_normal(n) * np.exp(-t * 260) * 0.5
    tick = np.sin(2 * np.pi * 2400 * t) * np.exp(-t * 120) * 0.25
    x = body * 0.9 + click + tick
    return x / np.max(np.abs(x)) * 0.8


def sfx_whoosh(rng, dur=0.34):
    n = int(dur * SR)
    t = np.arange(n) / SR
    noise = rng.standard_normal(n)
    # sweeping band-pass via STFT-free simple approach: mix modulated filtered noise
    spec = np.fft.rfft(noise)
    freqs = np.fft.rfftfreq(n, 1 / SR)
    out = np.zeros(n)
    chunks = 12
    for c in range(chunks):
        a, b = int(c * n / chunks), int((c + 1) * n / chunks)
        p = (c + 0.5) / chunks
        centre = 400 + 3200 * math.sin(math.pi * p)  # rises then falls
        g = np.exp(-0.5 * (np.log(np.maximum(freqs, 1) / centre) / 0.45) ** 2)
        seg = np.fft.irfft(spec * g, n)
        w = np.zeros(n)
        w[a:b] = 1
        # crossfade windows
        w = np.convolve(w, np.hanning(int(n / chunks) | 1), "same")
        out += seg * w
    env = np.sin(np.pi * np.clip(t / dur, 0, 1)) ** 1.6
    x = out * env
    return x / (np.max(np.abs(x)) + 1e-9) * 0.75


def music_bed(dur, bpm=112.0, seed=7):
    rng = np.random.default_rng(seed)
    n = int(dur * SR) + SR
    t = np.arange(n) / SR
    x = np.zeros(n)
    beat = 60.0 / bpm
    # chord progression (minor, moody): Am - F - C - G roots
    roots = [55.0, 43.65, 65.41, 49.0]
    bar = beat * 4
    # kick
    k = 0
    while k * beat < dur + 0.5:
        s = int(k * beat * SR)
        L = int(0.28 * SR)
        tt = np.arange(L) / SR
        f = 48 + 110 * np.exp(-tt * 30)
        kick = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-tt * 11)
        x[s:s + L] += kick[:max(0, min(L, n - s))] * 0.9
        k += 1
    # hats on 8ths
    k = 0
    while k * beat / 2 < dur + 0.5:
        s = int(k * beat / 2 * SR)
        L = int(0.05 * SR)
        tt = np.arange(L) / SR
        hat = rng.standard_normal(L) * np.exp(-tt * 90) * (0.22 if k % 2 else 0.12)
        x[s:s + L] += hat[:max(0, min(L, n - s))]
        k += 1
    # claps on 2 and 4
    k = 1
    while k * beat < dur + 0.5:
        s = int(k * beat * SR)
        L = int(0.16 * SR)
        tt = np.arange(L) / SR
        clap = rng.standard_normal(L) * np.exp(-tt * 28) * 0.28
        x[s:s + L] += clap[:max(0, min(L, n - s))]
        k += 2
    # pulsing bass (8th notes) + pad
    step = beat / 2
    k = 0
    while k * step < dur + 0.5:
        s = int(k * step * SR)
        root = roots[int(k * step / bar) % len(roots)]
        L = int(step * 0.9 * SR)
        tt = np.arange(L) / SR
        bass = (np.sin(2 * np.pi * root * tt) + 0.35 * np.sin(4 * np.pi * root * tt)) * np.exp(-tt * 5) * 0.45
        x[s:s + L] += bass[:max(0, min(L, n - s))]
        k += 1
    pad = np.zeros(n)
    for b in range(int(dur / bar) + 2):
        root = roots[b % len(roots)]
        s, e = int(b * bar * SR), min(n, int((b + 1) * bar * SR))
        if e <= s:
            continue
        tt = np.arange(e - s) / SR
        env = np.minimum(1, tt / 0.3) * np.minimum(1, (tt[-1] - tt) / 0.3 + 0.2)
        chord = sum(np.sin(2 * np.pi * root * m * 2 * tt + ph) for m, ph in ((2.0, 0), (2.378, 1.0), (3.0, 2.0), (4.0, 0.5)))
        pad[s:e] += chord * env * 0.05
    x += pad
    x = x[:int(dur * SR)]
    # fade out last 0.6 s
    fo = int(0.6 * SR)
    x[-fo:] *= np.linspace(1, 0, fo)
    x /= np.max(np.abs(x)) + 1e-9
    # stereo widen slightly
    return np.stack([x, np.roll(x, 60)], 1)


def envelope(x, win=int(0.03 * SR)):
    m = np.abs(x).max(axis=1) if x.ndim == 2 else np.abs(x)
    k = np.ones(win) / win
    return np.convolve(m, k, "same")


def build_audio(cfg, args, total, pops, whooshes, out, base_dir):
    rng = np.random.default_rng(3)
    n = int(round(total * SR))
    acfg = cfg.get("audio", {})
    # music
    mpath = args.music or acfg.get("music")
    if mpath:
        m = read_audio(mpath if os.path.isabs(mpath) else os.path.join(base_dir, mpath))
        ms = float(acfg.get("music_start_s", 0.0))
        m = m[int(ms * SR):]
        if len(m) < n:
            m = np.vstack([m] * (n // max(1, len(m)) + 1))
        music = m[:n]
        music = music / (np.max(np.abs(music)) + 1e-9)
        fo = int(0.6 * SR)
        music[-fo:] *= np.linspace(1, 0, fo)[:, None]
    else:
        music = music_bed(total, float(acfg.get("bpm", 112)))[:n]
    music = music * float(acfg.get("music_gain", 0.55))

    # sfx
    sfx = np.zeros(n)
    pop = sfx_pop(rng)
    for p in pops:
        s = int(round(p * SR))
        e = min(n, s + len(pop))
        if s < n:
            sfx[s:e] += pop[:e - s] * float(acfg.get("pop_gain", 0.55))
    wh = sfx_whoosh(rng, float(cfg.get("transition_s", 0.25)) + 0.10)
    for wctr in whooshes:
        s = int(round((wctr - len(wh) / SR / 2) * SR))
        a = max(0, s)
        b = min(n, s + len(wh))
        if b > a:
            sfx[a:b] += wh[a - s:b - s] * float(acfg.get("whoosh_gain", 0.6))
    sfx2 = np.stack([sfx, sfx], 1)

    # VO
    vpath = args.vo or cfg.get("vo_file") or acfg.get("vo_file")
    vo = np.zeros((n, 2), dtype=np.float32)
    duck_db = 0.0
    if vpath:
        v = read_audio(vpath if os.path.isabs(vpath) else os.path.join(base_dir, vpath))
        vs = int(float(acfg.get("vo_start_s", 0.0)) * SR)
        seg = v[:max(0, n - vs)]
        vo[vs:vs + len(seg)] = seg
        vo = vo / (np.max(np.abs(vo)) + 1e-9) * float(acfg.get("vo_gain", 0.9))
        env = envelope(vo)
        thr = 0.02
        active = (env > thr).astype(np.float32)
        # smooth attack/release
        sm = np.copy(active)
        a_att, a_rel = math.exp(-1 / (0.05 * SR)), math.exp(-1 / (0.35 * SR))
        for i in range(1, n):
            coef = a_att if active[i] > sm[i - 1] else a_rel
            sm[i] = coef * sm[i - 1] + (1 - coef) * active[i]
        duck_db = float(acfg.get("duck_db", 9.0))
        music = music * (10 ** (-duck_db * sm / 20))[:, None]
    mix = music + sfx2 + vo
    peak = np.max(np.abs(mix))
    if peak > 0.98:
        mix *= 0.98 / peak
    write_wav(out, mix)
    return {"music": mpath or "procedural groove", "vo": vpath or None, "duck_db": duck_db}


def loudnorm(src, dst, target=-14.0):
    p1 = subprocess.run(["ffmpeg", "-v", "info", "-i", src, "-af",
                         f"loudnorm=I={target}:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"],
                        capture_output=True, text=True).stderr
    js = json.loads(p1[p1.rindex("{"):p1.rindex("}") + 1])
    af = (f"loudnorm=I={target}:TP=-1.5:LRA=11:measured_I={js['input_i']}:measured_TP={js['input_tp']}:"
          f"measured_LRA={js['input_lra']}:measured_thresh={js['input_thresh']}:offset={js['target_offset']}:"
          f"linear=true:print_format=json")
    # AAC encoding can push inter-sample peaks over 0 dBFS; cap true peak at about -1.5 dBFS.
    af += ",aresample=192000,alimiter=limit=0.79:attack=1:release=60:level=disabled,aresample=48000"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", src, "-af", af, "-ar", str(SR), dst], check=True)
    p3 = subprocess.run(["ffmpeg", "-v", "info", "-i", dst, "-af", "ebur128=peak=true", "-f", "null", "-"],
                        capture_output=True, text=True).stderr
    I = None
    for line in p3.splitlines():
        if line.strip().startswith("I:"):
            I = float(line.split()[1])
    return {"integrated_lufs": I}


def main():
    ap = argparse.ArgumentParser(description="Dark glassmorphism spring-pop cards + whip-pan reel template")
    ap.add_argument("config", help="JSON config (see sovyre_example.json)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--aspect", choices=["9:16", "16:9"], default=None)
    ap.add_argument("--fps", type=int, default=None)
    ap.add_argument("--music", default=None, help="music bed file (default: built-in procedural groove)")
    ap.add_argument("--vo", default=None, help="spoken voiceover WAV/MP3 (music ducks under it)")
    ap.add_argument("--keyframes", default=None, help="contact sheet jpg of --keyframe-times")
    ap.add_argument("--keyframe-times", default=None, help="comma list of seconds for --keyframes")
    ap.add_argument("--kf-cols", type=int, default=3)
    ap.add_argument("--keep-stems", action="store_true")
    args = ap.parse_args()
    cfg = json.load(open(args.config, encoding="utf-8"))
    info = render(cfg, args.out, args)
    print(json.dumps(info, indent=1))


if __name__ == "__main__":
    sys.exit(main())
