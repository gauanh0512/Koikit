# Motion studio

Three local CPU tools. No paid API. `ffmpeg` / `ffprobe` on `PATH`. Core Python packages are in `requirements.txt`.

```bash
python motion-studio/optical_flow_tracker.py clip.mov --anchor "11 OZ HEAVY BASE / LASER-ETCHED:0.42:0.47" --out-json out/tracks.json --render-overlay out/tracked-callout.mp4
python motion-studio/beat_drop_detector.py track.mp3 --top-k 4 --min-gap 1.5 --target-cut 3.0 --json-out out/beats.json
python motion-studio/sovyre_cards_reel.py motion-studio/sovyre_example.json --out out/cards-reel.mp4
```

- `optical_flow_tracker.py` pins a pill callout to a point in handheld footage. Lucas-Kanade optical flow plus `TrackerMIL` drift lock. Writes `tracks.json`. `--render-overlay` draws the leader line so it meets the outer pill border.
- `beat_drop_detector.py` finds loudness jumps on a 0.1 s RMS curve, snaps each hit to the nearest onset, and can print the `-ss` trim that lands the main drop on `--target-cut`.
- `sovyre_cards_reel.py` builds a dark glassmorphism card reel: spring-pop cards, 0.25 s whip-pans, pop/whoosh SFX, a summary grid, optional `--vo` with 9 dB ducking, mastered to `-14 LUFS`. `9:16` and `16:9`.

`sovyre_example.json` points at stills already in `docs/img/`, so the example runs without extra media.
