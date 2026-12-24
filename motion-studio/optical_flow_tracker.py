#!/usr/bin/env python3
"""
optical_flow_tracker.py - pin HUD product callouts onto real hand-held footage.

Pipeline (per anchor):
  1. Pyramidal Lucas-Kanade optical flow (cv2.goodFeaturesToTrack + cv2.calcOpticalFlowPyrLK)
     with a forward-backward consistency check; anchor motion comes from a RANSAC
     similarity fit (falls back to median displacement). Features are re-seeded around the
     current anchor whenever surviving points drop below --min-points.
  2. Drift lock: LK alone slides on low-texture / rotating glass (measured on handheld
     hand-held glass clip: pure LK left the dog etch by ~250 px mid-clip). An appearance
     lock (cv2.TrackerMIL, seeded on the anchor box in frame 0) follows the same spot; when
     the LK anchor disagrees with the lock by more than --drift-frac of the box, the anchor
     snaps back to the lock and LK features are re-seeded there. --no-drift-lock = pure LK.
  3. Offline smoothing: jump rejection (short excursions that snap back) + Savitzky-Golay
     (pure numpy) or EMA (--smooth ema) so callouts sit locked instead of jittering.

Outputs tracks.json: per frame pixel + normalized (0-1) anchor xy, anchor bbox, raw LK xy,
visibility/confidence, status; plus width/height/fps.
Optional --render-overlay writes an MP4 with a crisp HUD callout (anchor dot + leader line +
pill label) and keeps the source audio. Optional --keyframes writes a 4-frame 2x2 sheet.

Examples:
  python3 optical_flow_tracker.py clip.mov --anchor "11 OZ HEAVY BASE / LASER-ETCHED:0.42:0.47" \
      --out-json tracks.json --render-overlay tracked-callout.mp4 --keyframes tracked-keyframes.jpg
  python3 optical_flow_tracker.py clip.mov --anchor "DOG ETCH:454:902:px" --box 300x300 --out-json tracks.json
"""
import argparse
import json
import os
import subprocess
import sys

import cv2
import numpy as np

LK = dict(winSize=(21, 21), maxLevel=3,
          criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 0.01))

INK = (12, 14, 16)       # #100E0C
COPPER = (86, 154, 201)  # #C99A56
CREAM = (222, 236, 244)  # #F4ECDE


# ----------------------------------------------------------------- helpers
def probe_rotation(path):
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                              "stream_side_data=rotation", "-of", "json", path],
                             capture_output=True, text=True, timeout=30).stdout
        for sd in json.loads(out)["streams"][0].get("side_data_list", []):
            if "rotation" in sd:
                return int(sd["rotation"])
    except Exception:
        pass
    return 0


def open_frames(path):
    """Decode all frames in display orientation (handles phone rotation metadata)."""
    rot = probe_rotation(path)
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        raise RuntimeError(f"cannot open video: {path}")
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
    cap.set(cv2.CAP_PROP_ORIENTATION_AUTO, 0)  # decode raw, rotate ourselves deterministically
    raw_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    raw_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    frames = []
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
        frames.append(f)
    cap.release()
    if not frames:
        raise RuntimeError(f"no frames decoded: {path}")
    return frames, fps, rot


def savgol(y, win, order=2):
    n = len(y)
    if n < 5 or win < 3:
        return np.asarray(y, float).copy()
    win = min(win, n if n % 2 == 1 else n - 1)
    if win % 2 == 0:
        win -= 1
    if win <= order:
        return np.asarray(y, float).copy()
    h = win // 2
    x = np.arange(-h, h + 1, dtype=float)
    A = np.vander(x, order + 1, increasing=True)
    coef = np.linalg.pinv(A)[0]  # smoothing row: value of fitted polynomial at centre
    y = np.asarray(y, float)
    yp = np.concatenate([y[h:0:-1], y, y[-2:-h - 2:-1]])
    return np.convolve(yp, coef[::-1], mode="valid")


