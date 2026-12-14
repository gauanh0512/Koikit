#!/bin/bash
# kstudio test run. Usage: bash tests/run_tests.sh  (from anywhere; the script cds to the repo root).
cd "$(dirname "$0")/.."; K="python3 kstudio.py"; rm -rf tests/out; mkdir -p tests/out; P=0; F=0
ok(){ if [ "$1" = "$2" ]; then echo "PASS  $3"; P=$((P+1)); else echo "FAIL  $3 (got exit $1, want $2)"; F=$((F+1)); fi; }
# T1 happy path: wide thin wordmark on a tumbler (blank has black bars): placement 85% +- 6, logo on product
$K logoswap --blank samples/blank-tumbler.png --logo samples/logo-wide-thin.png --preset tumbler-etch --out tests/out/t1 >/dev/null; 
$K check tests/out/t1 --swap-manifest tests/out/t1/swap-manifest.json --want-w-frac 0.85 --min-size 1000x1000 >tests/out/t1.txt; ok $? 0 "T1 tumbler etch, wide-thin logo passes all local checks"
# T2 edge: opaque JPG logo (grey background) must be keyed out; frost on a stemless blank
$K logoswap --blank samples/blank-stemless.png --logo samples/logo-north-pier.jpg --preset stemless-frost --out tests/out/t2 | tee tests/out/t2.txt | grep -q keyed_background; ok $? 0 "T2 opaque JPG logo: background keyed out automatically"
$K check tests/out/t2 --swap-manifest tests/out/t2/swap-manifest.json --want-w-frac 0.68 >tests/out/t2c.txt; ok $? 0 "T2 stemless frost: checks pass"
# T3 edge: pale mug + tiny 122px logo. The tiny logo must be flagged, not passed silently
$K logoswap --blank samples/blank-mug.png --logo samples/logo-tiny.webp --preset mug-print --out tests/out/t3 >/dev/null
$K check tests/out/t3 --swap-manifest tests/out/t3/swap-manifest.json --want-w-frac 0.60 >tests/out/t3.txt; R=$?
grep -q -E "logo_resolution|product_found|logo_on_product" tests/out/t3.txt; ok $? 0 "T3 tiny logo / pale mug is flagged (WARN or FAIL), not passed silently"
# T3b same job with the body set by hand (what calibrate saves once): placement checks pass, a normal logo does not warn
$K calibrate --blank samples/blank-mug.png --body 360,240,900,1080 --registry tests/out/blanks.json >/dev/null
$K logoswap --blank samples/blank-mug.png --logo samples/logo-mug.webp --preset mug-print --registry tests/out/blanks.json --out tests/out/t3b >/dev/null
$K check tests/out/t3b --swap-manifest tests/out/t3b/swap-manifest.json --want-w-frac 0.60 >tests/out/t3b.txt; ok $? 0 "T3b mug with calibrated body passes"
# T4 negatives: the checker must catch a missing logo, a black frame, a wrong aspect
cp samples/blank-tumbler.png tests/out/t1/NOLOGO.png; python3 - <<'PY'
import json
d=json.load(open('tests/out/t1/swap-manifest.json')); e=dict(d[0]); e['out']=e['out'].replace('logo-wide-thin__blank-tumbler__tumbler-etch.png','NOLOGO.png'); d.append(e); json.dump(d,open('tests/out/t1/swap-manifest.json','w'))
from PIL import Image
Image.new('RGB',(1600,2000),(0,0,0)).save('tests/out/black.png'); Image.new('RGB',(1600,1200),(120,120,120)).save('tests/out/flat-wrongratio.png')
PY
$K check tests/out/t1/NOLOGO.png --swap-manifest tests/out/t1/swap-manifest.json >tests/out/t4a.txt; ok $? 1 "T4a blank photo passed off as a logo mockup -> FAIL"
$K check tests/out/black.png >tests/out/t4b.txt; ok $? 1 "T4b all-black frame -> FAIL"
$K check tests/out/flat-wrongratio.png --ratio 4:5 >tests/out/t4c.txt; ok $? 1 "T4c wrong aspect + flat image -> FAIL"
# T5 text lint: UK spelling and a banned word fail; clean text passes
$K lint --text "Full colour print on aluminium plate, wholesale batch" >tests/out/t5a.txt; ok $? 1 "T5a UK spelling + banned word -> FAIL"
$K lint --text "Full color print on aluminum plate. Concept mockup." >tests/out/t5b.txt; ok $? 0 "T5b clean US text passes"
# T6 promo video (ffmpeg): 3 stills -> 9:16 mp4 with caption; then check it; then a black clip must fail
$K promo tests/out/t1/logo-wide-thin__blank-tumbler__tumbler-etch.png tests/out/t2/*.png tests/out/t3b/*.png --out tests/out/promo.mp4 --ratio reel --seconds 6 --caption "Your logo on real gifts" >tests/out/t6.txt 2>&1; ok $? 0 "T6a promo.mp4 built (3 stills, 9:16, caption)"
$K check tests/out/promo.mp4 --seconds 3-75 --ratio 9:16 >tests/out/t6b.txt; ok $? 0 "T6b video check passes (size, duration, no black, not frozen)"
ffmpeg -y -hide_banner -loglevel error -f lavfi -i color=black:s=720x1280:d=3 -pix_fmt yuv420p tests/out/black.mp4
$K check tests/out/black.mp4 >tests/out/t6c.txt; ok $? 1 "T6c black video -> FAIL"
# T7 render manifest -> PowerShell (dry run): has lock guard, cool-down, 2 seeds -> 2 calls; bad prompt blocked
cat > tests/out/m.json <<'JSON'
{"name":"test-blanks","out":".\\outputs\\kstudio-test","generate":[{"name":"mug","model":"flux","w":1024,"h":1024,"prompt":"Plain white mug on oak table, product photo","negative":"text, logo","seeds":[3333,11]},{"name":"rocks","model":"flux","count":2,"prompt":"Plain rocks glass, it's blank"}],"edit":[{"name":"logo","in":".\\inputs\\x.png","prompt":"Put the logo on the glass","takes":2,"megapixels":1.0}]}
JSON
$K render tests/out/m.json --dry-run >tests/out/t7.txt; ok $? 0 "T7a render dry run prints a PowerShell script"
[ "$(grep -c 'generate.ps1' tests/out/t7.txt)" = "3" ] && [ "$(grep -c 'edit.ps1' tests/out/t7.txt)" = "2" ] && grep -q "RENDERING.lock held" tests/out/t7.txt && grep -q "finally { Release-Lock }" tests/out/t7.txt; ok $? 0 "T7b script has 3 generate calls, 2 edit takes, lock guard, lock cleanup"
echo '{"out":"x","generate":[{"name":"bad","prompt":"A mug that says full colour, wholesale sample"}]}' > tests/out/m2.json
$K render tests/out/m2.json --dry-run >/dev/null 2>&1; ok $? 1 "T7c prompt with UK spelling/banned word is blocked before it costs GPU time"
# T8 full job: 4 items, one with a deliberate UK spelling in its label -> report has a FAIL row, still builds sheet + tiles
cat > tests/out/job.json <<'JSON'
{"name":"test-job","out":"tests/out/job","presets":null,"frame":{"size":"1600x2000","tag":"Concept mockup"},"sheet_cols":2,
 "check":{"min_size":"1600x2000","ratio":"4:5"},
 "items":[
  {"id":"wide-tumbler","blank":"samples/blank-tumbler.png","logo":"samples/logo-wide-thin.png","preset":"tumbler-etch","label":"Koi & Co. Demo | 20 oz tumbler"},
  {"id":"pier-stemless","blank":"samples/blank-stemless.png","logo":"samples/logo-north-pier.jpg","preset":"stemless-frost","label":"North Pier Coffee (fictional) | Stemless glass"},
  {"id":"koi-rocks","blank":"samples/blank-rocks.png","logo":"samples/logo-koi.png","preset":"rocks-frost","label":"Koi & Co. Demo | Rocks glass"},
  {"id":"demo-mug","blank":"samples/blank-mug.png","logo":"samples/logo-mug.webp","preset":"mug-print","body":[360,240,900,1080],"label":"Koi & Co. Demo | 11 oz mug, full colour print"}
 ]}
JSON
$K run tests/out/job.json >tests/out/t8.txt 2>&1; ok $? 1 "T8 full job runs end to end and exits 1 because the UK spelling row FAILs"
[ -f tests/out/job/REPORT.md ] && [ -f tests/out/job/sheet.jpg ] && [ "$(ls tests/out/job/tiles | wc -l)" = "4" ]; ok $? 0 "T8b REPORT.md + sheet.jpg + 4 framed tiles written"
echo "----"; echo "passed $P, failed $F"; [ $F = 0 ]
