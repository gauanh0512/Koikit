#!/bin/bash
# Studio CLI checks. Usage: bash tests/run_tests_studio.sh
cd "$(dirname "$0")/.."
P=0; F=0
ok(){ if [ "$1" = "$2" ]; then echo "PASS  $3"; P=$((P+1)); else echo "FAIL  $3 (got exit $1, want $2)"; F=$((F+1)); fi; }
rm -rf tests/out-studio
mkdir -p tests/out-studio

python3 -m py_compile \
  diorama-studio/make_standee_cutout.py \
  diorama-studio/diorama_render.py \
  diorama-studio/diorama_assemble.py \
  motion-studio/optical_flow_tracker.py \
  motion-studio/beat_drop_detector.py \
  motion-studio/sovyre_cards_reel.py
ok $? 0 "S1 py_compile every studio Python file"

python3 diorama-studio/make_standee_cutout.py --help >/dev/null; ok $? 0 "S2a make_standee_cutout --help"
python3 diorama-studio/diorama_assemble.py --help >/dev/null; ok $? 0 "S2b diorama_assemble --help"
python3 motion-studio/optical_flow_tracker.py --help >/dev/null; ok $? 0 "S2c optical_flow_tracker --help"
python3 motion-studio/beat_drop_detector.py --help >/dev/null; ok $? 0 "S2d beat_drop_detector --help"
python3 motion-studio/sovyre_cards_reel.py --help >/dev/null; ok $? 0 "S2e sovyre_cards_reel --help"

python3 diorama-studio/make_standee_cutout.py --input diorama-studio/maker_standee.png --out tests/out-studio/maker_copy.png --skip-rembg --border-px 8 >tests/out-studio/standee.txt
ok $? 0 "S3a standee cutout from an existing PNG with --skip-rembg"
[ -f tests/out-studio/maker_copy.png ] && [ -f tests/out-studio/maker_copy.contour.json ]
ok $? 0 "S3b standee PNG and contour JSON written"

python3 - <<'PY'
import numpy as np, wave, os
sr = 22050
n = sr * 4
t = np.arange(n) / sr
x = 0.04 * np.sin(2 * np.pi * 220 * t)
x[int(2.0 * sr):] += 0.45 * np.sin(2 * np.pi * 220 * t[int(2.0 * sr):])
pcm = np.clip(x, -1, 1)
with wave.open("tests/out-studio/drop.wav", "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
    w.writeframes((pcm * 32767).astype(np.int16).tobytes())
PY
python3 motion-studio/beat_drop_detector.py tests/out-studio/drop.wav --target-cut 1.0 --json-out tests/out-studio/beats.json --quiet >tests/out-studio/beats.txt
ok $? 0 "S4a beat_drop_detector runs on a synthetic loudness jump"
python3 - <<'PY'
import json, sys
d = json.load(open("tests/out-studio/beats.json"))
drop = d.get("primary_drop_s")
ok = drop is not None and 1.6 <= drop <= 2.4 and "recommended_audio_ss_s" in d
sys.exit(0 if ok else 1)
PY
ok $? 0 "S4b primary drop lands near 2.0 s and --target-cut writes a trim"

python3 - <<'PY'
import cv2, numpy as np
w, h, fps, n = 320, 240, 12, 24
fourcc = cv2.VideoWriter_fourcc(*"mp4v")
out = cv2.VideoWriter("tests/out-studio/track.mp4", fourcc, fps, (w, h))
for i in range(n):
    frame = np.full((h, w, 3), 30, np.uint8)
    x = 80 + i * 3
    y = 90 + (i % 5)
    cv2.circle(frame, (x, y), 18, (40, 180, 220), -1)
    cv2.rectangle(frame, (x - 28, y - 28), (x + 28, y + 28), (200, 200, 200), 2)
    noise = np.random.default_rng(i).integers(0, 40, frame.shape, dtype=np.uint8)
    frame = cv2.add(frame, noise)
    out.write(frame)
out.release()
PY
python3 motion-studio/optical_flow_tracker.py tests/out-studio/track.mp4 --anchor "DOT:0.31:0.40" --box 80x80 --out-json tests/out-studio/tracks.json --render-overlay tests/out-studio/tracked.mp4 --max-seconds 2 >tests/out-studio/track.txt
ok $? 0 "S5a optical_flow_tracker writes tracks and an overlay"
python3 - <<'PY'
import json, sys, os
d = json.load(open("tests/out-studio/tracks.json"))
ok = d.get("schema") == "koikit.tracks.v2" and d.get("frames", 0) >= 12 and os.path.getsize("tests/out-studio/tracked.mp4") > 1000
sys.exit(0 if ok else 1)
PY
ok $? 0 "S5b tracks.json schema and overlay mp4 exist"

cat > tests/out-studio/reel.json <<'JSON'
{
  "title": "studio test",
  "aspect": "9:16",
  "size": [360, 640],
  "fps": 12,
  "hold_s": 0.4,
  "transition_s": 0.2,
  "summary": {"enabled": true, "hold_s": 0.4, "title": "studio test"},
  "items": [
    {"media": "../../docs/img/tracked-callout-glass.jpg", "title": "glass", "subtitle": "callout", "badge": "01"},
    {"media": "../../docs/img/diorama-25d-keyframes.jpg", "title": "diorama", "subtitle": "standees", "badge": "02"}
  ]
}
JSON
python3 motion-studio/sovyre_cards_reel.py tests/out-studio/reel.json --out tests/out-studio/reel.mp4 --keyframes tests/out-studio/reel-keys.jpg --keyframe-times 0.2,0.6,1.0 >tests/out-studio/reel.txt
ok $? 0 "S6a sovyre_cards_reel renders a short CPU reel from docs stills"
[ -f tests/out-studio/reel.mp4 ] && [ -f tests/out-studio/reel-keys.jpg ]
ok $? 0 "S6b reel mp4 and keyframe sheet written"

echo "----"; echo "passed $P, failed $F"; [ $F = 0 ]