def ema_bidir(y, alpha):
    y = np.asarray(y, float)
    f = y.copy()
    for i in range(1, len(y)):
        f[i] = alpha * y[i] + (1 - alpha) * f[i - 1]
    b = f.copy()
    for i in range(len(y) - 2, -1, -1):
        b[i] = alpha * f[i] + (1 - alpha) * b[i + 1]
    return b


def reject_jumps(p, k=2, tol=None):
    """Replace short (<=k frame) excursions that jump away and snap back."""
    p = p.copy()
    n = len(p)
    if tol is None:
        step = np.linalg.norm(np.diff(p, axis=0), axis=1) if n > 1 else np.array([0.0])
        tol = max(6.0, 4.0 * float(np.median(step)))
    i = 1
    while i < n - 1:
        fixed = False
        for L in range(1, k + 1):
            j = i + L - 1
            if j + 1 >= n:
                break
            if np.linalg.norm(p[i] - p[i - 1]) > tol and np.linalg.norm(p[j + 1] - p[i - 1]) <= tol:
                for m in range(i, j + 1):
                    a = (m - i + 1) / (L + 1)
                    p[m] = (1 - a) * p[i - 1] + a * p[j + 1]
                i = j + 1
                fixed = True
                break
        if not fixed:
            i += 1
    return p


def seed_features(gray, cx, cy, bw, bh, max_corners=60):
    h, w = gray.shape[:2]
    x0, y0 = max(0, int(cx - bw / 2)), max(0, int(cy - bh / 2))
    x1, y1 = min(w, int(cx + bw / 2)), min(h, int(cy + bh / 2))
    if x1 - x0 < 12 or y1 - y0 < 12:
        return np.empty((0, 1, 2), np.float32)
    pts = cv2.goodFeaturesToTrack(gray[y0:y1, x0:x1], maxCorners=max_corners, qualityLevel=0.01,
                                  minDistance=6, blockSize=7)
    if pts is None:
        return np.empty((0, 1, 2), np.float32)
    pts = pts.reshape(-1, 2)
    pts[:, 0] += x0
    pts[:, 1] += y0
    return pts.reshape(-1, 1, 2).astype(np.float32)


def parse_anchor(spec, W, H):
    parts = spec.split(":")
    unit = "norm"
    if parts[-1].lower() == "px":
        unit = "px"
        parts = parts[:-1]
    if len(parts) < 3:
        raise ValueError(f"anchor must be 'LABEL:x:y[:px]', got {spec}")
    label = ":".join(parts[:-2]).strip()
    x, y = float(parts[-2]), float(parts[-1])
    if unit == "norm":
        x, y = x * W, y * H
    return label, float(x), float(y)


