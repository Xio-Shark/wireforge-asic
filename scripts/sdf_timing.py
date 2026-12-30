"""IHP timing GLS. Prepare Icarus-compatible SRAM views and audit real SDF runs."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

TOP = "tt_um_xioshark_wireforge"
CORNERS = ("nom_slow_1p08V_125C", "nom_typ_1p20V_25C", "nom_fast_1p32V_m40C")
TRIPLE = r"\(([-.\d]+:[-.\d]+:[-.\d]+)\)"


def require(value, message):
    if not value:
        raise ValueError(message)


def digest(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def save(path, data):
    Path(path).write_text(json.dumps(data, indent=2, sort_keys=True, allow_nan=False) + "\n")


def sram_view(source, width):
    """Scalarize vector $setuphold and clock-to-output specify paths.

    The macro's external buses, notifier, delayed inputs, predicates and
    behavioral instance stay intact. Only this simulator's copies change.
    """
    text = source.read_text()
    prefix, body = text.split("`else\n")
    names = re.findall(r"wire \[\d+:0\] (A_\w+)_DELAY;", body)
    require(len(names) == 6, "unexpected SRAM bus inventory")
    aliases = []
    for name in names:
        size = 9 if name.endswith("ADDR") else width
        for i in range(size):
            aliases.append(f"    wire {name}_{i} = {name}[{i}]; wire {name}_{i}_d;"
                           f" assign {name}_DELAY[{i}] = {name}_{i}_d;")

        def expand(match):
            return "\n".join(match[0].replace(name + "_DELAY", f"{name}_{i}_d")
                             .replace(name + ",", f"{name}_{i},") for i in range(size))

        body, n = re.subn(r" +\$setuphold.*edge " + name + r",.*", expand, body)
        require(n == 2, f"missing SRAM check on {name}")
    # Each bit needs an actual scalar specify output, since Icarus cannot
    # bind IOPATH ... A_DOUT[i] to the PDK's single vector path.
    ports = ", ".join(f"A_DOUT_{i}" for i in range(width))
    prefix, count = re.subn(r"    A_BIST_BM\n\);", f"    A_BIST_BM,\n    {ports}\n);", prefix)
    require(count == 1 and body.count(".A_DOUT(A_DOUT)") == 1, "unexpected SRAM model")
    body = body.replace("    wire A_CLK_DELAY;", f"    wire [{width-1}:0] raw_out;\n    wire A_CLK_DELAY;")
    body = body.replace(".A_DOUT(A_DOUT)", ".A_DOUT(raw_out)")
    for i in range(width):
        aliases.append(f"    output A_DOUT_{i}; buf (A_DOUT_{i}, raw_out[{i}]);"
                       f" assign A_DOUT[{i}] = A_DOUT_{i};")
    body = body.replace("    specify", "\n".join(aliases) + "\n    specify")

    def outputs(match):
        return "\n".join(f"      (posedge {match[1]} => (A_DOUT_{i} : raw_out[{i}])) = (1.0, 1.0);"
                         for i in range(width))

    body, n = re.subn(r" +\(posedge (A_(?:BIST_)?CLK) \*> .*", outputs, body)
    require(n == 2 and body.count("$setuphold") == 4 * (9 + 2 * width + 3), "lost SRAM arcs")
    return prefix + "`else\n" + body


def compatible_sdf(original):
    # Icarus matches the PDK's &&& guard when matching by event names.
    # COND repeated on *both* events fails to match the reference-only
    # guard. Strip those duplicated lookup qualifiers only in SRAM checks.
    lines, predicates = [], Counter()
    for line in original.splitlines(keepends=True):
        if line.strip().startswith(("(SETUP", "(HOLD", "(IOPATH")):
            line = re.sub(r"(A_\w+)\[(\d+)\]", r"\1_\2", line)
            match = re.search(r"\(COND (A_\w+) (\([^()]+\)|A_\w+)\) \(COND \1 (\([^()]+\))\)", line)
            if match:
                predicates[match[1]] += 1
                line = line.replace(match[0], match[2] + " " + match[3])
        lines.append(line)
    text = "".join(lines)
    for key in ("INTERCONNECT", "IOPATH", "SETUP", "HOLD", "REMOVAL", "RECOVERY", "WIDTH"):
        require(original.count("(" + key + " ") == text.count("(" + key + " "), key)
    require(re.findall(TRIPLE, original) == re.findall(TRIPLE, text), "SDF numbers changed")
    return text, predicates


def ps(triple):
    return round(1000 * float(triple.split(":")[2]))


def miso_path(sdf):
    """Reconstruct the only MISO buffer chain from SDF, independent of simulation."""
    wires = {}
    for m in re.finditer(r"\(INTERCONNECT (\S+) (\S+) " + TRIPLE + " " + TRIPLE, sdf):
        require(m[2] not in wires, f"multiple drivers {m[2]}")
        wires[m[2]] = (m[1], ps(m[3]), ps(m[4]))
    cells = {}
    for block in sdf.split("\n (CELL\n")[1:]:
        name = re.search(r"\(INSTANCE (\S+)\)", block)
        if name:
            cells[name[1]] = block
    chain = []
    port = "uo_out[0]"
    launch = None
    while port != "clk":
        source, rise, fall = wires[port]
        chain.append(dict(kind="wire", src=source, dst=port, rise_ps=rise, fall_ps=rise if launch else fall))
        port = source
        if port == "clk":
            break
        name, pin = source.split(".")
        input_pin = {"Q": "CLK", "X": "A"}[pin]
        arc = re.search(r"\(IOPATH " + input_pin + " " + pin + " " + TRIPLE + " " + TRIPLE, cells[name])
        require(arc and len(chain) < 200, source)
        port = name + "." + input_pin
        chain.append(dict(kind="cell", src=port, dst=source, rise_ps=ps(arc[1]),
                          fall_ps=ps(arc[1] if launch else arc[2])))
        if pin == "Q":
            require(launch is None, "multiple DFFs")
            launch = name
    require(launch and len(chain) > 5, "no MISO launch DFF")
    return chain[::-1], cells[launch], cells[chain[-1]["dst"].split(".")[0]]


def control(original, chain, flop, buf):
    """Reuse a routed wire and real CLK/Q, A/X and D/CLK arcs in a small witness."""
    a = re.search(r"\(INSTANCE (\S+)\)", flop)[1]
    b = re.search(r"\(INSTANCE (\S+)\)", buf)[1]
    master = re.search(r'\(CELLTYPE "(\w+)"\)', buf)[1]
    wire = next(s for s in original.splitlines() if f"(INTERCONNECT clk {b}.A " in s)
    # Only the two instance labels and the source of the isolated wire change.
    Path("control.sdf").write_text(
        '(DELAYFILE (SDFVERSION "3.0") (DESIGN "ctrl") (DIVIDER .) (TIMESCALE 1ns)\n'
        '(CELL (CELLTYPE "ctrl") (INSTANCE) (DELAY (ABSOLUTE\n' +
        wire.replace(f"clk {b}.A", "ff.Q sink.A") + "\n)))\n (CELL\n" +
        flop.replace(f"(INSTANCE {a})", "(INSTANCE ff)") + "\n (CELL\n" +
        buf.replace(f"(INSTANCE {b})", "(INSTANCE sink)") + "\n)\n")
    setup, hold = [ps(re.search(r"\(" + k + r" \(negedge D\) \(posedge CLK\) " + TRIPLE, flop)[1])
                   for k in ("SETUP", "HOLD")]
    # Icarus offsets the shared delayed D using the larger negative
    # hold magnitude of the two polarities. Stay on the setup side.
    rise_hold = ps(re.search(r"\(HOLD \(posedge D\) \(posedge CLK\) " + TRIPLE, flop)[1])
    delta = round((setup - min(hold, rise_hold)) / 2)
    require(0 < delta < setup and delta > -hold, "empty negative-control aperture")
    Path("ctrl.v").write_text(f"""`timescale 1ns/1ps
module ctrl;
  reg c, d;
  wire q, x;
  sg13cmos5l_dfrbpq_1 ff(.Q(q), .CLK(c), .D(d), .RESET_B(1'b1));
  {master} sink(.A(q), .X(x));
  always @(posedge q) $display("Q_PS %0t", $realtime);
  always @(posedge sink.A) $display("A_PS %0t", $realtime);
  always @(posedge x) $display("X_PS %0t", $realtime);
  initial begin
    if (!$test$plusargs("bare")) $sdf_annotate("control.sdf",ctrl);
    #1 c=0; d=1; #9 c=1; #5 c=0; #({15000-delta}/1000.0) d=0; #({delta}/1000.0) c=1;
    #5 $display("RESULT q=%b notifier=%b", q, ff.notifier);
    $finish;
  end
endmodule
""")
    return dict(launch=a, buffer=b, setup_ps=setup, hold_ps=hold, stimulus_ps=delta,
                expected_ps=[next(i["rise_ps"] for i in chain if i["dst"] == a + ".Q"),
                             chain[0]["rise_ps"], chain[1]["rise_ps"]])


def negative():
    meta = json.loads(Path("meta.json").read_text())
    ctrl = meta["control"]
    for mode in ("bare", "annotated"):
        text = Path(mode + ".log").read_text()
        require("ERROR" not in text and "Unable to" not in text, mode)
        times = [int(re.search(k + r"_PS (\d+)", text)[1]) for k in "QAX"]
        delays = [times[0]-10000, times[1]-times[0], times[2]-times[1]]
        if mode == "bare":
            require(delays == [0, 0, 0] and "RESULT q=0" in text and "Timing violation" not in text, text)
        else:
            require(text.count("Timing violation:") == 1 and "$setuphold setup" in text
                    and "scope=ctrl.ff" in text and "RESULT q=x notifier=1" in text, text)
            require(all(abs(x-y) <= 6 and x > 0 for x, y in zip(delays, ctrl["expected_ps"])), text)
        ctrl[mode + "_ps"] = delays
        ctrl[mode + "_log_sha256"] = digest(mode + ".log")
    ctrl.update(status="PASS", violations=1, notifier=1, q_after_violation="X")
    save("negative.json", ctrl)
    print("SDF negative control PASS", ctrl)


def prepare(source):
    original = Path(source).read_text()
    text, predicates = compatible_sdf(original)
    Path("timing.sdf").write_text(text)
    chain, flop, buf = miso_path(original)
    counts = {k: original.count("(" + k + " ") for k in
              ("INTERCONNECT", "IOPATH", "SETUP", "HOLD", "REMOVAL", "RECOVERY", "WIDTH")}
    save("meta.json", dict(sdf_sha256=digest(source), adapted_sha256=digest("timing.sdf"),
                           counts=counts, sram_lookup_predicates=predicates,
                           miso_chain=chain, control=control(original, chain, flop, buf)))


def summarize(corner, sta):
    meta = json.loads(Path("meta.json").read_text())
    ctrl = json.loads(Path("negative.json").read_text())
    require(ctrl["status"] == "PASS", "missing negative control")
    workloads = json.loads(Path("workloads.json").read_text())
    expected = {"management_1", "management_4", "uart_tx", "uart_rx", "bridge", "capture",
                "slave_0", "slave_1", "slave_2", "slave_3", "inline_-1", "inline_0", "inline_1"}
    require(set(workloads) == expected and all(v["status"] == "PASS" and v["clocks"] > 0
                                              for v in workloads.values()), "incomplete workload set")
    for name in ("uart_rx", "bridge", "capture"):
        require(workloads[name]["phases_ps"] == [0, 5208, 10416, 15625] and
                workloads[name]["phased_changes"] >= 24, name)
    xml = ET.parse("results.xml")
    case, = xml.findall(".//testcase")
    clocks = sum(v["clocks"] for v in workloads.values())
    require(case.get("name") == "routed" and len(case) == 0 and
            abs(float(case.get("sim_time_ns")) - (1 + 20.833 * clocks)) < 0.01, "bad timing XML")
    log = Path("sim.log").read_text()
    errors = [s for s in log.splitlines() if re.search(
        r"(?i)(error:|unable to match|timing violation|could not find|assertionerror|not supported yet)", s)]
    require(not errors, errors[:5])
    warnings = Counter()
    for line in log.splitlines():
        if "SDF WARNING" in line:
            msg = line.split(": ", 2)[-1]
            # Fail closed on missing paths, unsupported records or new
            # warnings. Preserve counts for the known simulator limits.
            require(re.fullmatch(
                r"sorry: negative (?:SETUP limit on combined SETUPHOLD in tb\.dut\.(?:dmem|imem[01])|"
                r"REMOVAL limit on combined RECREM in tb\.dut\._\d+_) is not currently supported; using zero\."
                r"|both SETUPHOLD limits in tb\.dut\.(?:dmem|imem[01]) are zero; "
                r"these limits cannot trigger a violation\.", msg), msg)
            warnings[re.sub(r"tb\.dut\.\w+", "INSTANCE", msg)] += 1
    require(log.count("Created a vpiInterModPath") == meta["counts"]["INTERCONNECT"],
            "not all interconnects annotated")
    # An unqualified BIST event binds both edges. Compare source line sets,
    # not raw message counts, so duplicates cannot hide a missing record.
    sdf_lines = Path("timing.sdf").read_text().splitlines()
    for k in ("SETUP", "HOLD", "REMOVAL", "RECOVERY", "WIDTH"):
        expected = {i for i, s in enumerate(sdf_lines, 1) if s.strip().startswith("(" + k + " ")}
        actual = {int(i) for i in re.findall(r"SDF INFO: timing.sdf:(\d+): " + k + " ", log)}
        require(actual == expected and len(expected) == meta["counts"][k], f"wrong {k} lines")
    wire = Counter(map(int, Path("clock.tsv").read_text().split()))
    chain = meta["miso_chain"]
    require(sum(wire.values()) > 9000 and all(abs(x - chain[0]["rise_ps"]) <= 6 for x in wire),
            f"clock route did not propagate {wire}")
    s = Path("timing.sdf").read_text().split("(INSTANCE dmem)", 1)[1]
    ram = re.search(r"\(IOPATH A_CLK A_DOUT_0 " + TRIPLE + " " + TRIPLE, s)
    ram_delays = Counter(Path("ram.tsv").read_text().splitlines())
    for edge in (1, 0):
        require(any(v.startswith(f"{edge} ") and abs(int(v.split()[1]) - ps(ram[2-edge])) <= 10
                    for v in ram_delays), f"DMEM A_DOUT[0] missing SDF delay {ram_delays}")
    timings = [tuple(map(int, line.split())) for line in Path("miso.tsv").read_text().splitlines()]
    miso = {}
    for speed in (1, 4):
        miso[speed] = {}
        for level, edge in ((1, "rise"), (0, "fall")):
            times = Counter(t for mode, bit, t in timings if mode == speed and bit == level)
            values = [x[edge+"_ps"] for x in chain]
            # The PDK uses 10 ps precision, while STA writes 1 ps SDF.
            target = sum(values)
            require(sum(times.values()) >= 8 and all(abs(t-target) < 80 for t in times),
                    f"wrong {speed} MHz {edge} MISO times {times}, SDF sum {target} ps")
            miso[speed][edge] = dict(samples=sum(times.values()), histogram_ps=times,
                                     sdf_sum_ps=target, cell_only_ps=sum(values[1::2]))
    measured = max(t for mode, bit, t in timings if mode in (1, 4))
    arrival = sta["setup"]["miso_q"]["arrival"]
    # The STA replay applies 5% late derating to both cells and nets.
    # Allow one ps per exported path element for SDF rounding, plus up
    # to five ps per element when VVP quantizes to a 10 ps precision.
    summed = max(edge["sdf_sum_ps"] for edge in miso[1].values())
    require(abs(summed * 1.05 - 1000 * arrival) < len(chain) and
            abs(measured * 1.05 - 1000 * arrival) < 6 * len(chain),
            f"STA/GLS disagreement {corner}")
    files = ("results.xml", "sim.log", "ram.tsv", "clock.tsv", "miso.tsv", "workloads.json",
             "ctrl.v", "control.sdf", "negative.json", "bare.log", "annotated.log")
    return dict(meta, status="PASS", negative=ctrl, warnings=warnings, miso=miso,
                measured_max_ps=measured, sta_max_ns=arrival, sta_min_ns=sta["hold"]["miso_q"]["arrival"],
                sdf_derated_delta_ps=round(summed*1.05-1000*arrival, 3),
                measured_derated_delta_ps=round(measured*1.05-1000*arrival, 3),
                sta_delta_ps=round(measured-1000*arrival, 3), workloads=workloads, clocks=clocks,
                clock_wire_histogram_ps=wire, ram_bit0_histogram_ps=ram_delays, timing_violations=0,
                matched_interconnects=log.count("Created a vpiInterModPath"),
                results_sha256={name: digest(name) for name in files})


def collect():
    import os
    freeze = json.loads(Path("scripts/m5_v2.json").read_text())
    sta = json.loads(Path("snapshot/audit/summary.json").read_text())
    require(sta["status"] == "PASS", "missing STA")
    reports = {}
    for corner in CORNERS:
        os.chdir(corner)
        data = summarize(corner, sta["timing"][corner])
        os.chdir("..")
        require(data["sdf_sha256"] == freeze["sdf"][corner], "SDF hash mismatch")
        reports[corner] = data
    slow, typ, fast = [reports[c]["measured_max_ps"] for c in CORNERS]
    require(slow > typ > fast > 0, "non-monotonic MISO delays")
    save("summary.json", dict(
        run=Path.cwd().name, freeze=freeze, period_ps=20833, source_phases_ps=[0, 5208, 10416, 15625],
        flight_ps=2000, skew_ps=370, corners=reports, status="PASS",
        simulator=subprocess.check_output(["iverilog", "-V"], text=True, stderr=subprocess.STDOUT).splitlines()[0],
        flags="-g2012 -gspecify -ginterconnect -Tmax", inputs_sha256={
            path: h for h, path in (s.split() for s in Path("inputs.sha256").read_text().splitlines())},
        scope=[
            "Native $sdf_annotate, MAX triples at each PVT. Original routed NL, stdcells, UDP and SRAM core. "
            "No FUNCTIONAL. Simulation-only macro wrappers expand vector paths and checks per bit.",
            "The loader uses scalar names and omits duplicated SRAM COND lookup qualifiers. "
            "The PDK reference-event guards remain (BM uses W_ACCESS in Verilog vs RW_ACCESS in SDF). "
            "All triples retained. BIST disabled. Negative setup/removal may be clamped by Icarus.",
            "10 ps precision in PDK models. STA includes 5% derating. MISO is measured at digital ports, "
            "outside the board/pad ring. STA governs setup/hold. No analog metastability or MTBF claim.",
            "Phases referenced to rising clock at source. UIO0 has 2000 ps flight time, other wires +370 ps. "
            "Functional checks use pins. Clock root and SRAM bit 0 probes only validate delays.",
            "Negative test uses the routed MISO DFF and clock buffer delay records in an isolated chain, "
            "reconnecting the clock root wire from Q. Only that test should trip a notifier."
        ]))


if __name__ == "__main__":
    if sys.argv[1] == "prepare":
        prepare(sys.argv[2])
    elif sys.argv[1] == "sram":
        for width in (16, 32):
            src = Path(sys.argv[2]) / f"RM_IHPSG13_1P_512x{width}_c2_bm_bist.v"
            Path(f"mem{width}.v").write_text(sram_view(src, width))
    elif sys.argv[1] == "negative":
        negative()
    elif sys.argv[1] == "collect":
        collect()
    else:
        sys.exit("use prepare, sram, negative or collect")
