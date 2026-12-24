#!/usr/bin/env python3
"""
beat_drop_detector.py - find the music drop / hit points so the main cut lands on the beat.

Pure Python + numpy + ffmpeg (no librosa). Decodes any audio/video to mono PCM.

What it does
  1. 0.1 s RMS loudness curve (--window, default 0.1 s) in dBFS, hop 10 ms.
  2. Drop score = loudness rise from the previous --lookback seconds to the next --sustain
     seconds, in dB, measured at 10 ms resolution (the old detect_beat_drop.py used 0.1 s
     non-overlapping steps, which lands up to ~0.1 s early).
  3. Each candidate is snapped to the nearest onset (spectral-flux peak) so the reported
     time is the actual transient, to ~10 ms.
  4. Beat grid + BPM estimate from onset-envelope autocorrelation (tempo 60-190 BPM).
  5. Optional --target-cut SEC: prints the audio trim (-ss) that puts the main drop on that cut.

Usage
  python3 beat_drop_detector.py track.mp3 --json-out beats.json
  python3 beat_drop_detector.py reel.mp4 --top-k 4 --min-gap 1.5 --target-cut 3.0 --json-out beats.json
"""
import argparse
import json
import os
import subprocess
import sys

import numpy as np

SR = 22050


def decode(path, sr=SR):
    cmd = ["ffmpeg", "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", str(sr), "-f", "f32le", "pipe:1"]
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0 or not p.stdout:
        raise RuntimeError(f"ffmpeg could not decode audio from {path}: {p.stderr.decode()[-300:]}")
    return np.frombuffer(p.stdout, dtype=np.float32).astype(np.float64)


