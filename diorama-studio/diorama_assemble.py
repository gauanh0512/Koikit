#!/usr/bin/env python3
"""
diorama_assemble.py — Combine rendered Blender diorama MP4 with:
  1. Kokoro-82M local TTS voiceover (or custom WAV/MP3 via --vo)
  2. Synced procedural foley SFX (cardboard thud, pop, paper rustle, bell ding, whoosh)
     automatically triggered at standee/sign enter_sec and shot cuts
  3. Audible warm background music bed from 0:00 (built-in warm Rhodes/marimba bed
     or custom track via --music), smoothly ducked under VO
  4. Final loudness mastering to -14 LUFS via ffmpeg loudnorm
"""

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

SR = 48000


def _audio_libs():
    try:
        import soundfile as sf
        from scipy import signal
    except ImportError as e:
        raise SystemExit("diorama_assemble.py needs soundfile and scipy. pip install -r requirements-studio.txt") from e
    return sf, signal


def resample_audio(x: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    if src_sr == dst_sr:
        return x
    _, signal = _audio_libs()
    g = math.gcd(src_sr, dst_sr)
    return signal.resample_poly(x, dst_sr // g, src_sr // g, axis=0).astype(np.float32)


def to_stereo(x: np.ndarray) -> np.ndarray:
    if x.ndim == 1:
        return np.stack([x, x], axis=1).astype(np.float32)
    if x.shape[1] == 1:
        return np.repeat(x, 2, axis=1).astype(np.float32)
    return x[:, :2].astype(np.float32)


# ---------------------- PROCEDURAL FOLEY SFX ----------------------

def sfx_thud(rng: np.random.Generator) -> np.ndarray:
    """Warm physical cardboard/wooden standee thud on tabletop."""
    dur = 0.22
    t = np.linspace(0, dur, int(SR * dur), endpoint=False)
    freq = 128.0 * np.exp(-t * 16.0) + 46.0
    phase = 2.0 * np.pi * np.cumsum(freq) / SR
    body = np.sin(phase) * np.exp(-t * 18.0) * 0.85

    # Short crisp wooden/cardboard impact transient
    _, signal = _audio_libs()
    noise = rng.normal(0, 1, len(t))
    sos = signal.butter(3, [180, 1400], btype="bandpass", fs=SR, output="sos")
    hit = signal.sosfilt(sos, noise) * np.exp(-t * 42.0) * 0.75

    mono = (body + hit) * 0.9
    return to_stereo(mono)


def sfx_pop(rng: np.random.Generator) -> np.ndarray:
    """Crisp snappy wooden/cardboard pop-up."""
    dur = 0.14
    t = np.linspace(0, dur, int(SR * dur), endpoint=False)
    freq = 220.0 + 480.0 * (1.0 - np.exp(-t * 36.0))
    phase = 2.0 * np.pi * np.cumsum(freq) / SR
    env = np.sin(np.pi * np.clip(t / 0.085, 0, 1)) ** 0.7 * np.exp(-t * 22.0)
    tone = np.sin(phase) * env * 0.8

    # Tiny click attack
    _, signal = _audio_libs()
    click = rng.normal(0, 1, len(t)) * np.exp(-t * 180.0) * 0.35
    sos = signal.butter(2, [900, 4200], btype="bandpass", fs=SR, output="sos")
    click = signal.sosfilt(sos, click)
    return to_stereo((tone + click) * 0.85)


def sfx_rustle(rng: np.random.Generator) -> np.ndarray:
    """Cardboard / heavy paper slide rustle."""
    dur = 0.26
    t = np.linspace(0, dur, int(SR * dur), endpoint=False)
    _, signal = _audio_libs()
    noise = rng.normal(0, 1, len(t))
    sos = signal.butter(3, [1100, 4600], btype="bandpass", fs=SR, output="sos")
    filt = signal.sosfilt(sos, noise)
    env = np.sin(np.pi * (t / dur)) ** 1.4
    return to_stereo(filt * env * 0.45)


def sfx_ding(rng: np.random.Generator) -> np.ndarray:
    """Bright warm workshop / cash-register bell ding."""
    dur = 0.75
    t = np.linspace(0, dur, int(SR * dur), endpoint=False)
    partials = [(1567.98, 1.0, 5.5), (3135.96, 0.45, 7.5), (4210.0, 0.25, 10.5), (6271.9, 0.14, 14.0)]
    bell = np.zeros_like(t)
    for f, amp, dec in partials:
        bell += amp * np.sin(2.0 * np.pi * f * t) * np.exp(-t * dec)
    attack = np.clip(t / 0.003, 0.0, 1.0)
    mono = bell * attack * 0.38
    return to_stereo(mono)


def sfx_whoosh(rng: np.random.Generator) -> np.ndarray:
    """Soft studio air whoosh for hanging signs or shot transitions."""
    dur = 0.24
    t = np.linspace(0, dur, int(SR * dur), endpoint=False)
    _, signal = _audio_libs()
    noise = rng.normal(0, 1, len(t))
    sos = signal.butter(3, [260, 1600], btype="bandpass", fs=SR, output="sos")
    filt = signal.sosfilt(sos, noise)
    env = np.sin(np.pi * (t / dur)) ** 1.8
    return to_stereo(filt * env * 0.32)


SFX_MAP = {
    "thud": sfx_thud,
    "pop": sfx_pop,
    "rustle": sfx_rustle,
    "ding": sfx_ding,
    "whoosh": sfx_whoosh,
}


# ---------------------- WARM PROCEDURAL MUSIC BED ----------------------

def generate_warm_music_bed(duration_sec: float, seed: int = 42) -> np.ndarray:
    """
    Generate a pleasant, warm studio Rhodes + wooden marimba groove from 0:00.
    Zero copyright, zero harshness, immediately audible at 0:00.
    Progression (108 BPM, 4-beat bars): Fmaj9 -> Dm9 -> Bbmaj7 -> C9.
    """
    rng = np.random.default_rng(seed)
    n_samples = int(math.ceil(duration_sec * SR))
    out_l = np.zeros(n_samples, dtype=np.float64)
    out_r = np.zeros(n_samples, dtype=np.float64)

    bpm = 108.0
    beat_sec = 60.0 / bpm
    bar_sec = beat_sec * 4.0

    # Frequencies in Hz for warm chords
    chords = [
        (174.61, [261.63, 329.63, 392.00, 440.00]),  # Fmaj9 (F bass + C E G A)
        (146.83, [261.63, 329.63, 349.23, 440.00]),  # Dm9
        (116.54, [220.00, 293.66, 349.23, 440.00]),  # Bbmaj7
        (130.81, [246.94, 293.66, 349.23, 392.00]),  # C9sus/C9
    ]

    def add_rhodes_note(buf_l, buf_r, start_s, freq, dur_s, amp, pan=0.0):
        i0 = int(start_s * SR)
        if i0 >= n_samples:
            return
        length = min(int(dur_s * SR), n_samples - i0)
        if length <= 0:
            return
        t = np.linspace(0, length / SR, length, endpoint=False)
        attack = np.clip(t / 0.012, 0.0, 1.0)
        decay = np.exp(-t * 1.45)
        # Warm electric piano: fundamental + gentle 2nd harmonic + soft tine bell
        sig = (
            np.sin(2 * np.pi * freq * t) * 0.72
            + np.sin(2 * np.pi * freq * 2.0 * t) * 0.18 * np.exp(-t * 3.0)
            + np.sin(2 * np.pi * freq * 3.0 * t) * 0.06 * np.exp(-t * 6.0)
        ) * attack * decay * amp
        gl = math.sqrt(0.5 * (1.0 - pan))
        gr = math.sqrt(0.5 * (1.0 + pan))
        buf_l[i0 : i0 + length] += sig * gl
        buf_r[i0 : i0 + length] += sig * gr

    def add_marimba_pluck(buf_l, buf_r, start_s, freq, amp, pan=0.0):
        i0 = int(start_s * SR)
        if i0 >= n_samples:
            return
        dur_s = 0.32
        length = min(int(dur_s * SR), n_samples - i0)
        if length <= 0:
            return
        t = np.linspace(0, length / SR, length, endpoint=False)
        attack = np.clip(t / 0.004, 0.0, 1.0)
        sig = (
            np.sin(2 * np.pi * freq * t) * np.exp(-t * 11.0)
            + 0.25 * np.sin(2 * np.pi * freq * 4.0 * t) * np.exp(-t * 28.0)
        ) * attack * amp
        gl = math.sqrt(0.5 * (1.0 - pan))
        gr = math.sqrt(0.5 * (1.0 + pan))
        buf_l[i0 : i0 + length] += sig * gl
        buf_r[i0 : i0 + length] += sig * gr

    n_bars = int(math.ceil(duration_sec / bar_sec)) + 1
    for b in range(n_bars):
        t_bar = b * bar_sec
        bass_f, notes = chords[b % len(chords)]
        # Warm sustained Rhodes chord right on beat 1 (starts at 0:00!)
        add_rhodes_note(out_l, out_r, t_bar, bass_f, bar_sec * 0.95, 0.16, pan=-0.1)
        for ni, nf in enumerate(notes):
            pan = -0.35 + 0.70 * (ni / max(1, len(notes) - 1))
            add_rhodes_note(out_l, out_r, t_bar + ni * 0.014, nf, bar_sec * 0.96, 0.11, pan=pan)

        # Gentle playful marimba arpeggio pulses on offbeats
        arp_beats = [0.0, 0.75, 1.5, 2.0, 2.75, 3.5]
        for ai, ab in enumerate(arp_beats):
            nf = notes[ai % len(notes)] * (2.0 if ai in (2, 5) else 1.0)
            pan = -0.25 if ai % 2 == 0 else 0.25
            add_marimba_pluck(out_l, out_r, t_bar + ab * beat_sec, nf, 0.085, pan=pan)

        # Soft brushed kick & shaker groove
        for beat in range(4):
            tb = t_bar + beat * beat_sec
            i0 = int(tb * SR)
            if beat in (0, 2) and i0 < n_samples:
                # Soft warm kick
                klen = min(int(0.14 * SR), n_samples - i0)
                tk = np.linspace(0, klen / SR, klen, endpoint=False)
                kf = 95.0 * np.exp(-tk * 26.0) + 48.0
                ksig = np.sin(2 * np.pi * np.cumsum(kf) / SR) * np.exp(-tk * 16.0) * 0.14
                out_l[i0 : i0 + klen] += ksig
                out_r[i0 : i0 + klen] += ksig
            # Soft hi-hat/shaker on eighth notes
            for sub in (0.0, 0.5):
                ts = tb + sub * beat_sec
                j0 = int(ts * SR)
                if j0 < n_samples:
                    slen = min(int(0.045 * SR), n_samples - j0)
                    ts_arr = np.linspace(0, slen / SR, slen, endpoint=False)
                    sh = rng.normal(0, 1, slen) * np.exp(-ts_arr * 85.0) * (0.018 if sub == 0.0 else 0.012)
                    out_l[j0 : j0 + slen] += sh * 0.8
                    out_r[j0 : j0 + slen] += sh * 1.1

    stereo = np.stack([out_l, out_r], axis=1)
    # Gentle low-pass warmth filter at 7.5kHz so music sits softly behind VO
    _, signal = _audio_libs()
    sos = signal.butter(2, 7500, btype="lowpass", fs=SR, output="sos")
    stereo = signal.sosfilt(sos, stereo, axis=0)
    # Fade out last 0.35s cleanly
    fade_n = min(int(0.35 * SR), n_samples)
    if fade_n > 0:
        fade = np.linspace(1.0, 0.0, fade_n)[:, None]
        stereo[-fade_n:] *= fade
    peak = np.max(np.abs(stereo)) + 1e-6
    return (stereo / peak * 0.42).astype(np.float32)


# ---------------------- KOKORO-82M VO ----------------------

def generate_kokoro_vo(text: str, voice: str = "af_heart", speed: float = 1.08) -> np.ndarray:
    from kokoro import KPipeline

    pipe = KPipeline(lang_code=voice[0], repo_id="hexgrad/Kokoro-82M", device="cpu")
    chunks = []
    for _, _, audio in pipe(text.strip(), voice=voice, speed=speed, split_pattern=r"\n+"):
        arr = audio.numpy() if hasattr(audio, "numpy") else np.asarray(audio)
        chunks.append(arr.astype(np.float32))
    if not chunks:
        raise RuntimeError("Kokoro-82M returned empty audio")
    vo_24k = np.concatenate(chunks)
    vo_48k = resample_audio(vo_24k, 24000, SR)
    peak = np.max(np.abs(vo_48k)) + 1e-6
    vo_48k = vo_48k / peak * 0.88
    return to_stereo(vo_48k)


def get_video_duration(video_path: Path) -> float:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise RuntimeError("ffprobe not found on PATH")
    out = subprocess.check_output(
        [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(video_path)],
        text=True,
    ).strip()
    return float(out)


def mix_in(dst: np.ndarray, clip: np.ndarray, start_sec: float, gain: float = 1.0):
    i0 = max(0, int(round(start_sec * SR)))
    if i0 >= len(dst):
        return
    n = min(len(clip), len(dst) - i0)
    dst[i0 : i0 + n] += clip[:n] * gain


def main():
    ap = argparse.ArgumentParser(description="Assemble Diorama MP4 with Kokoro-82M VO, synced foley SFX, and warm music bed")
    ap.add_argument("--scene", required=True, help="Path to scene.json")
    ap.add_argument("--video", required=True, help="Path to silent rendered MP4 from diorama_render.py")
    ap.add_argument("--out", required=True, help="Output final mastered MP4 path")
    ap.add_argument("--vo", default="", help="Optional pre-recorded VO WAV/MP3 path (overrides Kokoro)")
    ap.add_argument("--music", default="", help="Optional custom music WAV/MP3 path (overrides built-in warm bed)")
    ap.add_argument("--vo-start", type=float, default=0.35, help="VO start offset in seconds (default 0.35s)")
    args = ap.parse_args()

    scene_path = Path(args.scene).resolve()
    video_path = Path(args.video).resolve()
    out_path = Path(args.out).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    cfg = json.loads(scene_path.read_text(encoding="utf-8"))
    audio_cfg = cfg.get("audio", {})
    duration_sec = get_video_duration(video_path)
    n_samples = int(math.ceil(duration_sec * SR))
    rng = np.random.default_rng(42)

    # 1. Music Bed (audible from 0:00!)
    sf, _ = _audio_libs()
    if args.music:
        m_data, m_sr = sf.read(args.music, dtype="float32")
        m_48k = to_stereo(resample_audio(m_data, m_sr, SR))
        # Loop or trim to duration
        if len(m_48k) < n_samples:
            reps = int(math.ceil(n_samples / len(m_48k)))
            m_48k = np.tile(m_48k, (reps, 1))
        music = m_48k[:n_samples].copy()
        peak = np.max(np.abs(music)) + 1e-6
        music = music / peak * 0.42
    else:
        print("[audio] Synthesizing warm Rhodes/marimba music bed from 0:00...", file=sys.stderr)
        music = generate_warm_music_bed(duration_sec, seed=42)

    # 2. Voiceover (Kokoro-82M or custom file)
    vo_track = np.zeros((n_samples, 2), dtype=np.float32)
    vo_text = audio_cfg.get("vo_text", "").strip()
    if args.vo:
        v_data, v_sr = sf.read(args.vo, dtype="float32")
        vo_clip = to_stereo(resample_audio(v_data, v_sr, SR))
        mix_in(vo_track, vo_clip, args.vo_start, gain=1.0)
    elif vo_text:
        voice = audio_cfg.get("vo_voice", "af_heart")
        speed = float(audio_cfg.get("vo_speed", 1.08))
        print(f"[audio] Generating Kokoro-82M VO (voice={voice}, speed={speed})...", file=sys.stderr)
        vo_clip = generate_kokoro_vo(vo_text, voice=voice, speed=speed)
        vo_dur = len(vo_clip) / SR
        print(f"[audio] VO duration: {vo_dur:.2f}s (video: {duration_sec:.2f}s)", file=sys.stderr)
        mix_in(vo_track, vo_clip, args.vo_start, gain=1.0)

    # 3. Auto-collect synced foley SFX events from standees, signs, shots, and explicit audio.sfx_events
    sfx_track = np.zeros((n_samples, 2), dtype=np.float32)
    events = []
    anim_to_sfx = {"drop_in": "thud", "pop_up": "pop", "slide_in": "rustle", "swing_in": "whoosh"}

    for st in cfg.get("standees", []):
        t = float(st.get("enter_sec", 0.0))
        if t > 0.05:
            kind = st.get("sfx") or anim_to_sfx.get(st.get("anim", "pop_up"), "pop")
            # For drop_in, land the thud right when standee hits the floor (+0.22s)
            offset = 0.21 if st.get("anim") == "drop_in" else 0.02
            events.append((t + offset, kind, 0.78))

    for sg in cfg.get("signs", []):
        t = float(sg.get("enter_sec", 0.0))
        if t > 0.05:
            kind = sg.get("sfx") or anim_to_sfx.get(sg.get("anim", "static"), "ding")
            events.append((t + 0.04, kind, 0.65))
            if sg.get("anim") == "swing_in":
                events.append((t + 0.26, "ding", 0.55))

    for s_idx, shot in enumerate(cfg.get("shots", [])):
        if s_idx > 0:
            t_cut = float(shot.get("start_sec", 0.0))
            if t_cut > 0.1:
                events.append((t_cut - 0.04, "whoosh", 0.35))

    for ev in audio_cfg.get("sfx_events", []):
        events.append((float(ev["time_sec"]), ev["type"], float(ev.get("gain", 0.70))))

    for t_ev, kind, gain in events:
        fn = SFX_MAP.get(kind)
        if fn:
            mix_in(sfx_track, fn(rng), t_ev, gain=gain)
    print(f"[audio] Triggered {len(events)} synced foley SFX events", file=sys.stderr)

    # 4. Smooth music ducking under active VO speech (music stays clearly audible at 0:00 and gaps!)
    vo_env = np.abs(vo_track[:, 0])
    win = int(0.18 * SR)
    kernel = np.ones(win, dtype=np.float32) / win
    vo_rms = np.convolve(vo_env, kernel, mode="same")
    # Duck music from 0.62 down to 0.26 when VO is speaking
    duck_gain = np.where(vo_rms > 0.015, 0.26, 0.62).astype(np.float32)
    duck_gain = np.convolve(duck_gain, np.ones(int(0.12 * SR), dtype=np.float32) / int(0.12 * SR), mode="same")
    music_ducked = music * duck_gain[:, None]

    mix = vo_track * 1.0 + sfx_track * 0.85 + music_ducked
    # Soft-clip headroom protection before ffmpeg loudnorm
    mix = np.tanh(mix * 1.05).astype(np.float32)

    with tempfile.TemporaryDirectory() as td:
        wav_path = Path(td) / "mix.wav"
        sf, _ = _audio_libs()
        sf.write(str(wav_path), mix, SR, subtype="PCM_16")

        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            raise RuntimeError("ffmpeg not found on PATH")
        cmd = [
            ffmpeg_bin, "-y",
            "-i", str(video_path),
            "-i", str(wav_path),
            "-map", "0:v:0",
            "-map", "1:a:0",
            "-c:v", "copy",
            "-af", "loudnorm=I=-14:TP=-1.5:LRA=11",
            "-c:a", "aac",
            "-b:a", "192k",
            "-shortest",
            "-movflags", "+faststart",
            str(out_path),
        ]
        subprocess.run(cmd, check=True)
        print(f"[audio] Mastered final MP4 (-14 LUFS) -> {out_path}", file=sys.stderr)


if __name__ == "__main__":
    main()
