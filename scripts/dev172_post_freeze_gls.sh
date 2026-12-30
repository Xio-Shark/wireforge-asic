#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Isolated, functional GLS. No checkout or RTL in the simulation directory.
set -euo pipefail
cd "$(dirname "$0")/.."
jobs=${GLS_JOBS:-8}
[[ $jobs =~ ^([1-9]|1[0-6])$ ]] || { echo "GLS_JOBS must be 1..16" >&2; exit 2; }
remote() {
    timeout "$1" ssh -o BatchMode=yes -o ConnectTimeout=12 -o ServerAliveInterval=15 \
        -o ServerAliveCountMax=4 dev172 "${@:2}"
}
snapshot=m5_v2-wngI5hIV
sha=355760909853ec1925964f623b26f5ccb91e42fa69c430ca0c549a14b71bf1ff
inputs=54f084f48f89621da45284da47b25b1fe68aa47cdc6ce7f56b7e19e7dacd75cb
base=work/competitions/wireforge-asic
out=artifacts/v2-p3
mkdir -p "$out"
stage=$(mktemp -d "$out/incoming.XXXXXXXX")
remote 45 "cat $base/m2/$snapshot/inputs.sha256" > "$stage/frozen.sha256"
echo "$inputs  $stage/frozen.sha256" | sha256sum -c -
grep -E '  src/.*\.(v|tcl)$' "$stage/frozen.sha256" > "$stage/rtl.sha256"
sha256sum -c "$stage/rtl.sha256"
python3 -B - "$stage/rtl.sha256" "$snapshot" "$sha" "$inputs" <<'PY'
from pathlib import Path
import json, sys
m = json.loads(Path("scripts/m5_v2.json").read_text())
assert [m[k] for k in ("snapshot", "netlist", "inputs")] == sys.argv[2:]
assert {Path(x.split()[1]) for x in Path(sys.argv[1]).read_text().splitlines()} == (
    set(Path("src").glob("*.v")) | {Path("src/pdn_cfg.tcl")})
PY
run=$(remote 90 "bash -se -- $snapshot $sha $inputs" <<'REMOTE'
set -euo pipefail
cd "$HOME/work/competitions/wireforge-asic"
(cd "m2/$1"; echo "$3  inputs.sha256" | sha256sum --quiet -c -; sha256sum --quiet -c inputs.sha256)
nl=m2/$1/tt_submission/tt_um_xioshark_wireforge.v
echo "$2  $nl" | sha256sum --quiet -c -
dir=$(mktemp -d gls/p3-XXXXXXXX)
mkdir "$dir/test"
install -m 444 "$nl" "$dir/test/gate_level_netlist.v"
echo "$dir"
REMOTE
)
[[ $run =~ ^gls/p3-[[:alnum:]]{8}$ ]]
dest=$base/$run
echo "Functional GLS dev172:~/$dest"
COPYFILE_DISABLE=1 tar --format=ustar -cf - test/{Makefile,tb.v,test_post_freeze.py,sram_model/*.v} \
    tools/{asm,golden,test_post_freeze}.py programs/post_freeze/*.asm scripts/dev172_post_freeze_gls.sh |
    remote 90 "cd $dest && tar --no-same-owner -xf -"
remote 7400 "cd $dest && timeout 7200 bash -se -- $snapshot $sha $inputs $jobs" <<'REMOTE'
set -euo pipefail
root="$HOME/work/competitions/wireforge-asic"
export PATH="$root/venv/bin:$HOME/opt/oss-cad-suite/bin:$PATH"
export PYTHONDONTWRITEBYTECODE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 COCOTB_RANDOM_SEED=22342
unset COCOTB_TEST_MODULES COCOTB_TEST_FILTER COCOTB_TESTCASE TESTCASE MODULE MAKEFLAGS PYTHONOPTIMIZE
export PDK=ihp-sg13cmos5l
rev=e73adb4045731ddec21634146d536380057f6a26
export PDK_ROOT="$root/pdk/ciel/ihp-sg13/versions/$rev"
test "$(cat "$PDK_ROOT/$PDK/SOURCES")" = "IHP-Open-PDK $rev"
for model in test/sram_model/*.v; do
    cmp "$model" "$PDK_ROOT/$PDK/libs.ref/sg13cmos5l_sram/verilog/${model##*/}"
