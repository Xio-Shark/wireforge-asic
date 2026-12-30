#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Functional post-route simulation of the frozen m5_v2 snapshot. No shared checkout.
set -euo pipefail
cd "$(dirname "$0")/.."
jobs=${GLS_JOBS:-8}
[[ $jobs =~ ^([1-9]|1[0-5])$ ]] || { echo "GLS_JOBS must be 1..15" >&2; exit 2; }
read -r snapshot sha gds frozen < <(python3 -B -c '
import json
f = json.load(open("scripts/m5_v2.json"))
print(f["snapshot"], f["netlist"], f["gds"], f["inputs"])')
[[ $snapshot =~ ^m5_v2-[[:alnum:]]{8}$ ]]
for hash in "$sha" "$gds" "$frozen"; do [[ $hash =~ ^[a-f0-9]{64}$ ]]; done
remote() {
    timeout "$1" ssh -o BatchMode=yes -o ConnectTimeout=12 -o ServerAliveInterval=15 \
        -o ServerAliveCountMax=3 dev172 "${@:2}"
}
run=$(remote 60 "bash -se -- $sha $gds $snapshot $frozen" <<'REMOTE'
set -euo pipefail
cd "$HOME/work/competitions/wireforge-asic"
nl=m2/$3/tt_submission/tt_um_xioshark_wireforge.v
echo "$1  $nl" | sha256sum --quiet -c -
echo "$2  ${nl%.v}.gds" | sha256sum --quiet -c -
(
    cd "m2/$3"
    echo "$4  inputs.sha256" | sha256sum --quiet -c -
    sha256sum --quiet -c inputs.sha256
)
mkdir -p gls
dir=$(mktemp -d gls/m5_v2-XXXXXXXX)
mkdir "$dir/test"
install -m 444 "$nl" "$dir/test/gate_level_netlist.v"
echo "$1  $dir/test/gate_level_netlist.v" | sha256sum --quiet -c -
echo "$dir"
REMOTE
)
[[ $run =~ ^gls/m5_v2-[[:alnum:]]{8}$ ]] || { echo "Invalid run path" >&2; exit 1; }
dest="work/competitions/wireforge-asic/$run"
echo "GLS dev172:~/$dest"
COPYFILE_DISABLE=1 tar --format=ustar -cf - test/{Makefile,tb.v,test*.py,sram_model/*.v} tools/{asm,golden,mutate}.py programs/*.asm |
    remote 90 "cd $dest && tar --no-same-owner -xf -"
remote 7400 "cd $dest && timeout 7200 bash -se -- $sha $jobs $gds $snapshot" <<'REMOTE'
set -euo pipefail
root="$HOME/work/competitions/wireforge-asic"
export PATH="$root/venv/bin:$HOME/opt/oss-cad-suite/bin:$PATH"
export PYTHONDONTWRITEBYTECODE=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 COCOTB_RANDOM_SEED=22342
unset COCOTB_TEST_MODULES COCOTB_TEST_FILTER COCOTB_TESTCASE TESTCASE MODULE MAKEFLAGS PYTHONOPTIMIZE
mkdir tmp
export TMPDIR="$PWD/tmp"
export PDK=ihp-sg13cmos5l
rev=e73adb4045731ddec21634146d536380057f6a26
export PDK_ROOT="$root/pdk/ciel/ihp-sg13/versions/$rev"
test "$(cat "$PDK_ROOT/$PDK/SOURCES")" = "IHP-Open-PDK $rev"
for model in test/sram_model/*.v; do
    cmp "$model" "$PDK_ROOT/$PDK/libs.ref/sg13cmos5l_sram/verilog/${model##*/}"
done
echo "$1  test/gate_level_netlist.v" | sha256sum --quiet -c -
sha256sum test/{Makefile,tb.v,test*.py,sram_model/*.v,gate_level_netlist.v} tools/{asm,golden,mutate}.py programs/*.asm > inputs.sha256

# Verify the shared testbench, model and tool inputs against the V2 manifest.
grep -E '  (test/|tools/(asm|golden)\.py$)' "$root/m2/$4/inputs.sha256" | sha256sum --quiet -c -

cat > test/observe_collision.py <<'PY'
import json
from pathlib import Path

import cocotb
from test_protocols import Pins


class Replay(Pins):
    async def tick(self, *args, **kwargs):
        miso = await super().tick(*args, **kwargs)
        edge = self.cycles - self.start - 1
        if edge in (641, 648, 649):
            self.bus.append(dict(edge=edge, irq_n=(self.uo >> 1) & 1, oe=self.oe, out=self.out))
        return miso


@cocotb.test()
async def observe(dut):
    assert not hasattr(dut, "shared_state")
    b = Replay(dut)
    b.ui, b.uio = 0x0c, 0
    traces = []
    for ctrl in (0x01, 0x41):
        b.start, b.bus = b.cycles, []
        for _ in range(6):
            await b.tick(reset=True)
        await b.spi(bytes.fromhex("10 00 00 10 63 50 01 01 00"))
        await b.ctrl(1)
        await b.ctrl(ctrl)
        assert b.cycles - b.start == 648
        await b.idle(2)
        status = await b.status()
        pc = await b.read(0x12)
        traces.append(dict(ctrl=ctrl, bus=b.bus, status=status.hex(), fault_pc=pc,
                           fault_own=status[2] & 1))
    Path("observation.json").write_text(json.dumps(traces, indent=2) + "\n")
    for trace in traces:
        assert trace["status"] == "26040108" and trace["fault_pc"] == 1, trace
        assert trace["bus"] == [dict(edge=t, irq_n=0, oe=0, out=0) for t in (641, 648, 649)], trace
PY

# Import exactly one original cocotb Test object per process. A TEST_FILTER would
# add spurious <skipped/> entries to the XML. Observe only public pin transactions.
cat > test/gls_case.py <<'PY'
import importlib
import json
import os

module, name = os.environ["GLS_CASE"].split(".")
suite = importlib.import_module(module)
selected = getattr(suite, name)


def record(**fields):
    with open(os.environ["GLS_TRACE"], "a") as stream:
        print(json.dumps(fields), file=stream)


if module == "test_protocols":
    assemble_image = suite.image

    def image(program, **defines):
        words = assemble_image(program, **defines)
        record(program=program, defines=defines, words=len(words))
        return words

    suite.image = image


if name.startswith(("usb_ls_", "inline_")):
    class Recorder(suite.Pins):
        async def boot(self, *args, **kwargs):
            self.frame = None
            await super().boot(*args, **kwargs)
            self.start = self.cycles
            if name.startswith("usb_ls_"):
                self.frame = dict(crc_width=kwargs["crc"][0], runs=[])
            elif kwargs.get("capture") == 7 and kwargs.get("crc"):
                self.frame = dict(tap_cycles=[])

        async def tick(self, ui=None, uio=None, reset=False):
            miso = await super().tick(ui, uio, reset)
            if self.frame is None:
                return miso
            t = self.cycles - self.start - 1
            if "tap_cycles" in self.frame:
                # The tied bus samples the previous falling-edge OE on the next tick.
                if self.oe & 4:
                    self.frame["tap_cycles"].append(t + 1)
            else:
                if name.startswith("usb_ls_tx"):
                    level = self.out if self.oe else None
                else:
                    level = uio if ui is None else None
                if level is not None:
                    runs = self.frame["runs"]
                    if not runs or runs[-1][2] != level or runs[-1][1] != t:
                        runs.append([t, t, level])
                    runs[-1][1] = t + 1
            return miso

        async def pop(self, bank=0):
            data = await super().pop(bank)
            if self.frame is not None:
                self.frame["rx_fifo_hex"] = data.hex()
                if "runs" in self.frame:
                    record(usb=self.frame)
                    self.frame = None
            return data

        async def fetch(self, bank, addr, count, **kwargs):
            words = await super().fetch(bank, addr, count, **kwargs)
            if self.frame is not None and "tap_cycles" in self.frame and bank == 2 and addr == 0:
                cycle = 2  # CAP_CTL at 4 samples the pad from 2
                events = []
                for word in words:
                    cycle += (word >> 16) + 1
                    events.append(dict(cycle=cycle, delta=word >> 16, pins=word & 0xffff))
                record(mitm=dict(self.frame, events=events))
                self.frame = None
            return words

    suite.Pins = Recorder
PY

cat > run_gls.py <<'PY'
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from time import monotonic
import xml.etree.ElementTree as ET

from tools.mutate import ALL, SUITE

edges = dict(selected_during_reset=791, host_and_memories=26516, dual_core_and_trace=18501,
             step_pause_fifos_and_resume=7823, arbitration_and_rearm=515925,
             alu_pins_waits_and_faults=23631, unbounded_evt_csr_timeout=6709, timeouts_events_and_crc=23951,
             concurrent_traffic=21781)


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def decode_capture(frame):
    # Sample the two captured lines independently at each 64-clock cell centre.
    events = frame["events"]
    for pin, bus in enumerate(("upstream", "downstream")):
        start = next(e["cycle"] for e in events if not (e["pins"] & (1 << pin)))
        value = 0
        for bit in range(1, 33):
            centre = start + bit * 64 + 32
            sample = next(e for e in reversed(events) if e["cycle"] <= centre)
            value = (value << 1) | ((sample["pins"] >> pin) & 1)
        frame[bus + "_hex"] = f"{value:08x}"
        frame[bus + "_start"] = start


def decode_usb(frame):
    # The tested SYNC and PID fields have no stuffing. Even at 1.5% skew,
    # 16 nominal mid-cell samples stay inside the transmitted symbols.
    runs = frame["runs"]
    start = runs[0][0]
    prev = 2
    header = 0
    for bit in range(16):
        centre = start + bit * 32 + 16
        level = next(level for a, b, level in runs if a <= centre < b)
        header |= (prev == level) << bit
        prev = level
    require(header & 255 == 0x80 and runs[-2][2] == 0 and runs[-1][2] == 2, "invalid SYNC or EOP")
    frame.update(pid_hex=f"{header >> 8:02x}", start=start, se0_start=runs[-2][0],
                 j_start=runs[-1][0], end_exclusive=runs[-1][1])


def run_make(cmd, env, log, xml, expected):
    start = monotonic()
    with log.open("w") as output:
        proc = subprocess.run(cmd, env=env, stdout=output, stderr=subprocess.STDOUT, timeout=5400)
    elapsed = round(monotonic() - start, 3)
    text = log.read_text()
    require(proc.returncode == 0, f"{log}\n{text[-2400:]}")
    compile_cmd, = (line for line in text.splitlines() if "/iverilog -o " in line)
    for token in ("-DGL_TEST", "-DFUNCTIONAL", "-DSIM", "/gate_level_netlist.v",
                  "sg13cmos5l_io.v", "sg13cmos5l_stdcell.v", "sg13cmos5l_udp.v"):
        require(token in compile_cmd, f"missing {token} in {log}")
    require("-DWAVES" not in compile_cmd and "/src/" not in compile_cmd
            and compile_cmd.count("/test/sram_model/") == 3, f"wrong build: {log}")
    require(text.count("/vvp -M ") == 1 and text.count("Running on Icarus Verilog version 14.0") == 1,
            f"expected one simulator: {log}")
    if expected == ALL:
        require("COCOTB_TEST_MODULES=test,test_protocols " in text, "wrong single-process modules")
    tree = ET.parse(xml)
    tests = tree.findall(".//testcase")
    require(len(tests) == len(expected) and not any(tree.findall(".//" + tag)
            for tag in ("skipped", "failure", "error")), f"bad result in {xml}")
    rows = {}
    for test in tests:
        row = test.attrib
        mod, name = row["classname"], row["name"]
        case = f"{mod}.{name}"
        require(case in expected and case not in rows, f"unexpected/duplicate {case} in {xml}")
        ns = float(row["sim_time_ns"])
        clocks = round(ns / 20.83)
        require(clocks > 0 and abs(ns - clocks * 20.83) < 0.001 and float(row["time"]) > 0,
                f"invalid duration in {xml}")
        if mod == "test":
            require(clocks == edges[name], f"bad lockstep {case}")
        rows[case] = dict(case=case, clocks=clocks, sim_time_ns=round(ns, 2),
                          cocotb_s=round(float(row["time"]), 3), status="PASS")
    matches = re.findall(r"(\d+) rising edges matched the model", text)
    require(matches == [str(edges[n]) for n in SUITE["test"] if "test." + n in expected],
            f"wrong lockstep counts in {log}")
    bursts = re.findall(r"Capture (\d+) consecutive edges \+ (RD|WR) burst passed", text)
    if "test.arbitration_and_rearm" in expected:
        require(bursts == [(str(n), op) for op, sizes in
                          (("RD", (3, 4, 16, 512)), ("WR", (191, 192, 193, 512))) for n in sizes],
                f"incomplete B-01 evidence in {log}")
    print(f"PASS {xml} {len(rows)} tests {elapsed}s", flush=True)
    return dict(wall_s=elapsed, xml_sha256=hashlib.sha256(xml.read_bytes()).hexdigest(),
                capture_bursts=bursts, cases=list(rows.values()))


def run_single():
    # One unfiltered make and one vvp. Use the original test modules and
    # default sim_build/gl and results.xml, separate from all shard outputs.
    env = dict(os.environ, GLS_JOBS="1", GATES="yes", SIM="icarus", WAVES="0")
    run = run_make(["make", "-C", "test"], env, Path("single.log"), Path("test/results.xml"), ALL)
    return dict(run, passed=len(run["cases"]), failed=0, skipped=0, jobs=int(env["GLS_JOBS"]), processes=1)


def run_case(case):
    name = case.split(".")[1]
    folder = Path("test/cases") / name if case in ALL else Path("test/replay")
    folder.mkdir(parents=True)
    trace = folder / "trace.jsonl"
    xml = folder / "result.xml"
    cmd = ["make", "-C", "test", "GATES=yes", "SIM=icarus", "WAVES=0",
           "COCOTB_TEST_MODULES=gls_case", f"SIM_BUILD={folder.relative_to('test')}/build",
           f"COCOTB_RESULTS_FILE={xml.relative_to('test')}"]
    env = dict(os.environ, GLS_JOBS=jobs, GLS_CASE=case, GLS_TRACE=str(trace.resolve()))
    run = run_make(cmd, env, folder / "make.log", xml, {case})
    row, = run.pop("cases")
    rows = [json.loads(line) for line in trace.read_text().splitlines()] if trace.exists() else []
    return dict(row, **run, firmware=[r for r in rows if "program" in r],
                usb=[r["usb"] for r in rows if "usb" in r],
                mitm=[r["mitm"] for r in rows if "mitm" in r])


sha, jobs, rev, gds, snapshot = sys.argv[1:]
require(len(ALL) == 20 and set(edges) == set(SUITE["test"]), "unexpected suite")
replay = run_case("observe_collision.observe")
require(replay["clocks"] == 2188, "incomplete collision replay")
# The two modes overlap in wall time, but never share a build, XML or simulator.
with ThreadPoolExecutor(max_workers=1) as serial:
    one = serial.submit(run_single)
    start = monotonic()
    with ThreadPoolExecutor(max_workers=int(jobs)) as pool:
        order = sorted(ALL, key=lambda case: (case == "test.arbitration_and_rearm", case), reverse=True)
        cases = list(pool.map(run_case, order))
    wall = round(monotonic() - start, 3)
    single = one.result()
require({c["case"]: c["clocks"] for c in cases} ==
        {c["case"]: c["clocks"] for c in single["cases"]}, "single-process duration mismatch")
waves = [str(p) for p in Path("test").rglob("*") if p.suffix in (".fst", ".vcd", ".lxt", ".lxt2")]
require(not waves, f"unexpected waveform files: {waves}")
lockstep = sum(c["clocks"] for c in cases if c["case"].startswith("test."))
require(sum(c["clocks"] for c in cases) == 1716985, "incomplete protocol coverage")
require(lockstep == 645628, "incomplete lockstep")
images = {r["program"] for c in cases for r in c["firmware"]}
require(len(images) == 11 and images == {p.stem for p in Path("programs").glob("*.asm")},
        "incomplete firmware set")
for c in cases:
    if "usb_ls_" in c["case"]:
        require(len(c["usb"]) == (4 if "usb_ls_tx" in c["case"] else 6)
                and all(f["runs"] for f in c["usb"]), "missing USB waveforms")
        for frame in c["usb"]:
            decode_usb(frame)
    if c["case"] == "test_protocols.inline_crc8_capture_and_glitch":
        require(len(c["mitm"]) == 14 and all(f["events"] for f in c["mitm"]), "missing capture")
        require([f["tap_cycles"] for f in c["mitm"]] == [[1444], [1445], [1446]] * 4 + [[], []],
                "unexpected tap cycles")
        for frame in c["mitm"]:
            decode_capture(frame)
        for i, frame in enumerate(c["mitm"][:12]):
            require(frame["upstream_hex"] == "d335ff50" and frame["downstream_hex"] ==
                    ("d335ef50" if i % 3 == 1 else "d335ff50"), "wrong captured MITM data")
inputs = {path: digest for digest, path in (line.split() for line in Path("inputs.sha256").read_text().splitlines())}
current = Path("test/observation.json").read_bytes()
collision = dict(
    snapshot=snapshot, gds_sha256=gds, clocks=replay["clocks"], wall_s=replay["wall_s"],
    after=dict(run=Path.cwd().name, sha256=sha, observation_sha256=hashlib.sha256(current).hexdigest(),
               xml_sha256=replay["xml_sha256"], traces=json.loads(current)),
)
report = dict(run=Path.cwd().name, sha256=sha, gds_sha256=gds, pdk=os.environ["PDK"], pdk_revision=rev,
              cocotb=subprocess.check_output(["cocotb-config", "--version"], text=True).strip(),
              iverilog=subprocess.check_output(["iverilog", "-V"], stderr=subprocess.STDOUT,
                                               text=True).splitlines()[0],
              seed=int(os.environ["COCOTB_RANDOM_SEED"]), jobs=int(jobs), wall_s=wall, passed=len(cases), failed=0, skipped=0, sdf=False,
              period_ps=20830, lockstep_clocks=lockstep, total_clocks=sum(c["clocks"] for c in cases),
              cases=cases, inputs_sha256=inputs, fault_own=collision, snapshot=snapshot,
              single_process=single, waveform_files=waves,
              timebase="Active cycle 0 follows Pins.boot. USB runs are [start, end_exclusive, D-/D+]. "
                       "TX uses the driven bus and RX uses stimulus. J=2 K=1 SE0=0. "
                       "MITM cycle = 2 + cumulative(delta + 1). Pins are packed UIO/AUX samples.")
Path("summary.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
print(f"PASS {len(cases)}/20, {len(images)} firmware, {lockstep} lockstep edges, {wall}s")
PY
python run_gls.py "$1" "$2" "$rev" "$3" "$4"
nl="$root/m2/$4/tt_submission/tt_um_xioshark_wireforge.v"
echo "$1  $nl" | sha256sum --quiet -c -
echo "$3  ${nl%.v}.gds" | sha256sum --quiet -c -
sha256sum --quiet -c inputs.sha256
sha256sum test/gls_case.py run_gls.py single.log test/results.xml test/cases/*/{result.xml,make.log} test/cases/*/trace.jsonl \
    test/observe_collision.py test/observation.json test/replay/{result.xml,make.log} summary.json > results.sha256
sha256sum --quiet -c results.sha256
REMOTE

mkdir -p artifacts/v2-p2
tmp=$(mktemp artifacts/gls_summary.XXXXXXXX)
remote 60 "cd $dest && sha256sum --quiet -c results.sha256 && cat summary.json" > "$tmp"
python3 -B - "$tmp" "$sha" "$gds" "$run" "$snapshot" <<'PY'
import hashlib
import json
from pathlib import Path
import sys

tmp = Path(sys.argv[1])
report = json.loads(tmp.read_text())
if (report["sha256"] != sys.argv[2] or report["gds_sha256"] != sys.argv[3]
        or report["run"] != Path(sys.argv[4]).name or report["snapshot"] != sys.argv[5]
        or report["passed"] != 20 or report["single_process"]["passed"] != 20):
    sys.exit("Wrong snapshot, run or test count")
for name, digest in report["inputs_sha256"].items():
    actual = sys.argv[2] if name == "test/gate_level_netlist.v" else hashlib.sha256(Path(name).read_bytes()).hexdigest()
    if digest != actual:
        sys.exit(f"Input mismatch: {name}")
fault = tmp.with_name(tmp.name + ".fault.json")
fault.write_text(json.dumps(report["fault_own"], indent=2, sort_keys=True) + "\n")
fault.replace("artifacts/gls_fault_own.json")
Path("artifacts/v2-p2/gls_summary.json").write_bytes(tmp.read_bytes())
tmp.replace("artifacts/gls_summary.json")
PY