# ----------------------------------------------------------------- tracking
def track_anchor(frames, grays, label, ax, ay, bw, bh, args, lock_scale=1.0):
    n = len(frames)
    H, W = grays[0].shape
    use_lock = (not args.no_drift_lock) and hasattr(cv2, "TrackerMIL")
    lock = None
    if use_lock:
        lock = cv2.TrackerMIL_create() if hasattr(cv2, "TrackerMIL_create") else cv2.TrackerMIL.create()
        ls = lock_scale
        small0 = frames[0] if ls == 1.0 else cv2.resize(frames[0], None, fx=ls, fy=ls, interpolation=cv2.INTER_AREA)
        sw, sh = small0.shape[1], small0.shape[0]
        lbw, lbh = max(24, int(round(bw * ls))), max(24, int(round(bh * ls)))
        x0 = int(np.clip(round(ax * ls - lbw / 2), 0, sw - lbw))
        y0 = int(np.clip(round(ay * ls - lbh / 2), 0, sh - lbh))
        lock.init(small0, (x0, y0, lbw, lbh))

    pts = seed_features(grays[0], ax, ay, bw, bh)
    anchor = np.array([ax, ay], float)
    drift_px = args.drift_frac * max(bw, bh)
    recs = [dict(lk=anchor.copy(), lock=anchor.copy(), fused=anchor.copy(), inliers=int(len(pts)),
                 fb=1.0, status="init", reseeds=0, corrections=0)]
    reseeds = corrections = 0

    for i in range(1, n):
        status = "tracked"
        if len(pts) < args.min_points:
            pts = seed_features(grays[i - 1], anchor[0], anchor[1], bw, bh)
            reseeds += 1
            status = "reseed"
        inliers, fb_ratio = 0, 0.0
        if len(pts) > 0:
            nxt, st1, _ = cv2.calcOpticalFlowPyrLK(grays[i - 1], grays[i], pts, None, **LK)
            bwd, st2, _ = cv2.calcOpticalFlowPyrLK(grays[i], grays[i - 1], nxt, None, **LK)
            fb = np.linalg.norm(pts.reshape(-1, 2) - bwd.reshape(-1, 2), axis=1)
            good = (st1.ravel() == 1) & (st2.ravel() == 1) & (fb < args.fb_thresh)
            gp = pts.reshape(-1, 2)[good]
            gn = nxt.reshape(-1, 2)[good]
            inliers = int(good.sum())
            fb_ratio = float(good.mean())
        if inliers >= 3:
            M = None
            if inliers >= 4:
                M, _ = cv2.estimateAffinePartial2D(gp, gn, method=cv2.RANSAC, ransacReprojThreshold=2.5)
            if M is not None:
                anchor = M[:, :2] @ anchor + M[:, 2]
            else:
                anchor = anchor + np.median(gn - gp, axis=0)
            pts = gn.reshape(-1, 1, 2).astype(np.float32)
        else:
            status = "lk_lost"
            pts = np.empty((0, 1, 2), np.float32)
        lk_anchor = anchor.copy()

        lock_c = None
        if lock is not None:
            fi = frames[i] if lock_scale == 1.0 else cv2.resize(frames[i], None, fx=lock_scale, fy=lock_scale,
                                                                interpolation=cv2.INTER_AREA)
            ok, b = lock.update(fi)
            if ok:
                lock_c = np.array([(b[0] + b[2] / 2.0) / lock_scale, (b[1] + b[3] / 2.0) / lock_scale])
        if lock_c is not None:
            if status == "lk_lost" or np.linalg.norm(anchor - lock_c) > drift_px:
                anchor = lock_c.copy()
                pts = seed_features(grays[i], anchor[0], anchor[1], bw, bh)
                corrections += 1
                status = "drift_corrected" if status != "lk_lost" else "lk_lost_relocked"
        elif len(pts) < args.min_points:
            pts = seed_features(grays[i], anchor[0], anchor[1], bw, bh)
            reseeds += 1

        anchor[0] = float(np.clip(anchor[0], 0, W - 1))
        anchor[1] = float(np.clip(anchor[1], 0, H - 1))
        recs.append(dict(lk=lk_anchor, lock=lock_c, fused=anchor.copy(), inliers=inliers, fb=fb_ratio,
                         status=status, reseeds=reseeds, corrections=corrections))
    return recs, dict(reseeds=reseeds, drift_corrections=corrections, drift_lock=use_lock)


