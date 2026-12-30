#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Full MAX-triplet SDF, one independent simulator per corner on dev172.
set -euo pipefail
cd "$(dirname "$0")/.."
remote() {
    timeout 11000 ssh -o BatchMode=yes -o ConnectTimeout=12 -o ServerAliveInterval=15 \
        -o ServerAliveCountMax=3 dev172 "$@"
}
run=$(remote 'cd ~/work/competitions/wireforge-asic && mkdir -p sdf && mktemp -d sdf/m5_v2-XXXXXXXX')
[[ $run =~ ^sdf/m5_v2-[[:alnum:]]{8}$ ]]
dest="work/competitions/wireforge-asic/$run"
echo "SDF GLS dev172:~/$dest"
COPYFILE_DISABLE=1 tar --format=ustar -cf - scripts/{m5_v2.json,dev172_sdf_gls.sh,sdf_timing.py,sdf_cases.py,sdf_tb.v} \
    test/{test.py,test_protocols.py,sram_model/*.v} tools/{asm,golden}.py programs/*.asm |
    remote "cd $dest && tar --no-same-owner -xf -"
remote "cd $dest && timeout -k 30 10800 bash -se" <<'REMOTE'
set -euo pipefail
root="$HOME/work/competitions/wireforge-asic"
export PATH="$root/venv/bin:$HOME/opt/oss-cad-suite/bin:$PATH"
export TMPDIR="$PWD" PYTHONDONTWRITEBYTECODE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
export PYTHONPATH="$PWD/test:$PWD/scripts:$PWD"
export COCOTB_RANDOM_SEED=22342
unset PYTHONOPTIMIZE MAKEFLAGS COCOTB_TESTCASE COCOTB_TEST_FILTER
pdk="$root/pdk/ciel/ihp-sg13/versions/e73adb4045731ddec21634146d536380057f6a26/ihp-sg13cmos5l"
lib="$pdk/libs.ref/sg13cmos5l_stdcell/verilog"
sram="$pdk/libs.ref/sg13cmos5l_sram/verilog"
for model in test/sram_model/*.v; do cmp "$model" "$sram/$(basename "$model")"; done
ln -s "$lib" cells
ln -s "$sram" macros
python - <<'PY'
from sdf_timing import *
f = json.loads(Path("scripts/m5_v2.json").read_text())
require(re.fullmatch("m5_v2-[a-zA-Z0-9]{8}", f["snapshot"]), "snapshot")
snap = Path("snapshot")
snap.symlink_to(Path("../../m2") / f["snapshot"])
require(digest(snap / "inputs.sha256") == f["inputs"], "frozen inputs")
for suffix, name in (("v", "netlist"), ("gds", "gds")):
    require(digest(snap / "tt_submission" / f"{TOP}.{suffix}") == f[name], name)
for corner in CORNERS:
    source = snap / "runs/m5_v2/final/sdf" / corner / f"{TOP}__{corner}.sdf"
    require(digest(source) == f["sdf"][corner], corner)
    Path(corner).mkdir()
    Path(corner, "original.sdf").symlink_to(Path("..") / source)
PY
(cd snapshot && sha256sum --quiet -c inputs.sha256 outputs.sha256 audit.sha256)
grep -E '  (test/test.py|tools/(asm|golden)\.py)$' snapshot/inputs.sha256 | sha256sum --quiet -c -
ln -s snapshot/tt_submission/tt_um_xioshark_wireforge.v routed.v
python scripts/sdf_timing.py sram macros
sha256sum routed.v scripts/* test/*.py programs/*.asm tools/*.py cells/sg13cmos5l_{udp,stdcell}.v \
    test/sram_model/*.v mem{16,32}.v nom_*/original.sdf > inputs.sha256
flags=(-g2012 -gspecify -ginterconnect -Tmax)
corners=(nom_slow_1p08V_125C nom_typ_1p20V_25C nom_fast_1p32V_m40C)
for c in "${corners[@]}"; do
    (
        cd "$c"
        python ../scripts/sdf_timing.py prepare original.sdf
        iverilog "${flags[@]}" -s ctrl -o ctrl.vvp ../cells/sg13cmos5l_{udp,stdcell}.v ctrl.v 2>control_compile.log
        vvp -N ctrl.vvp +bare >bare.log 2>&1
        vvp -N ctrl.vvp -sdf-verbose >annotated.log 2>&1
        python ../scripts/sdf_timing.py negative
    )
done
# Compile once. Simulator cwd determines the timing.sdf loaded by the harness.
iverilog "${flags[@]}" -s tb -o chip.vvp cells/sg13cmos5l_{udp,stdcell}.v mem{16,32}.v \
    macros/RM_IHPSG13_1P_core_behavioral_bm_bist.v routed.v scripts/sdf_tb.v 2>chip_compile.log
cat > SDF.mk <<'MAKE'
SIM := icarus
COCOTB_TOPLEVEL := tb
TOPLEVEL_LANG := verilog
COCOTB_TEST_MODULES := sdf_cases
COCOTB_PLUSARGS := -sdf-verbose
SIM_ARGS := -N -i
SIM_BUILD := build
WAVES := 0
include $(shell cocotb-config --makefiles)/Makefile.sim
MAKE
pids=()
for c in "${corners[@]}"; do
    (
        cd "$c"
        mkdir build
        ln -s ../../chip.vvp build/sim.vvp
        timeout -k 30 9600 make -f ../SDF.mk >sim.log 2>&1 || { tail -30 sim.log; exit 1; }
        grep 'TESTS=' sim.log
    ) &
    pids+=("$!")
done
failed=0
for pid in "${pids[@]}"; do wait "$pid" || failed=1; done
(( !failed ))
sha256sum --quiet -c inputs.sha256
python scripts/sdf_timing.py collect
sha256sum SDF.mk chip_compile.log chip.vvp inputs.sha256 summary.json \
    nom_*/{meta.json,control.sdf,ctrl.v,timing.sdf,negative.json,annotated.log,bare.log,sim.log,workloads.json,results.xml,*.tsv} > results.sha256
sha256sum --quiet -c results.sha256
REMOTE
mkdir -p artifacts/v2-p2
file=$(mktemp artifacts/v2-p2/sdf-XXXXXXXX)
remote "cd $dest && sha256sum --quiet -c results.sha256 inputs.sha256 && cat summary.json" >"$file"
python3 -B - "$file" "$run" <<'PY'
import json
import sys
from pathlib import Path
sys.path.insert(0, "scripts")
from sdf_timing import CORNERS, digest, require

p = Path(sys.argv[1])
d = json.loads(p.read_text())
require(d["run"] == Path(sys.argv[2]).name and d["status"] == "PASS" and
        d["freeze"] == json.loads(Path("scripts/m5_v2.json").read_text()) and
        set(d["corners"]) == set(CORNERS), "unexpected SDF run")
for name, expected in d["inputs_sha256"].items():
    if name.startswith(("scripts/", "tools/", "test/", "programs/")):
        require(digest(name) == expected, f"changed input {name}")
p.replace(p.with_name("sdf_summary.json"))
PY
