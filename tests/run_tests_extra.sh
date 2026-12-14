#!/bin/bash
# Extra tests: run --out, and the RENDERING.lock safety of the generated .ps1.
# The .ps1 tests run in PowerShell 7 (/tmp/pwsh/pwsh) with stub generate.ps1 / nvidia-smi.
cd "$(dirname "$0")/.."; K="python3 kstudio.py"; O=tests/out2; rm -rf $O; mkdir -p $O; P=0; F=0
ok(){ if [ "$1" = "$2" ]; then echo "PASS  $3"; P=$((P+1)); else echo "FAIL  $3 (got $1, want $2)"; F=$((F+1)); fi; }
PWSH=/tmp/pwsh/pwsh
$K run sample-job.json --out $O/elsewhere >$O/r1.txt 2>&1; ok $? 0 "R1 run --out DIR writes to DIR"
[ -f $O/elsewhere/REPORT.md ] && [ -f $O/elsewhere/sheet.jpg ]; ok $? 0 "R1b REPORT.md + sheet.jpg are in the --out folder"
rm -rf out; $K run sample-job.json >$O/r2.txt 2>&1; ok $? 0 "R2 run without --out still uses the job file's out (out/sample-job)"
[ -f out/sample-job/REPORT.md ]; ok $? 0 "R2b default output folder unchanged"; rm -rf out
cat > $O/lock.json <<'JSON'
{"name":"locktest","out":"OUTDIR","lock":"LOCKFILE","scripts_dir":"SCRIPTSDIR","generate":[{"name":"mug","model":"flux","prompt":"plain mug","seeds":[1]}]}
JSON
mk(){
  sed -e "s#OUTDIR#$PWD/$O/$2#" -e "s#LOCKFILE#$PWD/$O/$3#" -e "s#SCRIPTSDIR#$PWD/$O/stubs#" $O/lock.json > $O/$1.json
  python3 - "$O/$1.json" "${4:-}" <<'PY'
import json,sys
p=sys.argv[1]; d=json.load(open(p))
if len(sys.argv)>2 and sys.argv[2]: d.update(json.loads(sys.argv[2]))
json.dump(d,open(p,'w'))
PY
  python3 kstudio.py render $O/$1.json --emit-ps1 $O/$1.ps1 >/dev/null
}
mkdir -p $O/stubs $O/bin
stub_ok(){ cat > $O/stubs/generate.ps1 <<'PS'
param([string]$Model,[int]$Width,[int]$Height,[int]$Count,[string]$Prompt,[string]$Negative,[int]$Seed)
$f = Join-Path $PSScriptRoot ("gen_" + $Seed + ".png"); Set-Content -LiteralPath $f -Value 'png'
$f
PS
}
stub_ok
printf '#!/bin/bash\necho "${FAKE_UTIL:-0}, 45"\n' > $O/bin/nvidia-smi
printf '#!/bin/bash\nexec /tmp/pwsh/pwsh -NoProfile "$@"\n' > $O/bin/powershell
chmod +x $O/bin/*
export PATH="$PWD/$O/bin:$PATH"
if [ ! -x $PWSH ]; then echo "SKIP lock execution tests: $PWSH missing"; else
mk l1 out_l1 held.lock
printf 'other-job gallery-samples 02-05' > $O/held.lock; cp $O/held.lock $O/held.lock.orig
$PWSH -NoProfile -File $O/l1.ps1 > $O/l1.txt 2>&1; ok $? 3 "L1 lock held by another job: script exits 3"
cmp -s $O/held.lock $O/held.lock.orig && [ -f $O/held.lock ]; ok $? 0 "L1b the other job's RENDERING.lock is still there, unchanged"
grep -q "ABORT" $O/l1.txt; ok $? 0 "L1c says ABORT and names the holder"
mk l2 out_l2 free.lock
$PWSH -NoProfile -File $O/l2.ps1 > $O/l2.txt 2>&1; ok $? 0 "L2 no lock: script runs to the end"
[ ! -e $O/free.lock ]; ok $? 0 "L2b its own lock is removed afterwards"
ls $O/out_l2/mug__s1.png >/dev/null 2>&1; ok $? 0 "L2c stub render output collected"
cat > $O/stubs/generate.ps1 <<'PS'
param([string]$Model,[int]$Width,[int]$Height,[int]$Count,[string]$Prompt,[string]$Negative,[int]$Seed)
Set-Content -LiteralPath $env:SWAP_LOCK -Value 'someone-else took over'
$f = Join-Path $PSScriptRoot ("gen_" + $Seed + ".png"); Set-Content -LiteralPath $f -Value 'png'
$f
PS
mk l3 out_l3 swap.lock
SWAP_LOCK="$PWD/$O/swap.lock" $PWSH -NoProfile -File $O/l3.ps1 > $O/l3.txt 2>&1
grep -q "someone-else took over" $O/swap.lock 2>/dev/null; ok $? 0 "L3 lock swapped mid-run by another job: theirs is left alone"
cat > $O/stubs/generate.ps1 <<'PS'
param([string]$Model,[int]$Width,[int]$Height,[int]$Count,[string]$Prompt,[string]$Negative,[int]$Seed)
throw 'stub failure'
PS
mk l4 out_l4 fail.lock
$PWSH -NoProfile -File $O/l4.ps1 > $O/l4.txt 2>&1; R=$?
[ ! -e $O/fail.lock ] && [ $R != 0 ]; ok $? 0 "L4 render step throws: script fails but releases its OWN lock"
stub_ok
mk l5 out_l5 wait.lock '{"wait_idle_min":1,"poll_sec":1}'
echo 'other job' > $O/wait.lock
( sleep 6; rm -f $O/wait.lock ) &
$PWSH -NoProfile -File $O/l5.ps1 > $O/l5.txt 2>&1; ok $? 0 "L5 waits while another lock is held, then runs after it is released"
grep -q "waiting for idle GPU" $O/l5.txt; ok $? 0 "L5b logged the wait"
[ ! -e $O/wait.lock ]; ok $? 0 "L5c own lock released at end"
mk l6 out_l6 busy.lock '{"wait_idle_min":0.02,"poll_sec":1}'
FAKE_UTIL=90 $PWSH -NoProfile -File $O/l6.ps1 > $O/l6.txt 2>&1; ok $? 3 "L6 GPU busy until timeout: exits 3"
[ ! -e $O/busy.lock ]; ok $? 0 "L6b no lock created"
fi
python3 kstudio.py render sample-render.json --dry-run > $O/s.txt
grep -q "generate_video.ps1" $O/s.txt && ! grep -q "REPLACE_WITH_REAL" $O/s.txt; ok $? 0 "S1 Wan step uses generate_video.ps1, placeholder gone"
grep -q 'upscale.ps1") -In .* -Out .* -Scale 4 -Model realesrgan-x4plus' $O/s.txt; ok $? 0 "S2 upscale uses -In -Out -Scale -Model"
grep -q "finally { Release-Lock }" $O/s.txt && ! grep -q "finally { Remove-Item \$Lock" $O/s.txt; ok $? 0 "S3 finally calls Release-Lock (ownership checked), no bare Remove-Item"
echo '{"out":"x","generate":[{"name":"z","model":"zimage","prompt":"mug"}]}' > $O/bad.json
python3 kstudio.py render $O/bad.json --dry-run >/dev/null 2>&1; ok $? 1 "S4 unknown generate model is refused (new models go through the comfy block)"
echo "----"; echo "extra tests: passed $P, failed $F"; [ $F = 0 ]