def consensus(runs, scales, args):
    """Per frame: candidates = each lock position (fallback fused). If candidates agree, use their median;
    otherwise keep the candidate closest to the previous output (a lock that slipped to the glass edge
    disagrees with the others). With --no-drift-lock there is one run and its fused LK track is used."""
    base_recs, base_info = runs[0]
    info = dict(base_info)
    info["lock_scales"] = scales
    if len(runs) == 1 or args.no_drift_lock:
        return base_recs, info
    n = len(base_recs)
    out = []
    prev = base_recs[0]["fused"].copy()
    disagree = 0
    thr = args.consensus_frac * 300.0
    for i in range(n):
        cands = []
        for (recs, _), ls in zip(runs, scales):
            r = recs[i]
            cands.append(r["lock"] if r["lock"] is not None else r["fused"])
        cands = [np.asarray(c, float) for c in cands]
        dmax = max(np.linalg.norm(a - b) for a in cands for b in cands)
        if i == 0 or dmax <= thr:
            pos = np.median(np.stack(cands), axis=0)
            status = base_recs[i]["status"]
        else:
            pos = min(cands, key=lambda c: np.linalg.norm(c - prev))
            status = "consensus_pick"
            disagree += 1
        r0 = dict(base_recs[i])
        r0["fused"] = np.asarray(pos, float)
        if i > 0 and status == "consensus_pick":
            r0["status"] = status
        out.append(r0)
        prev = np.asarray(pos, float)
    info["consensus_disagreements"] = disagree
    info["drift_corrections"] = sum(ri["drift_corrections"] for _, ri in runs)
    return out, info


def smooth_track(recs, args):
    fused = np.array([r["fused"] for r in recs])
    p = reject_jumps(fused, k=2) if not args.no_jump_reject else fused
    if args.smooth == "none":
        s = p
    elif args.smooth == "ema":
        s = np.stack([ema_bidir(p[:, 0], args.ema_alpha), ema_bidir(p[:, 1], args.ema_alpha)], 1)
    else:
        s = np.stack([savgol(p[:, 0], args.sg_window), savgol(p[:, 1], args.sg_window)], 1)
    return fused, s


# ----------------------------------------------------------------- overlay
def draw_pill(img, text, x, y, scale, thick):
    font = cv2.FONT_HERSHEY_DUPLEX
    (tw, th), base = cv2.getTextSize(text, font, scale, thick)
    pad_x, pad_y = int(22 * scale / 0.8), int(16 * scale / 0.8)
    w, h = tw + 2 * pad_x, th + base + 2 * pad_y
    r = h // 2
    x = int(np.clip(x, 8, img.shape[1] - w - 8))
    y = int(np.clip(y, 8, img.shape[0] - h - 8))
    ov = img.copy()
    cv2.rectangle(ov, (x + r, y), (x + w - r, y + h), INK, -1)
    cv2.circle(ov, (x + r, y + r), r, INK, -1, cv2.LINE_AA)
    cv2.circle(ov, (x + w - r, y + r), r, INK, -1, cv2.LINE_AA)
    cv2.addWeighted(ov, 0.82, img, 0.18, 0, img)
    cv2.line(img, (x + r, y), (x + w - r, y), COPPER, 2, cv2.LINE_AA)
    cv2.line(img, (x + r, y + h), (x + w - r, y + h), COPPER, 2, cv2.LINE_AA)
    cv2.ellipse(img, (x + r, y + r), (r, r), 0, 90, 270, COPPER, 2, cv2.LINE_AA)
    cv2.ellipse(img, (x + w - r, y + r), (r, r), 0, -90, 90, COPPER, 2, cv2.LINE_AA)
    cv2.putText(img, text, (x + pad_x, y + pad_y + th), font, scale, CREAM, thick, cv2.LINE_AA)
    return x, y, w, h


