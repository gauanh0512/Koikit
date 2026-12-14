#!/bin/bash
# promo --fit tests (Dec 14): pad / none must keep all 4 corner marks of a framed gallery tile visible in the first AND last frame.
cd "$(dirname "$0")/.."; K="python3 kstudio.py"; O=tests/out4; rm -rf $O; mkdir -p $O; P=0; F=0
ok(){ if [ "$1" = "$2" ]; then echo "PASS  $3"; P=$((P+1)); else echo "FAIL  $3 (got $1, want $2)"; F=$((F+1)); fi; }
python3 - $O <<'PY'
import sys
from PIL import Image, ImageDraw
O=sys.argv[1]
im = Image.new('RGB', (1280, 769), (40, 90, 160)); d = ImageDraw.Draw(im)
for (x, y) in [(0, 0), (1180, 0), (0, 669), (1180, 669)]: d.rectangle([x, y, x + 99, y + 99], fill=(255, 0, 255))
d.rectangle([0, 0, 1279, 768], outline=(255, 255, 0), width=6)
im.save(O + '/tile.png')
im2 = Image.new('RGB', (1600, 2000), (40, 90, 160)); d = ImageDraw.Draw(im2)
for (x, y) in [(0, 0), (1480, 0), (0, 1880), (1480, 1880)]: d.rectangle([x, y, x + 119, y + 119], fill=(255, 0, 255))
im2.save(O + '/portrait.png')
PY
corners(){ python3 - "$1" "$2" <<'PY'
import sys, numpy as np, cv2
from PIL import Image
a = np.asarray(Image.open(sys.argv[1]).convert('RGB')).astype(int)
m = ((a[...,0] > 170) & (a[...,2] > 170) & (a[...,1] < 100)).astype(np.uint8)
n, lab, stats, cent = cv2.connectedComponentsWithStats(m)
exp = float(sys.argv[2]); H, W = m.shape; keep = set()
for i in range(1, n):
    b = stats[i]
    if b[4] < 150: continue
    cx, cy = b[0] + b[2] / 2, b[1] + b[3] / 2
    if b[4] >= 0.6 * exp: keep.add((cx > W / 2, cy > H / 2))
print(len(keep))
PY
}
maxblob(){ python3 - "$1" <<'PY'
import sys, numpy as np, cv2
from PIL import Image
a = np.asarray(Image.open(sys.argv[1]).convert('RGB')).astype(int)
m = ((a[...,0] > 170) & (a[...,2] > 170) & (a[...,1] < 100)).astype(np.uint8)
n, lab, stats, cent = cv2.connectedComponentsWithStats(m)
print(max(stats[i][4] for i in range(1, n)))
PY
}
near(){ python3 - "$1" "$2" <<'PY'
import sys, numpy as np
from PIL import Image
a = np.asarray(Image.open(sys.argv[1]).convert('RGB')).astype(int); b = np.asarray(Image.open(sys.argv[2]).convert('RGB')).astype(int)
sys.exit(0 if np.abs(a - b).max() <= 8 else 1)   # allow codec noise only
PY
}
frames(){ ffmpeg -v error -y -i "$1" -vf "select=eq(n\,0)" -vframes 1 "$2"_first.png; ffmpeg -v error -y -sseof -0.1 -i "$1" -update 1 "$2"_last.png; }

$K promo $O/tile.png --out $O/none.mp4 --ratio gig-video --seconds 3 --fit none --pad-color 0x14110C >$O/none.txt 2>&1; ok $? 0 "F1 promo --fit none builds a 1280x720 video"
frames $O/none.mp4 $O/none
EXP=$(maxblob $O/none_first.png)
[ "$(corners $O/none_first.png $EXP)" = "4" ]; ok $? 0 "F1b none: all 4 corner marks visible in the FIRST frame"
[ "$(corners $O/none_last.png $EXP)" = "4" ]; ok $? 0 "F1c none: all 4 corner marks visible in the LAST frame"
near $O/none_first.png $O/none_last.png; ok $? 0 "F1d none: first and last frame identical (static, no zoom)"
ffprobe -v error -select_streams v -show_entries stream=width,height -of csv=p=0 $O/none.mp4 | grep -q "^1280,720$"; ok $? 0 "F1e output is 1280x720"

$K promo $O/tile.png --out $O/pad.mp4 --ratio gig-video --seconds 3 --fit pad --pad-color 0x14110C >$O/pad.txt 2>&1; ok $? 0 "F2 promo --fit pad builds"
frames $O/pad.mp4 $O/pad
[ "$(corners $O/pad_first.png $EXP)" = "4" ]; ok $? 0 "F2b pad: all 4 corner marks visible in the FIRST frame"
[ "$(corners $O/pad_last.png $EXP)" = "4" ]; ok $? 0 "F2c pad: all 4 corner marks visible in the LAST frame (zoom capped)"
grep -q "capped" $O/pad.txt; ok $? 0 "F2d pad: says the 1.18 zoom was capped to keep edges"
python3 - $O/pad_last.png <<'PY'
import sys, numpy as np
from PIL import Image
a = np.asarray(Image.open(sys.argv[1]).convert('RGB')).astype(int)
c = a[5, 5]; sys.exit(0 if (abs(c - [0x14, 0x11, 0x0C]) < 12).all() else 1)
PY
ok $? 0 "F2e --pad-color 0x14110C is used for the padding"