def frame_rms_db(x, win, hop):
    n = 1 + max(0, (len(x) - win) // hop)
    if n < 2:
        raise RuntimeError("audio too short")
    c = np.concatenate([[0.0], np.cumsum(x * x)])
    starts = np.arange(n) * hop
    ms = (c[starts + win] - c[starts]) / win
    db = 10 * np.log10(ms + 1e-12)
    # time stamp = window centre
    t = (starts + win / 2.0)
    return db, t


def spectral_flux(x, sr, n_fft=1024, hop=220):
    n = 1 + max(0, (len(x) - n_fft) // hop)
    if n < 3:
        return np.zeros(1), np.zeros(1), hop
    w = np.hanning(n_fft)
    idx = np.arange(n_fft)[None, :] + hop * np.arange(n)[:, None]
    S = np.abs(np.fft.rfft(x[idx] * w, axis=1))
    S = np.log1p(10 * S)
    flux = np.maximum(0.0, np.diff(S, axis=0)).sum(axis=1)
    flux = np.concatenate([[0.0], flux])
    # times: onset shows up when the new frame includes the transient -> use frame start + n_fft/2 offset removed
    t = (np.arange(n) * hop + n_fft / 2.0) / sr
    # adaptive threshold subtraction
    k = 8
    pad = np.pad(flux, (k, k), mode="edge")
    loc = np.array([np.mean(pad[i:i + 2 * k + 1]) for i in range(n)])
    env = np.maximum(0.0, flux - loc)
    return env, t, hop


def pick_onsets(env, t, min_gap_s=0.08):
    if env.max() <= 0:
        return []
    thr = 0.08 * env.max()
    peaks = []
    for i in range(1, len(env) - 1):
        if env[i] >= thr and env[i] >= env[i - 1] and env[i] > env[i + 1]:
            if peaks and t[i] - peaks[-1][0] < min_gap_s:
                if env[i] > peaks[-1][1]:
                    peaks[-1] = (float(t[i]), float(env[i]))
                continue
            peaks.append((float(t[i]), float(env[i])))
    return peaks


def refine_onset(x, sr, t0, back=0.04, fwd=0.03, w_ms=3.0):
    """Snap a coarse onset to the sample where short-window energy rises fastest (ms accuracy)."""
    w = max(8, int(sr * w_ms / 1000))
    a = max(0, int((t0 - back) * sr))
    e = min(len(x), int((t0 + fwd) * sr) + w)
    seg = x[a:e]
    if len(seg) < 3 * w:
        return t0
    c = np.concatenate([[0.0], np.cumsum(seg * seg)])
    env = np.sqrt((c[w:] - c[:-w]) / w)
    d = np.diff(20 * np.log10(env + 1e-9))
    k = int(np.argmax(d))
    return (a + k + w) / sr


def estimate_bpm(env, hop, sr, lo=60.0, hi=190.0):
    if len(env) < 32 or env.max() <= 0:
        return None, 0.0
    e = env - env.mean()
    ac = np.correlate(e, e, mode="full")[len(e) - 1:]
    fps = sr / hop
    lag_lo, lag_hi = int(fps * 60 / hi), int(fps * 60 / lo)
    lag_hi = min(lag_hi, len(ac) - 1)
    if lag_hi <= lag_lo:
        return None, 0.0
    seg = ac[lag_lo:lag_hi + 1]
    lag = lag_lo + int(np.argmax(seg))
    # parabolic interpolation
    if 0 < lag < len(ac) - 1:
        a, b, c = ac[lag - 1], ac[lag], ac[lag + 1]
        d = 0.5 * (a - c) / (a - 2 * b + c + 1e-12)
        lag = lag + float(np.clip(d, -1, 1))
    bpm = 60.0 * fps / lag
    conf = float(seg.max() / (ac[0] + 1e-12))
    return round(float(bpm), 2), round(conf, 3)


def detect(x, sr, window=0.1, hop_s=0.01, lookback=1.0, sustain=0.5, top_k=5, min_gap=1.0, snap_s=0.08):
    hop = max(1, int(round(hop_s * sr)))
    win = max(hop, int(round(window * sr)))
    db, tc = frame_rms_db(x, win, hop)
    tc = tc / sr
    lb = max(1, int(round(lookback / hop_s)))
    su = max(1, int(round(sustain / hop_s)))
    n = len(db)
    # cumulative means for O(1) window averages (in linear power, then back to dB)
    lin = 10 ** (db / 10)
    cs = np.concatenate([[0.0], np.cumsum(lin)])
    score = np.full(n, -np.inf)
    for i in range(lb, n - 1):
        pre = (cs[i] - cs[i - lb]) / lb
        j = min(n, i + su)
        post = (cs[j] - cs[i]) / max(1, j - i)
        score[i] = 10 * np.log10(post + 1e-12) - 10 * np.log10(pre + 1e-12)
    env, et, ehop = spectral_flux(x, sr)
    onsets = pick_onsets(env, et)

    order = np.argsort(score)[::-1]
    drops = []
    for i in order:
        if not np.isfinite(score[i]) or score[i] < 1.5:
            break
        # refine: within +/- window, find the steepest short-term rise of the dB curve
        a, b = max(lb, i - int(window / hop_s)), min(n - 2, i + int(window / hop_s))
        if b > a:
            d = db[a + 1:b + 2] - db[a:b + 1]
            i_ref = a + int(np.argmax(d))
        else:
            i_ref = i
        # candidate time: where the rise starts = start of the frame that first contains the louder audio
        t_r = float(tc[i_ref] - window / 2.0)
        snapped, onset_strength = False, None
        if onsets:
            ot = np.array([o[0] for o in onsets])
            k = int(np.argmin(np.abs(ot - t_r)))
            if abs(ot[k] - t_r) <= snap_s + window / 2.0:
                # prefer onset closest to the rise, within tolerance
                t_r = float(refine_onset(x, sr, float(ot[k])))
                snapped = True
                onset_strength = float(onsets[k][1])
        t_r = max(0.0, t_r)
        if all(abs(t_r - d_["time_s"]) >= min_gap for d_ in drops):
            drops.append({
                "time_s": round(t_r, 3),
                "rise_db": round(float(score[i]), 2),
                "level_before_db": round(float(10 * np.log10((cs[i] - cs[i - lb]) / lb + 1e-12)), 2),
                "snapped_to_onset": snapped,
            })
        if len(drops) >= top_k:
            break

    bpm, bpm_conf = estimate_bpm(env, ehop, sr)
    beats = []
    if bpm:
        period = 60.0 / bpm
        # phase: align grid to onsets
        if onsets:
            ot = np.array([o[0] for o in onsets])
            ow = np.array([o[1] for o in onsets])
            phases = np.linspace(0, period, 60, endpoint=False)
            best, bph = -1, 0.0
            for ph in phases:
                dist = np.abs(((ot - ph + period / 2) % period) - period / 2)
                s = float(np.sum(ow * (dist < 0.04)))
                if s > best:
                    best, bph = s, ph
            beats = [round(float(b), 3) for b in np.arange(bph, len(x) / sr, period)]
    # coarse 0.1 s RMS profile summary
    w2 = int(round(window * sr))
    n2 = len(x) // w2
    prof = []
    if n2 > 0:
        seg = x[:n2 * w2].reshape(n2, w2)
        prof = 10 * np.log10(np.mean(seg * seg, axis=1) + 1e-12)
    summ = {}
    if len(prof):
        summ = {
            "window_s": window,
            "min_db": round(float(np.min(prof)), 2),
            "max_db": round(float(np.max(prof)), 2),
            "mean_db": round(float(np.mean(prof)), 2),
            "curve_db_0p1s": [round(float(v), 1) for v in prof],
        }
    return drops, onsets, beats, bpm, bpm_conf, summ


def main():
    ap = argparse.ArgumentParser(description="Beat-drop detector (RMS dB rise + spectral-flux onset snap + BPM)")
    ap.add_argument("input")
    ap.add_argument("--window", type=float, default=0.1, help="RMS window seconds (default 0.1)")
    ap.add_argument("--lookback", type=float, default=1.0)
    ap.add_argument("--sustain", type=float, default=0.5)
    ap.add_argument("--top-k", type=int, default=5)
    ap.add_argument("--min-gap", type=float, default=1.0)
    ap.add_argument("--target-cut", type=float, default=None, help="video cut second where the main drop should land")
    ap.add_argument("--json-out", default=None)
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()

    x = decode(a.input)
    drops, onsets, beats, bpm, bpm_conf, summ = detect(
        x, SR, window=a.window, lookback=a.lookback, sustain=a.sustain, top_k=a.top_k, min_gap=a.min_gap)
    res = {
        "input": os.path.abspath(a.input),
        "duration": round(len(x) / SR, 3),
        "sample_rate": SR,
        "window_s": a.window,
        "primary_drop_s": drops[0]["time_s"] if drops else None,
        "drops": drops,
        "beats": beats,
        "beat_count": len(beats),
        "bpm_est": bpm,
        "bpm_confidence": bpm_conf,
        "onset_count": len(onsets),
        "rms_profile_summary": summ,
    }
    if a.target_cut is not None and drops:
        res["target_cut_s"] = a.target_cut
        res["recommended_audio_ss_s"] = round(max(0.0, drops[0]["time_s"] - a.target_cut), 3)
    if a.json_out:
        os.makedirs(os.path.dirname(os.path.abspath(a.json_out)), exist_ok=True)
        with open(a.json_out, "w", encoding="utf-8") as f:
            json.dump(res, f, indent=1)
    if not a.quiet:
        print(f"duration {res['duration']} s | BPM ~{bpm} (conf {bpm_conf}) | beats {len(beats)} | onsets {len(onsets)}")
        print(f"primary drop: {res['primary_drop_s']} s")
        for k, d in enumerate(drops):
            print(f"  #{k+1} {d['time_s']:8.3f} s  rise {d['rise_db']:5.1f} dB  before {d['level_before_db']:6.1f} dB  onset-snap={d['snapped_to_onset']}")
        if "recommended_audio_ss_s" in res:
            print(f"trim audio with -ss {res['recommended_audio_ss_s']} to land the drop at {a.target_cut} s")
    print(json.dumps({k: v for k, v in res.items() if k not in ("beats",)} | {"rms_profile_summary": {k: v for k, v in summ.items() if k != "curve_db_0p1s"}}))


if __name__ == "__main__":
    sys.exit(main())