def draw_callout(frame, items, side_pref):
    img = frame.copy()
    H, W = img.shape[:2]
    scale = max(0.6, W / 1080.0 * 0.95)
    thick = 2 if W >= 900 else 1
    for label, (ax, ay), side in items:
        ax, ay = int(round(ax)), int(round(ay))
        font = cv2.FONT_HERSHEY_DUPLEX
        (tw, th), base = cv2.getTextSize(label, font, scale, thick)
        pw = tw + 2 * int(22 * scale / 0.8)
        ph = th + base + 2 * int(16 * scale / 0.8)
        s = side if side else side_pref
        if s == "auto":
            s = "left" if ax > W * 0.55 else "right"
        dx = int(W * 0.10)
        dy = int(H * 0.13)
        if s == "right":
            px = ax + dx
            if px + pw > W - 16:
                s = "left"
        if s == "left":
            px = ax - dx - pw
            if px < 16:
                px = ax + dx
                s = "right"
        py = ay - dy - ph // 2
        if py < 16:
            py = ay + dy - ph // 2
        bx, by, bw_, bh_ = draw_pill(img, label, px, py, scale, thick)
        # leader: always lands on the OUTER pill border (never enters the pill / crosses text).
        # Pick the border side facing the anchor: bottom/top when the anchor sits under/over the
        # pill, else the left/right side. The last segment meets that border perpendicular, and
        # the stroke end stops half the outline width outside it so nothing crosses the rim.
        L, T, R, B = bx, by, bx + bw_, by + bh_
        rr = bh_ / 2.0
        pad = 3.5  # INK outline is 6 px wide -> half width + AA margin
        if ay >= B + 16:
            face = "bottom"
        elif ay <= T - 16:
            face = "top"
        elif ax >= (L + R) / 2.0:
            face = "right"
        else:
            face = "left"
        gap = max(18.0, 0.35 * abs((ay - B) if face == "bottom" else (T - ay) if face == "top" else 0) )
        if face in ("bottom", "top"):
            ex = float(np.clip(ax, L + rr, R - rr))
            if face == "bottom":
                ey, kx, ky = B + pad, ex, B + pad + max(gap, 0.45 * (ay - B))
            else:
                ey, kx, ky = T - pad, ex, T - pad - max(gap, 0.45 * (T - ay))
            ky = float(np.clip(ky, min(ay, ky), max(ay, ky)))
        else:
            ey = float(by + bh_ // 2)
            if face == "right":
                ex = R + pad
                kx = max(ex + 18.0, ex + 0.55 * (ax - ex))
            else:
                ex = L - pad
                kx = min(ex - 18.0, ex - 0.55 * (ex - ax))
            ky = ey
        ang = np.arctan2(ky - ay, kx - ax)
        sx, sy = ax + 16 * np.cos(ang), ay + 16 * np.sin(ang)
        pts = [(int(round(sx)), int(round(sy))), (int(round(kx)), int(round(ky))), (int(round(ex)), int(round(ey)))]
        for col, wdt in ((INK, 6), (COPPER, 3)):
            cv2.line(img, pts[0], pts[1], col, wdt, cv2.LINE_AA)
            cv2.line(img, pts[1], pts[2], col, wdt, cv2.LINE_AA)
        cv2.circle(img, (ax, ay), 15, INK, 3, cv2.LINE_AA)
        cv2.circle(img, (ax, ay), 13, COPPER, 3, cv2.LINE_AA)
        cv2.circle(img, (ax, ay), 5, CREAM, -1, cv2.LINE_AA)
    return img


def write_overlay(src, frames, per_frame_items, fps, out, side_pref, crf):
    H, W = frames[0].shape[:2]
    tmp = out + ".video-only.mp4"
    cmd = ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}",
           "-r", f"{fps:.6f}", "-i", "pipe:0", "-c:v", "libx264", "-crf", str(crf), "-preset", "medium",
           "-pix_fmt", "yuv420p", tmp]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    drawn = []
    for i, f in enumerate(frames):
        d = draw_callout(f, per_frame_items[i], side_pref)
        drawn.append(d)
        p.stdin.write(d.tobytes())
    p.stdin.close()
    if p.wait() != 0:
        raise RuntimeError("ffmpeg overlay encode failed")
    has_audio = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
                                "stream=index", "-of", "csv=p=0", src], capture_output=True, text=True).stdout.strip()
    if has_audio:
        r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", tmp, "-i", src, "-map", "0:v:0", "-map", "1:a:0",
                            "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", out])
    else:
        r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", tmp, "-c", "copy", "-movflags", "+faststart", out])
    os.remove(tmp)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg mux failed")
    return drawn