$K promo $O/tile.png --out $O/padblur.mp4 --ratio gig-video --seconds 3 --fit pad >$O/padblur.txt 2>&1; ok $? 0 "F3 promo --fit pad with default blurred padding builds"
frames $O/padblur.mp4 $O/padblur
[ "$(corners $O/padblur_first.png $EXP)" = "4" ] && [ "$(corners $O/padblur_last.png $EXP)" = "4" ]; ok $? 0 "F3b blurred padding: all 4 corner marks visible first and last"

$K promo $O/tile.png --out $O/crop.mp4 --ratio gig-video --seconds 3 >$O/crop.txt 2>&1; ok $? 0 "F4 default (crop) still builds"
$K promo $O/tile.png --out $O/crop2.mp4 --ratio gig-video --seconds 3 --fit crop >/dev/null 2>&1
frames $O/crop.mp4 $O/crop
python3 - $O/crop_last.png <<'PY'
import sys, numpy as np
from PIL import Image
a = np.asarray(Image.open(sys.argv[1]).convert('RGB')).astype(int)
yel = ((a[...,0] > 180) & (a[...,1] > 180) & (a[...,2] < 90))
sys.exit(0 if yel.sum() < 3000 else 1)
PY
ok $? 0 "F4b crop: the tile edge border is partly cut by the end of the zoom (old behaviour kept)"
ffmpeg -i $O/crop.mp4 -i $O/crop2.mp4 -lavfi ssim -f null - 2>&1 | grep -q "All:1.0"; ok $? 0 "F4c --fit crop gives the same video as the default"

$K promo $O/tile.png --out $O/z1.mp4 --ratio gig-video --seconds 3 --zoom 1.0 >/dev/null 2>&1; frames $O/z1.mp4 $O/z1
near $O/z1_first.png $O/z1_last.png; ok $? 0 "F5 crop --zoom 1.0: no zoom (first and last frame identical)"
$K promo $O/tile.png --out $O/zp.mp4 --ratio gig-video --seconds 3 --fit pad --zoom 1.05 --pad-color black >$O/zp.txt 2>&1; frames $O/zp.mp4 $O/zp
[ "$(corners $O/zp_last.png $EXP)" = "4" ] && ! grep -q capped $O/zp.txt; ok $? 0 "F5b pad --zoom 1.05 (under the cap): corners kept, not capped"
$K promo $O/tile.png --out $O/zb.mp4 --ratio gig-video --seconds 3 --zoom 0 >/dev/null 2>&1; ok $? 1 "F5c --zoom 0 is rejected"

for fit in pad none; do
  $K promo $O/portrait.png --out $O/p_$fit.mp4 --ratio gig-video --seconds 3 --fit $fit --pad-color black >/dev/null 2>&1; frames $O/p_$fit.mp4 $O/p_$fit
done
EXPP=$(maxblob $O/p_none_first.png)
for fit in pad none; do
  [ "$(corners $O/p_"$fit"_first.png $EXPP)" = "4" ] && [ "$(corners $O/p_"$fit"_last.png $EXPP)" = "4" ]; ok $? 0 "F6 portrait tile, --fit $fit: all 4 corners visible first and last"
done
$K promo $O/tile.png $O/portrait.png $O/tile.png --out $O/multi.mp4 --ratio gig-video --seconds 6 --fit pad --caption "Your logo on real gifts" >/dev/null 2>&1; ok $? 0 "F7 pad with 3 stills, fades and a caption builds"
# F8 the reel caption used to be one drawtext line and was clipped on both edges
python3 -c 'from PIL import Image; Image.new("RGB",(640,640),(18,18,22)).save("'"$O"'/dark.png")'
$K promo $O/dark.png --out $O/cap.mp4 --ratio reel --seconds 2 --zoom 1.0 --caption "Demo mockup. Flat composite, not a photo." >$O/cap.txt 2>&1; RC=$?
ffmpeg -v error -y -ss 0.5 -i $O/cap.mp4 -frames:v 1 $O/cap.png
PY=0
python3 - "$O/cap.png" <<'PY'
import sys
import numpy as np
from PIL import Image, ImageFont
import kstudio
a = np.asarray(Image.open(sys.argv[1]).convert('RGB'))
H, W = a.shape[:2]
if (W, H) != (720, 1280):
    sys.exit(1)
white = (a[:,:,0] > 200) & (a[:,:,1] > 200) & (a[:,:,2] > 200)
if int(white.sum()) < 40:
    sys.exit(1)
ys, xs = np.where(white)
margin = 12
if xs.min() < margin or xs.max() >= W - margin or ys.min() < margin or ys.max() >= H - margin:
    sys.exit(1)
bands, on = 0, False
for y in range(H):
    hit = bool(white[y].any())
    if hit and not on:
        bands += 1
    on = hit
if bands < 2:
    sys.exit(1)
cap = "Demo mockup. Flat composite, not a photo."
fp = kstudio.font_path()
for name, (w, h) in kstudio.RATIOS.items():
    lay = kstudio.layout_caption(cap, w, h, fp)
    if not lay:
        sys.exit(1)
    fs, lines, border, y = lay
    font = ImageFont.truetype(fp, fs)
    for line in lines:
        if font.getlength(line) > w - 2 * margin:
            sys.exit(1)
sys.exit(0)
PY
PY=$?
ok $((RC + PY)) 0 "F8 long reel caption wraps and stays inside the frame"
echo "----"; echo "fit tests: passed $P, failed $F"; [ $F = 0 ]
