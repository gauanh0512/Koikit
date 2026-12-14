#!/bin/bash
# Child stderr must not be fatal, and generate output names must stay stable.
# Runs the emitted .ps1 in PowerShell 7 (/tmp/pwsh/pwsh) with stub child scripts.
# Each emitted script gets "$PSNativeCommandUseErrorActionPreference = $true" inserted
# after its 'Stop' line, so native stderr is treated as an error record under 'Stop'
# as far as pwsh 7 allows.
cd "$(dirname "$0")/.."; O=tests/out3; rm -rf $O; mkdir -p $O/stubs $O/bin $O/ks; P=0; F=0
ok(){ if [ "$1" = "$2" ]; then echo "PASS  $3"; P=$((P+1)); else echo "FAIL  $3 (got $1, want $2)"; F=$((F+1)); fi; }
PWSH=/tmp/pwsh/pwsh
cp kstudio_comfy.py $O/ks/
printf '#!/bin/bash\necho "0, 45"\n' > $O/bin/nvidia-smi
printf '#!/bin/bash\nexec /tmp/pwsh/pwsh -NoProfile "$@"\n' > $O/bin/powershell
chmod +x $O/bin/*; export PATH="$PWD/$O/bin:$PATH"

mkstub(){ cat > $O/stubs/$1 <<'PS'
param([string]$Model,[int]$Width,[int]$Height,[int]$Count=1,[string]$Prompt,[string]$Negative,[int]$Seed,[string]$In,[double]$Megapixels,[string]$Out,[int]$Scale,[string]$Image,[int]$Seconds,[string]$Quality,[switch]$Fast)
[Console]::Error.WriteLine('Done in 3.6 s')
Write-Output 'Starting ComfyUI...'
if ($env:MODE_EXIT -eq '1') { [Console]::Error.WriteLine('boom'); exit 1 }
if ($env:MODE_NOFILE -eq '1') { exit 0 }
$n = 1; if ($Count -gt 1) { $n = $Count }
for ($k = 1; $k -le $n; $k++) { $f = Join-Path $PSScriptRoot ("img_" + $k + ".png"); Set-Content -LiteralPath $f -Value 'png'; Write-Output $f }
exit 0
PS
}
for s in generate.ps1 edit.ps1 generate_video.ps1 upscale.ps1; do mkstub $s; done

emit(){
  echo "$2" | sed -e "s#OUTDIR#$PWD/$O/out_$1#g" -e "s#LOCKFILE#$PWD/$O/lock_$1#g" -e "s#SCRIPTSDIR#$PWD/$O/stubs#" > $O/$1.json
  python3 kstudio.py render $O/$1.json --emit-ps1 $O/$1.ps1 >/dev/null
  sed -i "s/^\$ErrorActionPreference = 'Stop'/\$ErrorActionPreference = 'Stop'\r\n\$PSNativeCommandUseErrorActionPreference = \$true/" $O/$1.ps1
}
GEN='{"name":"t","out":"OUTDIR","lock":"LOCKFILE","scripts_dir":"SCRIPTSDIR","generate":[{"name":"schnell__stemless","model":"flux","prompt":"plain glass","seeds":[11]}]}'
ALL='{"name":"t","out":"OUTDIR","lock":"LOCKFILE","scripts_dir":"SCRIPTSDIR","generate":[{"name":"g","model":"flux","prompt":"plain glass","seeds":[11]}],"edit":[{"name":"e","in":"x.png","prompt":"add logo","takes":1}],"upscale":{"in":"OUTDIR","out":"OUTDIR"},"wan":{"jobs":[{"name":"w","prompt":"orbit","seconds":2}]}}'

emit e1 "$GEN"
$PWSH -NoProfile -File $O/e1.ps1 > $O/e1.txt 2>&1; ok $? 0 "E1 generate child writes stderr + exit 0: run succeeds (exit 0)"
[ ! -e $O/out_e1/_FAILED.txt ] && [ -f $O/out_e1/schnell__stemless__s11.png ]; ok $? 0 "E1b output is named schnell__stemless__s11.png (no _v1), no _FAILED.txt"
grep -q "Done in 3.6 s" $O/out_e1/_child-log.txt; ok $? 0 "E1c stderr text was captured into _child-log.txt as plain text"
[ ! -e $O/lock_e1 ]; ok $? 0 "E1d own lock released"
emit e2 "$GEN"
MODE_EXIT=1 $PWSH -NoProfile -File $O/e2.ps1 > $O/e2.txt 2>&1; ok $? 2 "E2 generate child exits 1: run exits 2"
grep -q "exit code 1" $O/out_e2/_FAILED.txt 2>/dev/null; ok $? 0 "E2b _FAILED.txt records 'exit code 1'"
[ ! -e $O/lock_e2 ]; ok $? 0 "E2c own lock released after failure"
emit e3 "$GEN"
MODE_NOFILE=1 $PWSH -NoProfile -File $O/e3.ps1 > $O/e3.txt 2>&1; ok $? 2 "E3 child exit 0 but no output file: run exits 2"
grep -q "no output file" $O/out_e3/_FAILED.txt 2>/dev/null; ok $? 0 "E3b _FAILED.txt records 'no output file'"
emit e4 "$ALL"
$PWSH -NoProfile -File $O/e4.ps1 > $O/e4.txt 2>&1; ok $? 0 "E4 generate + edit + upscale + generate_video all write stderr and exit 0: run succeeds"
[ "$(grep -c '^=== ' $O/out_e4/_child-log.txt)" = "4" ] && [ ! -e $O/out_e4/_FAILED.txt ]; ok $? 0 "E4b 4 child calls logged, none failed"
emit e5 "$ALL"
MODE_EXIT=1 $PWSH -NoProfile -File $O/e5.ps1 > $O/e5.txt 2>&1; ok $? 2 "E5 every child exits 1: run exits 2"
[ "$(grep -c 'exit code 1' $O/out_e5/_FAILED.txt)" = "4" ]; ok $? 0 "E5b all 4 child calls (generate, edit, upscale, video) recorded as failed"
emit e6 '{"name":"t","out":"OUTDIR","lock":"LOCKFILE","scripts_dir":"SCRIPTSDIR","generate":[{"name":"rocks","model":"flux","prompt":"plain glass","count":2},{"name":"mug","model":"flux","prompt":"plain mug","count":1}]}'
$PWSH -NoProfile -File $O/e6.ps1 > $O/e6.txt 2>&1; ok $? 0 "E6 count 2 and count 1 jobs run"
[ -f $O/out_e6/rocks_v1.png ] && [ -f $O/out_e6/rocks_v2.png ] && [ -f $O/out_e6/mug.png ]; ok $? 0 "E6b count 2 -> rocks_v1.png + rocks_v2.png; count 1 -> mug.png"
python3 kstudio.py render ab/ab-render.json --dry-run > $O/comfy.txt
grep -q 'Invoke-Child { & "python"' $O/comfy.txt && grep -q 'Fail-Job "comfy" ("exit code "' $O/comfy.txt; ok $? 0 "E7 comfy step goes through Invoke-Child and fails on non-zero exit"
python3 kstudio.py render sample-render.json --dry-run > $O/sample.txt
! grep -q '2>&1 | Out-String' $O/sample.txt && [ "$(grep -c 'Invoke-Child {' $O/sample.txt)" = "7" ]; ok $? 0 "E8 all 7 child calls in sample-render go through Invoke-Child"
! grep -q "_v1" $O/sample.txt; ok $? 0 "E8b no _v1 naming left in the emitted script"

cat > $O/probe_child.ps1 <<'PS'
[Console]::Error.WriteLine('Done in 3.6 s'); Write-Output 'ok'; exit 0
PS
cat > $O/probe.ps1 <<'PS'
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
try { $r = & /tmp/pwsh/pwsh -NoProfile -File (Join-Path $PSScriptRoot 'probe_child.ps1') 2>&1; Write-Output ('NO-TERMINATE types=' + (($r | ForEach-Object { $_.GetType().Name }) -join ',')) } catch { Write-Output ('TERMINATED ' + $_.Exception.GetType().Name) }
PS
echo "PROBE (pwsh 7, Stop + native error pref): $($PWSH -NoProfile -File $O/probe.ps1 2>&1 | tail -1)"
echo "----"; echo "stderr/naming tests: passed $P, failed $F"; [ $F = 0 ]