def contact_sheet(imgs, idxs, out, labels=None):
    H, W = imgs[0].shape[:2]
    tw = 540
    th = int(round(tw * H / W))
    tiles = []
    for k, i in enumerate(idxs):
        t = cv2.resize(imgs[i], (tw, th), interpolation=cv2.INTER_AREA)
        cv2.putText(t, f"f{i}", (14, 40), cv2.FONT_HERSHEY_DUPLEX, 1.0, (0, 0, 0), 5, cv2.LINE_AA)
        cv2.putText(t, f"f{i}", (14, 40), cv2.FONT_HERSHEY_DUPLEX, 1.0, CREAM, 2, cv2.LINE_AA)
        tiles.append(t)
    while len(tiles) < 4:
        tiles.append(tiles[-1])
    grid = np.vstack([np.hstack(tiles[:2]), np.hstack(tiles[2:4])])
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    cv2.imwrite(out, grid, [cv2.IMWRITE_JPEG_QUALITY, 92])


def jitter_metric(p):
    p = np.asarray(p, float)
    if len(p) < 7:
        return 0.0
    sm = np.stack([savgol(p[:, 0], 7), savgol(p[:, 1], 7)], 1)
    return float(np.mean(np.linalg.norm(p - sm, axis=1)))


# ----------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="Optical-flow + drift-locked HUD callout tracker -> tracks.json")
    ap.add_argument("input")
    ap.add_argument("--anchor", action="append", default=[],
                    help="'LABEL:x:y' normalized 0-1 (add ':px' for pixels). Repeatable.")
    ap.add_argument("--box", default="300x300", help="anchor box WxH px used for LK seeding + drift lock (default 300x300)")
    ap.add_argument("--out-json", required=True)
    ap.add_argument("--render-overlay", default=None)
    ap.add_argument("--keyframes", default=None, help="2x2 keyframe sheet (needs --render-overlay or draws overlay anyway)")
    ap.add_argument("--side", choices=["auto", "left", "right"], default="auto")
    ap.add_argument("--min-points", type=int, default=6)
    ap.add_argument("--fb-thresh", type=float, default=1.5)
    ap.add_argument("--consensus-frac", type=float, default=0.10,
                    help="max spread between lock candidates (fraction of 300 px) before consensus_pick")
    ap.add_argument("--drift-frac", type=float, default=0.12, help="LK vs lock disagreement (fraction of box) that triggers correction")
    ap.add_argument("--no-drift-lock", action="store_true", help="pure LK (old behaviour)")
    ap.add_argument("--lock-scales", default="1.0",
                    help="comma list of image scales for the appearance lock; >1 scale = median consensus (default 1.0 = verified; experimental e.g. 1.0,0.5)")
    ap.add_argument("--smooth", choices=["savgol", "ema", "none"], default="savgol")
    ap.add_argument("--sg-window", type=int, default=9)
    ap.add_argument("--ema-alpha", type=float, default=0.35)
    ap.add_argument("--no-jump-reject", action="store_true")
    ap.add_argument("--max-seconds", type=float, default=0.0)
    ap.add_argument("--crf", type=int, default=17)
    args = ap.parse_args()

    frames, fps, rot = open_frames(args.input)
    if args.max_seconds > 0:
        frames = frames[: int(round(args.max_seconds * fps))]
    H, W = frames[0].shape[:2]
    grays = [cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) for f in frames]
    bw, bh = [float(v) for v in args.box.lower().split("x")]
    specs = args.anchor or ["PRODUCT:0.5:0.5"]

    anchors_out, overlays = [], [[] for _ in frames]
    summary = []
    for k, spec in enumerate(specs):
        label, ax, ay = parse_anchor(spec, W, H)
        scales = [float(v) for v in str(args.lock_scales).split(",") if v.strip()]
        runs = [track_anchor(frames, grays, label, ax, ay, bw, bh, args, ls) for ls in scales]
        recs, info = consensus(runs, scales, args)
        fused, sm = smooth_track(recs, args)
        lk = np.array([r["lk"] for r in recs])
        fr = []
        for i, r in enumerate(recs):
            x, y = float(sm[i, 0]), float(sm[i, 1])
            conf = float(np.clip(0.5 * min(1.0, r["inliers"] / 12.0) + 0.5 * r["fb"], 0, 1))
            if r["status"] in ("lk_lost", "lk_lost_relocked"):
                conf *= 0.6
            inside = 0 <= x < W and 0 <= y < H
            bx0, by0 = float(np.clip(x - bw / 2, 0, W)), float(np.clip(y - bh / 2, 0, H))
            bx1, by1 = float(np.clip(x + bw / 2, 0, W)), float(np.clip(y + bh / 2, 0, H))
            fr.append({
                "frame": i, "t": round(i / fps, 4),
                "x": round(x, 2), "y": round(y, 2),
                "nx": round(x / W, 5), "ny": round(y / H, 5),
                "bbox": [round(bx0, 1), round(by0, 1), round(bx1 - bx0, 1), round(by1 - by0, 1)],
                "nbbox": [round(bx0 / W, 5), round(by0 / H, 5), round((bx1 - bx0) / W, 5), round((by1 - by0) / H, 5)],
                "lk_raw_x": round(float(lk[i, 0]), 2), "lk_raw_y": round(float(lk[i, 1]), 2),
                "fused_x": round(float(fused[i, 0]), 2), "fused_y": round(float(fused[i, 1]), 2),
                "inliers": r["inliers"], "confidence": round(conf, 3),
                "visible": bool(inside and conf >= 0.2), "status": r["status"],
            })
            overlays[i].append((label, (x, y), None))
        anchors_out.append({
            "id": f"anchor_{k + 1}", "label": label,
            "init_x": round(ax, 2), "init_y": round(ay, 2),
            "init_bbox": [round(ax - bw / 2, 1), round(ay - bh / 2, 1), bw, bh],
            **info, "frames": fr,
        })
        summary.append({
            "label": label, **info,
            "lk_raw_jitter_px": round(jitter_metric(lk), 3),
            "final_jitter_px": round(jitter_metric(sm), 3),
            "start_xy": [fr[0]["x"], fr[0]["y"]], "end_xy": [fr[-1]["x"], fr[-1]["y"]],
            "status_counts": {s: sum(1 for r in recs if r["status"] == s) for s in sorted({r["status"] for r in recs})},
        })

    payload = {
        "schema": "koikit.tracks.v2", "input": os.path.abspath(args.input),
        "width": W, "height": H, "fps": round(fps, 4), "frames": len(frames),
        "duration_s": round(len(frames) / fps, 4), "rotation_applied_deg": rot,
        "smoothing": args.smooth, "anchors": anchors_out,
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out_json)), exist_ok=True)
    with open(args.out_json, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=1)

    drawn = None
    if args.render_overlay or args.keyframes:
        if args.render_overlay:
            os.makedirs(os.path.dirname(os.path.abspath(args.render_overlay)), exist_ok=True)
            drawn = write_overlay(args.input, frames, overlays, fps, args.render_overlay, args.side, args.crf)
        else:
            drawn = [draw_callout(f, overlays[i], args.side) for i, f in enumerate(frames)]
    if args.keyframes:
        n = len(frames)
        idxs = [0, int(round(0.33 * (n - 1))), int(round(0.66 * (n - 1))), n - 1]
        contact_sheet(drawn, idxs, args.keyframes)

    print(json.dumps({"frames": len(frames), "size": [W, H], "fps": round(fps, 3), "rotation": rot,
                      "anchors": summary, "out_json": args.out_json,
                      "render_overlay": args.render_overlay, "keyframes": args.keyframes}, indent=1))


if __name__ == "__main__":
    sys.exit(main())