done
echo "$2  test/gate_level_netlist.v" | sha256sum -c -
grep -E '  (test/(Makefile|tb.v|sram_model/.*)|tools/(asm|golden)\.py)$' "$root/m2/$1/inputs.sha256" |
    sha256sum --quiet -c -
sha256sum test/{Makefile,tb.v,*.py,sram_model/*.v,gate_level_netlist.v} tools/*.py \
    programs/post_freeze/*.asm scripts/*.sh > inputs.sha256

# One Test object per vvp. A filter would insert skipped testcases in the XML.
cat > test/gls_case.py <<'PY'
import hashlib
import json
import os
import test_post_freeze as suite

selected = getattr(suite, os.environ["CASE"])
original = suite.peers.image
load = suite.Pins.load
images = {}

def image(name, **params):
    words = original(name, **params)
    images[tuple(words)] = dict(source=name, defines=params, words=len(words))
    return words

async def observe(self, bank, words):
    await load(self, bank, words)
    if bank < 2:
        digest = hashlib.sha256(b"".join(w.to_bytes(2,"big") for w in words)).hexdigest()
        with open(os.environ["LOADS"], "a") as stream:
            print(json.dumps(dict(images[tuple(words)], bank=bank, sha256_be=digest)), file=stream)

suite.peers.image = image
suite.Pins.load = observe
PY
cat > run.py <<'PY'
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from time import monotonic
import xml.etree.ElementTree as ET

snapshot, nl, frozen, jobs, rev = sys.argv[1:]
cases = """onewire dht flagship lin ps2 can20a swd hdlc nec mdio manchester
           dmx512 i2s pulse_width ws2812b jtag""".split()
trace = Path("flagship_4act_trace.json").resolve()

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def run(name):
    folder = Path("test") / name
    folder.mkdir()
    xml = folder / "result.xml"
    log = folder / "make.log"
    loads = folder / "loads.jsonl"
    env = dict(os.environ, CASE=name, LOADS=str(loads.resolve()), TMPDIR=str(folder.resolve()))
    if name == "flagship":
        env["WF_GLS_TRACE"] = str(trace)
    cmd = ["make","-C","test","GATES=yes","PROBES=0","SIM=icarus","WAVES=0",
           "COCOTB_TEST_MODULES=gls_case", f"SIM_BUILD={name}/build",
           f"COCOTB_RESULTS_FILE={name}/result.xml"]
    with log.open("w") as file:
        code = subprocess.call(cmd, env=env, stdout=file, stderr=subprocess.STDOUT, timeout=5400)
    text = log.read_text()
    if code:
        print(name, text[-3500:], flush=True)
        raise RuntimeError(name)
    compile_cmd, = [line for line in text.splitlines() if "/iverilog -o " in line]
    assert all(k in compile_cmd for k in ("-DGL_TEST", "-DFUNCTIONAL", "-DSIM",
               "/gate_level_netlist.v","sg13cmos5l_io.v","sg13cmos5l_stdcell.v","sg13cmos5l_udp.v"))
    assert "/src/" not in compile_cmd and compile_cmd.count("/test/sram_model/") == 3
    tree = ET.parse(xml)
    test, = tree.findall(".//testcase")
    assert not any(tree.findall(".//"+tag) for tag in ("skipped","error","failure"))
    assert (test.get("classname"),test.get("name")) == ("test_post_freeze",name)
    ns = float(test.get("sim_time_ns"))
    clocks = round(ns / 20.83)
    assert clocks > 0 and abs(ns - clocks*20.83) < 0.001
    firmware = list(map(json.loads,loads.read_text().splitlines()))
    assert firmware and all(0 < item["words"] <= 512 for item in firmware)
    print(f"PASS {name} {clocks} clocks",flush=True)
    return dict(case=name, status="PASS", clocks=clocks, seconds=float(test.get("time")),
                xml_sha256=digest(xml), log_sha256=digest(log), loads=firmware)

start = monotonic()
with ThreadPoolExecutor(max_workers=int(jobs)) as pool:
    results = list(pool.map(run,cases))
images = {r["source"] for case in results for r in case["loads"]}
assert len(set(cases)) == len(results) == 16
assert images == {p.stem for p in Path("programs/post_freeze").glob("*.asm")}
data = json.loads(trace.read_text())
assert data["cycles"] == next(r["clocks"] for r in results if r["case"]=="flagship")
assert data["rows"][0][0] == 0 and data["trials"][0]["decoded"][-1] == "d335ef50"
identity = dict(snapshot=snapshot, sha256=nl, run=Path.cwd().name)
data.update(identity)
trace.write_text(json.dumps(data,separators=(",",":"))+"\n")
inputs = {p:h for h,p in (x.split() for x in Path("inputs.sha256").read_text().splitlines())}
summary = dict(identity, frozen_inputs_sha256=frozen, inputs_sha256=inputs,
               passed=len(results), failed=0, skipped=0, cases=results, period_ps=20830,
               total_clocks=sum(r["clocks"] for r in results), jobs=int(jobs),
               wall_s=round(monotonic()-start,3), pdk=os.environ["PDK"], pdk_revision=rev,
               cocotb=subprocess.check_output(["cocotb-config","--version"],text=True).strip(),
               simulator=subprocess.check_output(["iverilog","-V"],text=True,
                         stderr=subprocess.STDOUT).splitlines()[0],
               probes=0, sdf=False, trace_sha256=digest(trace))
Path("post_freeze_gls_summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True)+"\n")
print(f'GLS TESTS=16 PASS=16 FAIL=0 SKIP=0 images={len(images)} clocks={summary["total_clocks"]}')
PY
python run.py "$@" "$rev"
sha256sum --quiet -c inputs.sha256
echo "$2  $root/m2/$1/tt_submission/tt_um_xioshark_wireforge.v" | sha256sum -c -
sha256sum run.py test/gls_case.py test/*/{make.log,result.xml,loads.jsonl} *.json > results.sha256
REMOTE

remote 120 "cd $dest && sha256sum --quiet -c results.sha256 && tar -cf - *.json results.sha256" |
    tar -C "$stage" -xf -
sha256sum -c "$stage/rtl.sha256"
python3 -B - "$stage" "$snapshot" "$sha" "$run" <<'PY'
import hashlib, json, sys
from pathlib import Path
stage = Path(sys.argv[1])
summary = stage / "post_freeze_gls_summary.json"
trace = stage / "flagship_4act_trace.json"
r = json.loads(summary.read_text())
assert r["snapshot"] == sys.argv[2] and r["sha256"] == sys.argv[3] and r["run"] == Path(sys.argv[4]).name
assert (r["passed"], r["failed"], r["skipped"]) == (16,0,0)
assert hashlib.sha256(trace.read_bytes()).hexdigest() == r["trace_sha256"]
for name, expected in r["inputs_sha256"].items():
    actual = r["sha256"] if name == "test/gate_level_netlist.v" else hashlib.sha256(Path(name).read_bytes()).hexdigest()
    if actual != expected:
        sys.exit(f"input mismatch {name}")
for path in (trace, stage/"results.sha256", stage/"frozen.sha256", stage/"rtl.sha256", summary):
    path.replace(stage.parent / path.name)
stage.rmdir()
PY
