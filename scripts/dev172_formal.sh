#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

remote() {
    timeout 7400 ssh -o ServerAliveCountMax=3 -o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=30 dev172 "$@"
}

read -r snapshot sha gds frozen < <(python3 -B -c '
import json
f = json.load(open("scripts/m5_v2.json"))
print(f["snapshot"], f["netlist"], f["gds"], f["inputs"])')
[[ $snapshot =~ ^m5_v2-[[:alnum:]]{8}$ ]]
for hash in "$sha" "$gds" "$frozen"; do [[ $hash =~ ^[a-f0-9]{64}$ ]]; done
run=$(remote "bash -se -- $snapshot $sha $gds $frozen" <<'REMOTE'
set -euo pipefail
cd "$HOME/work/competitions/wireforge-asic"
top="m2/$1/tt_submission/tt_um_xioshark_wireforge"
sha256sum -c - >&2 <<EOF
$2  $top.v
$3  $top.gds
$4  m2/$1/inputs.sha256
EOF
mktemp -d formal/m5_v2-XXXXXXXX
REMOTE
)
[[ $run =~ ^formal/m5_v2-[[:alnum:]]{8}$ ]]
echo "dev172:~/work/competitions/wireforge-asic/$run"
COPYFILE_DISABLE=1 tar --no-xattrs --exclude='._*' -czf - src/*.v info.yaml scripts/dev172_formal.sh scripts/m5_v2.json \
    formal/*.sby formal/*.ys formal/*.v formal/*.vh formal/*.py |
    remote "cd ~/work/competitions/wireforge-asic/$run && tar -xzf -"

remote "cd ~/work/competitions/wireforge-asic/$run && timeout 7200 bash -se -- $snapshot" <<'REMOTE'
set -euo pipefail
export PATH="$HOME/opt/oss-cad-suite/bin:$PATH"
export TMPDIR="$PWD" PYTHONDONTWRITEBYTECODE=1
snapshot=../../m2/$1
pdk=../../pdk/ciel/ihp-sg13/versions/e73adb4045731ddec21634146d536380057f6a26/ihp-sg13cmos5l/libs.ref
ln -s "$pdk/sg13cmos5l_sram/verilog" sram
ln -s "$pdk/sg13cmos5l_stdcell/lib/sg13cmos5l_stdcell_typ_1p20V_25C.lib" typ.lib
{
    sha256sum "$snapshot"/tt_submission/tt_um_xioshark_wireforge.{v,gds} typ.lib
    yosys -V
    sby --version
    z3 --version
    bitwuzla --version
    iverilog -V 2>&1 | sed -n '1p'
} | tee versions.log
cp "$snapshot/inputs.sha256" frozen.sha256
grep -E '  (src/.*\.v|info.yaml|test/sram_model/.*\.v)$' frozen.sha256 |
    sed 's|  test/sram_model/|  sram/|' > inputs.sha256
[[ $(grep -c '  src/' inputs.sha256) == 7 && $(grep -c '  sram/' inputs.sha256) == 3 ]]
[[ $(wc -l < inputs.sha256) == 11 ]]
sha256sum -c inputs.sha256
sha256sum src/*.v info.yaml scripts/dev172_formal.sh scripts/m5_v2.json formal/*.{sby,ys,v,vh,py} > proof.sha256
cd formal
python3 instrument.py
iverilog -g2005 -DFUNCTIONAL -DSIM -s replay -o replay.out spi.v replay.v ../src/*.v \
    ../sram/RM_IHPSG13_1P_{512x16_c2,512x32_c2,core_behavioral}_bm_bist.v
vvp replay.out | tee replay.log

run_sby() {
    local log="$1.log" rc=0
    shift
    sby -j 4 "$@" > "$log" 2>&1 || rc=$?
    if (( rc )); then
        tail -20 "$log" >&2
        return "$rc"
    fi
    grep 'DONE (' "$log"
}
run_sby age contracts.sby age_cover &
age=$!
run_sby top safety.sby bmc prove cover
rc=0
sby safety.sby negative > negative.log 2>&1 || rc=$?
[[ $rc == 2 && -s safety_negative/engine_0/trace.vcd ]]
grep -q '^FAIL' safety_negative/status
line=$(grep -nF 'assert (uo_out[1] == 0);' top.v | cut -d: -f1)
grep -F "Assert failed in top_safety: top.v:$line." negative.log
[[ $(grep -c 'Assert failed' negative.log) == 1 ]]
echo 'EXPECTED FAIL: broken reset assertion (rc=2)'

run_sby contracts contracts.sby bmc prove
run_sby witnesses contracts.sby core_cover fifo8_cover fifo16_cover cap_cover train_cover host_cover &
witnesses=$!
run_sby directed safety.sby spi bus collision
wait "$witnesses"
wait "$age"
python3 -u equiv.py | tee equiv.log
echo "$SECONDS" > elapsed.txt
python3 check.py --record
python3 check.py
python3 test_check.py
sha256sum result.json evidence.zip
REMOTE
