#!/usr/bin/env python3
"""Audit a WireForge snapshot from its root on dev172 (TT Python environment).

Run with --tag m5_v2 --sta to generate fresh routed reports in offline Docker.
Omit --sta to recheck the reports. A failed gate returns a nonzero exit code.
"""

import argparse
import ast
import csv
import filecmp
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import xml.etree.ElementTree as ET

import klayout.db as db

import check_m1 as m1
from check_m1 import TOP, SRAMS, require

CORNERS = ("nom_slow_1p08V_125C", "nom_typ_1p20V_25C", "nom_fast_1p32V_m40C")
IMAGE = "ghcr.io/librelane/librelane:3.1.0"
NUMBER = r"[-+0-9.eE]+"
GROUPS = ("rise_rise", "imem0_dmem", "imem1_dmem", "miso_q")
PADS = {f"{bus}_in[{bit}]": (bus, bit) for bus in ("ui", "uio") for bit in range(8)}


def step(run, name):
    matches = list(run.glob("*-" + name))
    require(len(matches) == 1, f"Expected one {name} step, got {matches}")
    return matches[0]


def instances(path, powered):
    """Parse the flat OpenROAD named-port dialect. Reject unparsed statements."""
    statements = path.read_text().split(";")
    require(statements.pop().strip() == "endmodule", f"Bad end of {path}")
    require(statements[0].startswith(f"module {TOP} ("), f"Wrong top in {path}")
    cells = {}
    for stmt in statements[1:]:
        stmt = stmt.strip()
        if stmt.startswith(("input ", "output ", "inout ", "wire ")):
            continue
        match = re.fullmatch(r"(\w+)\s+(\S+)\s+\((.*)\)", stmt, re.S)
        require(match, f"Unsupported statement in {path}: {stmt[:100]}")
        master, name, body = match.groups()
        require(name not in cells, f"Duplicate instance {name}")
        ports = {}
        # Split only between named connections, never inside a bus concatenation.
        for arg in re.split(r",\s*(?=\.)", body) if body else ():
            pin = re.fullmatch(r"\.(\S+?)\s*\(([^()]*)\)", arg)
            require(pin, f"Bad connection on {name}: {arg[:100]}")
            key, net = pin.groups()
            require(key not in ports, f"Duplicate connection on {name}.{key}")
            ports[key] = " ".join(net.split())
        if powered:
            supplies = ({r"\VDD!": "VPWR", r"\VDDARRAY!": "VPWR", r"\VSS!": "VGND"}
                        if name in SRAMS else {"VDD": "VPWR", "VSS": "VGND"})
            for key, net in supplies.items():
                require(ports.pop(key, None) == net, f"Wrong supply on {name}.{key}")
        cells[name] = master, ports
    return cells


def check_netlists(run, metrics):
    nl = run / f"final/nl/{TOP}.nl.v"
    pnl = run / f"final/pnl/{TOP}.pnl.v"
    magic = step(run, "magic-spiceextraction")
    script = (step(run, "netgen-lvs") / "lvs_script.lvs").read_text()
    lvs_pnl = step(run, "openroad-fillinsertion") / f"{TOP}.pnl.v"
    extraction_def = step(run, "odb-cellfrequencytables") / f"{TOP}.def"
    spice = magic / f"{TOP}.spice"
    require(f"readnet spice {spice.resolve()}]" in script and spice.stat().st_size > 0
            and f"readnet verilog {lvs_pnl.resolve()} $circuit2" in script
            and "-blackbox" in script, "Unexpected Netgen inputs")
    require(f"def read {extraction_def.resolve()} " in (magic / "magic-spiceextraction.log").read_text()
            and filecmp.cmp(extraction_def, run / f"final/def/{TOP}.def", shallow=False)
            and filecmp.cmp(lvs_pnl, pnl, shallow=False), "LVS inputs differ from final views")
    signal = instances(nl, False)
    powered = instances(pnl, True)
    require(len(signal) == metrics["design__instance__count"] and signal.keys() == powered.keys(),
            f"NL/PNL instance coverage mismatch: {len(signal)} / {len(powered)}")
    for name, cell in signal.items():
        require(cell == powered[name], f"NL/PNL master or signal pin mismatch: {name}")
    # A single startpoint alone would still allow a logic gate on the path.
    # Trace through only the PDK's non-inverting route/hold buffers.
    buffers = {}
    for name, (master, ports) in signal.items():
        if not re.fullmatch(r"sg13cmos5l_(?:buf|dlygate4sd3)_\d+", master):
            continue
        # CTS dummy loads have only an input. They are included in the
        # full NL/PNL comparison above but cannot drive a signal net.
        if "X" not in ports:
            require(re.fullmatch(r"clkload\d+", name) and set(ports) == {"A"}
                    and ports["A"].startswith("clknet_"), f"Unexpected load-only buffer: {name}")
            continue
        require(set(ports) == {"A", "X"} and ports["X"] not in buffers,
                f"Bad buffer or duplicate output: {name}")
        buffers[ports["X"]] = ports["A"]
    net = "uo_out[0]"
    seen = set()
    while net in buffers:
        require(net not in seen, "MISO buffer loop")
        seen.add(net)
        net = buffers[net]
    require(net == r"\host.miso_q", f"Logic or wrong driver before MISO: {net}")
    count = sum(len(ports) for _, ports in signal.values())
    print(f"NL/PNL: {len(signal)} instances, {count} signal connections, 0 differences")
    return dict(instances=len(signal), connections=count, differences=0, miso_buffers=len(seen))


def replay(run, report, corner):
    root = Path.cwd()
    pdk = root.parents[1] / "pdk"
    require(pdk.is_dir(), f"Missing dev172 PDK cache {pdk}")
    report.mkdir(parents=True, exist_ok=False)
    cmd = ["docker", "run", "--rm", "--network", "none", "--pull=never",
           "--user", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp",
           "-e", f"WF_RUN={run.resolve()}", "-e", f"WF_CORNER={corner}",
           "-v", f"{root}:{root}:ro", "-v", f"{pdk}:{pdk}:ro",
           "-v", f"{report.resolve()}:/audit", "-w", "/audit",
           IMAGE, "sta", "-no_splash", "-exit", str(root / "scripts/signoff_sta.tcl")]
    with (report / "replay.log").open("w") as log:
        subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=600)


def scalar(file, corner):
    matches = re.findall(rf"^{corner}: ({NUMBER})\s*$", file.read_text(), re.M)
    require(len(matches) == 1 and math.isfinite(float(matches[0])), f"Bad value in {file}")
    return float(matches[0])


def paths(file, delay, count):
    """Extract actual launch and data pins, including SRAM bit indices."""
    records = []
    for block in re.split(r"(?m)^Startpoint: ", file.read_text())[1:]:
        head, sep, tail = block.partition("data arrival time")
        require(sep and f"Path Type: {delay}" in head, f"Bad path in {file}")
        start = head.split()[0]
        pins = re.findall(r"[\^v] (\S+) \([^)]*\)", head)
        source = next((p for p in pins if p == start or
                       (p.startswith(start + "/") and not p.endswith("/CLK"))), None)
        # A_CLK precedes the actual SRAM launch pin.
        if start in SRAMS:
            source = next((p for p in pins if p.startswith(start + "/A_DOUT[")), None)
        require(source and pins, f"Missing start pin for {start} in {file}")
        arrival = float(head.split()[-1])
        required = float(tail.partition("data required time")[0].split()[-1])
        slack = float(tail.partition("slack (")[0].split()[-1])
        edges = re.findall(rf"({NUMBER})\s+clock clk'? \((?:rise|fall) edge\)", block)
        require(len(edges) == 2, f"Unexpected clock edges in {file}: {edges}")
        signed = required - arrival if delay == "max" else arrival - required
        require(abs(signed - slack) < 1e-5, f"Arrival/required mismatch in {file}")
        records.append(dict(src=source, dst=pins[-1], launch=float(edges[0]),
                            capture=float(edges[1]), arrival=arrival, required=required,
                            slack=slack))
    require(len(records) >= count, f"Only {len(records)} of {count} paths in {file}")
    return sorted(records, key=lambda p: p["slack"])[:count]


def check_registers(report, metrics):
    pins = {}
    registers = {}
    falling = set()
    rows = (report / "registers.tsv").read_text().splitlines()
    for edge, pin, net in csv.reader(rows, delimiter="\t"):
        require(edge in ("rise", "fall") and pin not in pins, f"Bad register row {edge} {pin}")
        pins[pin] = net
        inst = pin.split("/")[0]
        if edge == "fall":
            falling.add(inst)
        if inst not in SRAMS:
            registers[inst] = net
    require(len(falling) == 0, f"Unexpected falling-edge registers: {sorted(falling)}")
    require(len(registers) == metrics["design__instance__count__class:sequential_cell"] > 0,
            "Incomplete sequential cell coverage")
    for inst, (width, _) in SRAMS.items():
        require(all(f"{inst}/A_DOUT[{i}]" in pins for i in range(width)), f"Missing {inst} Q pins")

    rows = (report / "miso.tsv").read_text().splitlines()
    sources = list(csv.reader(rows, delimiter="\t"))
    require(len(sources) == 1 and len(sources[0]) == 2, f"Expected one MISO source: {rows}")
    pin, net = sources[0]
    require(pins.get(pin) == net == "host.miso_q" and pin.split("/")[0] in registers,
            f"Unexpected MISO source: {rows}")
    print(f"{len(registers)} rising flops, 3 SRAMs, 0 falling, MISO only {net} ({pin})")
    return registers, pin


def electrical(metrics, corner):
    return {k: metrics[f"design__max_{k}_violation__count__corner:{corner}"]
            for k in ("cap", "fanout", "slew")}


def cdc(report, registers):
    """Check the full fanout inventory independently against the STA path endpoints."""
    rows = list(csv.reader((report / "cdc.tsv").read_text().splitlines(), delimiter="\t"))
    require(len(rows) == 16 and {r[0] for r in rows} == set(PADS), "Incomplete pad traversal")
    require(len({pin for r in rows for pin in (r[1], r[3])}) == 32, "Shared synchronizer")
    for suffix in ("min", "max", "zero_min"):
        require((report / f"forbidden_dmem.{suffix}.rpt").read_text().strip() == "No paths found.",
                f"Unexpected direct DMEM path ({suffix})")
    data = {}
    for pad, d1, q1, d2, q2 in rows:
        bus, bit = PADS[pad]
        prefix = "host." if bus == "ui" else "uio_"
        key = f"{bus}_{bit}"
        # The final NL chooses a single net name for RTL aliases.
        aliases = {"ui_1": "capture.host_data[0]", "ui_2": "host.deselect"}
        require(q1 == f"{prefix}sync1_q[{bit}]" and
                q2 in (f"{prefix}sync2_q[{bit}]", aliases.get(key)),
                f"Unexpected sync nets {pad}: {q1}, {q2}")
        for pin, net in ((d1, q1), (d2, q2)):
            require(pin.endswith("/D") and registers.get(pin[:-2]) == net, f"Bad DFF {pin} {net}")
        item = dict(first=q1, second=q2)
        for kind, src, dst in (("pad", pad, d1), ("settle", d1[:-1] + "Q", d2)):
            for suffix in (("max", "min", "zero_min") if kind == "pad" else ("max", "min")):
                f = report / f"{kind}_{key}.{suffix}.rpt"
                check = "max" if suffix == "max" else "min"
                path = paths(f, check, 1)[0]
                require(path["src"] == src and path["dst"] == dst and
                        abs(path["capture"] - path["launch"] - (20.83 if check == "max" else 0)) < 1e-5,
                        f"Wrong CDC path in {f}: {path}")
                if suffix != "zero_min":
                    require(path["slack"] > 0, f"CDC timing failure {path}")
                item[kind + "_" + suffix] = path
        for field in ("slack", "arrival"):
            require(abs(item["pad_min"][field] - item["pad_zero_min"][field] - 4.166) < 1e-5,
                    f"Bad zero delay sensitivity {pad}")
        data[pad] = item
    for bus in ("ui", "uio"):
        group = [v for name, v in data.items() if PADS[name][0] == bus]
        slack = min(v["settle_max"]["slack"] for v in group)
        hold = min(v["pad_zero_min"]["slack"] for v in group)
        print(f"{bus} 8/8 exclusive, settling {slack:.6f}, zero-min pad hold {hold:+.6f} ns")
    return data


def check_timing(run, report, corner, metrics):
    scene = step(run, "openroad-stapostpnr") / corner
    require(metrics[f"timing__unannotated_net_filtered__count__corner:{corner}"] == 0,
            f"Unannotated routed nets in {corner}")
    diagnostics = (scene / "checks.rpt").read_text()
    require("Found 0 partially unannotated drivers." in diagnostics and
            "check_setup -verbose" in diagnostics and "-loops" in diagnostics and
            not diagnostics.rsplit("check_setup -verbose", 1)[1].split("\n", 1)[1].strip("= \n"),
            f"Review STA coverage in {scene}/checks.rpt")
    counts = electrical(metrics, corner)
    print(f"{corner} electrical violations {counts}")
    _, marker, section = diagnostics.partition("report_check_types -max_slew -max_cap -max_fanout -violators")
    require(marker and section.partition("report_parasitic_annotation")[0].count("(VIOLATED)")
            == sum(counts.values()), f"Electrical report/metrics mismatch in {corner}")
    sdc = (scene / "resolved.sdc").read_text()
    require(not re.search(r"^\s*set_(false_path|multicycle_path|disable_timing)\b", sdc, re.M),
            "Unexpected timing exception")
    require("create_clock -name clk -period 20.8300 " in sdc and
            "set_propagated_clock [get_clocks {clk}]" in sdc, "Wrong clock or ideal CTS")
    for pad in PADS:
        lines = [s for s in sdc.splitlines() if s.startswith("set_input_delay ")
                 and pad in s]
        require(len(lines) == 1 and lines[0].startswith("set_input_delay 4.1660 -clock ")
                and "-min" not in lines[0] and "-max" not in lines[0], f"Check {pad} delay")
    registers, miso_pin = check_registers(report, metrics)
    result = {}
    for check, delay, count in (("setup", "max", 10), ("hold", "min", 5)):
        values = {k: scalar(scene / f"{k}.{delay}.rpt", corner) for k in ("ws", "wns", "tns")}
        for key in ("ws", "tns"):
            require(abs(values[key] - metrics[f"timing__{check}__{key}__corner:{corner}"]) < 1e-5,
                    f"{corner} {check} {key} disagrees with final metrics")
        require(abs(values["wns"] - min(values["ws"], 0)) < 1e-5, "WNS/WS disagreement")
        values["violations"] = metrics[f"timing__{check}_vio__count__corner:{corner}"]
        print(f"{corner} {check} {values}")
        top = paths(scene / f"{delay}.rpt", delay, count)
        repeated = paths(report / f"global.{delay}.rpt", delay, count)
        for a, b in zip(top, repeated):
            require(abs(a["slack"] - b["slack"]) < 1e-5, f"{corner} {check} STA replay mismatch")
        require(abs(top[0]["slack"] - values["ws"]) < 1e-5, f"Path/WS mismatch in {scene}")
        values["top"] = top
        for group in GROUPS:
            p = paths(report / f"{group}.{delay}.rpt", delay, 1)[0]
            require(p["slack"] >= values["ws"] - 1e-5, f"Filtered path below WS: {p}")
            expected = 20.83 if delay == "max" else 0
            require(abs(p["capture"] - p["launch"] - expected) < 1e-5, f"Wrong clock edges: {p}")
            if group.startswith("imem"):
                require(p["src"].startswith(group[:5] + "/A_DOUT[") and
                        p["dst"].startswith("dmem/A_"), f"Unexpected IMEM path {p}")
            if group == "miso_q":
                require(p["src"] == miso_pin and p["dst"] == "uo_out[0]",
                        f"Unexpected MISO path {p}")
            values[group] = p
        for p in top + [v for v in values.values() if isinstance(v, dict)]:
            for pin in ("src", "dst"):
                p[pin + "_net"] = registers.get(p[pin].split("/")[0], "")
        for name, p in [(f"#{i}", p) for i, p in enumerate(top, 1)] + [(g, values[g]) for g in GROUPS]:
            print(f"  {name} {p['src']} {p['src_net']} -> {p['dst']} {p['dst_net']} "
                  f"arrival={p['arrival']:.6f} required={p['required']:.6f} slack={p['slack']:+.6f}")
        result[check] = values
    result["cdc"] = cdc(report, registers)
    return result


def power(run):
    m1.RUN = run
    m1.check_power()
    ir = step(run, "project-sramirdropreport")
    report = (ir / "irdrop.rpt").read_text()
    rails = {}
    for net, pins in (("VPWR", ("VDD!", "VDDARRAY!")), ("VGND", ("VSS!",))):
        section = re.split(rf"Net\s*:\s*{net}\s*\n", report)[1].split("####")[0]
        fields = dict(line.split(":", 1) for line in section.splitlines() if ":" in line)
        fields = {k.strip(): v.strip() for k, v in fields.items()}
        require(fields["Corner"] == CORNERS[1], f"Unexpected IR corner {net}")
        nominal = float(fields["Supply voltage"].split()[0])
        worst = float(fields["Worstcase IR drop"].split()[0])
        require(nominal == (1.2 if net == "VPWR" else 0) and 0 <= worst < 1.2, f"Bad {net} supply")
        samples = {}
        with (ir / f"net-{net}.csv").open() as f:
            for row in csv.DictReader(f):
                if row["Instance"] not in SRAMS:
                    continue
                key = row["Instance"] + "/" + row["Terminal"]
                v = float(row["Voltage"])
                drop = abs(nominal - v)
                require(key not in samples and math.isfinite(v) and drop <= worst * 1.01 + 1e-6,
                        f"Duplicate or invalid {net} voltage for {key}")
                samples[key] = dict(voltage=v, drop_mv=round(drop * 1000, 6))
                print(f"{net} {key} {v:.6f} V, drop {drop * 1000:.3f} mV")
        require(set(samples) == {f"{m}/{p}" for m in SRAMS for p in pins}, f"Missing {net} pin")
        rails[net] = dict(summary=fields, terminals=samples)
    return rails


def check_overlaps(run, count):
    """Only accept Magic obstruction markers inside verified SRAM supply gaps."""
    if not count:
        return 0
    magic = step(run, "magic-spiceextraction")
    scale = float((magic / "cif_scale.txt").read_text()) * 1000
    lines = (magic / "feedback.txt").read_text().splitlines()
    require(scale == 5 and len(lines) == 2 * count, "Unexpected Magic feedback format")
    proof = json.loads((step(run, "project-sramirdropreport") / "sram_geometry.json").read_text())
    layout = db.Layout()
    layout.read(f"tt_submission/{TOP}.gds")
    top = layout.top_cell()
    metal = layout.layer(50, 0)
    stripes = db.Region()
    for shape in top.shapes(metal).each():
        box = shape.bbox()
        if shape.is_path() and box.bottom <= 3780 and box.top >= 706860:
            stripes.insert(box)
    gaps = db.Region()
    for inst in top.each_inst():
        if inst.cell.name not in proof["macros"]:
            continue
        local = db.Region()
        for coords in proof["macros"][inst.cell.name]["gaps"]:
            local.insert(db.Box(*coords))
        for layer in (metal, layout.layer(49, 0)):
            require((local & db.Region(inst.cell.begin_shapes_rec(layer))).is_empty(),
                    f"Metal4 or Via3 in {inst.cell.name} split supply gap")
        gaps += local.transformed(inst.trans)
    markers = db.Region()
    for box, message in zip(lines[::2], lines[1::2]):
        require(box.startswith("box ") and
                'Illegal overlap between obsm4 and metal4 (types do not connect)' in message,
                f"Unreviewed Magic marker: {message}")
        rect = db.Box(*(int(x) * int(scale) for x in box.split()[1:]))
        markers.insert(rect)
    require((markers - (gaps & stripes)).is_empty(),
            "Magic overlap outside the verified SRAM Metal4 stripe crossings")
    columns = markers.merged().count()
    print(f"Magic extraction: {count} obstruction markers in {columns} verified supply gaps")
    return columns


def physical(run, metrics):
    cfg = json.loads((run / "resolved.json").read_text())
    require(cfg["CLOCK_PERIOD"] == 20.83 and cfg["PDN_VPITCH"] == 44.96 and
            cfg["PDN_VERTICAL_LAYER"] == "Metal4" and set(cfg["STA_CORNERS"]) == set(CORNERS),
            "Clock, corners or grid mismatch")
    require(metrics["design__instance__count__macros"] == 3, "Unexpected macro count")
    for suffix, ext in (("nl", "v"), ("gds", "gds"), ("lef", "lef")):
        artifact = run / "final" / suffix / (TOP + (".nl" if suffix == "nl" else "") + "." + ext)
        require(filecmp.cmp(artifact, f"tt_submission/{TOP}.{ext}", shallow=False),
                f"Submission differs from {artifact}")
    require(filecmp.cmp("test/gate_level_netlist.v", f"tt_submission/{TOP}.v", shallow=False),
            "GLS used a different netlist")
    step(run, "project-extendpowerstripes")
    drc = step(run, "klayout-drc") / "reports"
    rules = json.loads((drc / "drc.klayout.json").read_text())
    require(len(rules) == 328 and all(n == 0 for n in rules.values()), "KLayout DRC rules failed")
    require(ET.parse(drc / "drc.klayout.lyrdb").findall(".//item") == [], "KLayout markers present")
    lvs = (step(run, "netgen-lvs") / "reports/lvs.netgen.rpt").read_text()
    require(re.search(r"^Final result:\s*Circuits match uniquely\.", lvs, re.M), "Netgen mismatch")
    for key in ("klayout__drc_error__count", "design__lvs_error__count", "route__drc_errors",
                "antenna__violating__nets", "antenna__violating__pins"):
        require(metrics[key] == 0, f"{key}={metrics[key]}")
    print(f"KLayout {len(rules)} rules, zero markers, route DRC=0, Netgen LVS MATCH")
    netlists = check_netlists(run, metrics)
    m1.check_gds()
    columns = check_overlaps(run, metrics["magic__illegal_overlap__count"])
    for key in ("design__instance__count__stdcell", "design__instance__utilization",
                "design__instance__utilization__stdcell", "route__wirelength"):
        print(f"{key}={metrics[key]}")
    for log in reversed(sorted(run.glob("*-openroad-*/*.log"))):
        if log.name != log.parent.name.split("-", 1)[-1] + ".log":
            continue
        text = log.read_text()
        if "Final congestion report:" in text:
            table = text.rsplit("Final congestion report:", 1)[1].split("\n\n")[0].strip()
            require(re.search(r"^Total\s+\d+\s+\d+\s+[\d.]+%\s+0\s*/\s*0\s*/\s*0\s*$",
                              table, re.M), f"Check global routing congestion in {log}")
            print(f"{log}\n{table}")
            return dict(log=str(log), table=table, rails=power(run), overlap_columns=columns,
                        netlists=netlists)
    raise SystemExit("No final congestion report")


def tests():
    precheck = Path("tt/precheck/reports/results.xml")
    gls = Path("test/results.xml")
    for xml in (precheck, gls):
        m1.check_tests(xml)
    names = [t.get("name") for t in ET.parse(precheck).findall(".//testcase")]
    require(len(names) == len(set(names)) == 10 and "KLayout SG13CMOS5L DRC" in names,
            f"Expected 10 TT Prechecks, got {names}")
    require(any("-DGL_TEST" in line and "gate_level_netlist.v" in line
                for line in Path("gls.log").read_text().splitlines()), "Missing gate compilation")
    expected = sorted(node.name for node in ast.parse(Path("test/test.py").read_text()).body
                      if isinstance(node, ast.AsyncFunctionDef)
                      and any(ast.unparse(d).startswith("cocotb.test(") for d in node.decorator_list))
    cases = ET.parse(gls).findall(".//testcase")
    require(len(expected) == 9 and sorted(t.get("name") for t in cases) == expected and
            all(t.get("classname") == "test" and float(t.get("sim_time_ns")) > 0 for t in cases),
            "GLS did not run all test.py cases")
    return dict(precheck=names, gls=expected)


def verdict(timing, metrics):
    require(set(timing) == set(CORNERS), "Missing or unexpected STA corner")
    for corner, t in timing.items():
        if (t["setup"]["ws"] < 0.3 or t["hold"]["ws"] <= 0 or
                any(c["tns"] != 0 or c["violations"] != 0 for c in (t["setup"], t["hold"])) or
                any(count != 0 for count in electrical(metrics, corner).values())):
            return "NEEDS_TIMING_FIX"
    if timing[CORNERS[0]]["setup"]["ws"] <= 0.5:
        return "MARGIN_REVIEW"
    return "PASS"


def evidence(run, reports, routing_log):
    manifest = reports / "measurements.sha256"
    files = [Path(p) for p in ("inputs.sha256", "outputs.sha256", "audit.sha256", "versions.txt",
                               "test/results.xml", "tt/precheck/reports/results.xml", "gls.log",
                               "precheck.log", "flow.exit", "gls.exit", "precheck.exit", routing_log)]
    files += [run / "resolved.json", run / "final/metrics.json", Path("harden.log"),
              run / f"final/def/{TOP}.def", run / f"final/odb/{TOP}.odb",
              run / f"final/sdc/{TOP}.sdc", step(run, "openroad-stapostpnr") / "summary.rpt",
              run / f"final/spef/nom/{TOP}.nom.spef",
              step(run, "netgen-lvs") / "netgen-lvs.log",
              step(run, "netgen-lvs") / "reports/lvs.netgen.rpt",
              step(run, "klayout-drc") / "reports/drc.klayout.lyrdb",
              step(run, "klayout-drc") / "reports/drc.klayout.json"]
    magic = step(run, "magic-spiceextraction")
    files += [magic / "cif_scale.txt", magic / "feedback.txt", magic / f"{TOP}.spice",
              magic / "magic-spiceextraction.log", step(run, "netgen-lvs") / "lvs_script.lvs",
              step(run, "openroad-fillinsertion") / f"{TOP}.pnl.v",
              step(run, "odb-cellfrequencytables") / f"{TOP}.def",
              run / f"final/pnl/{TOP}.pnl.v", run / f"final/nl/{TOP}.nl.v",
              step(run, "yosys-synthesis") / f"{TOP}.nl.v",
              step(run, "yosys-synthesis") / f"{TOP}.nl.v.json",
              step(run, "openroad-generatepdn") / "state_out.json",
              step(run, "project-extendpowerstripes") / "project-extendpowerstripes.log"]
    ir = step(run, "project-sramirdropreport")
    files += [ir / name for name in ("irdrop.rpt", "net-VPWR.csv", "net-VGND.csv",
                                     "before.def", "after.def", "state_in.json", "state_out.json",
                                     "sram_geometry.json")]
    for corner in CORNERS:
        scene = step(run, "openroad-stapostpnr") / corner
        files += [scene / "resolved.sdc", scene / "sta.log", scene / "filter_unannotated.log",
                  run / f"final/sdf/{corner}/{TOP}__{corner}.sdf", *scene.glob("*.rpt")]
        files += list((reports / corner).glob("*"))
    with manifest.open("x") as out:
        for path in sorted(files):
            with path.open("rb") as f:
                digest = hashlib.file_digest(f, "sha256").hexdigest()
            print(digest, path, sep="  ", file=out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", default="m5_v2")
    parser.add_argument("--sta", action="store_true", help="generate fresh OpenSTA reports")
    parser.add_argument("--reports", type=Path, default=Path("audit"))
    args = parser.parse_args()
    require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}", args.tag), "Invalid run tag")
    run = Path("runs") / args.tag
    metrics = json.loads((run / "final/metrics.json").read_text())
    subprocess.run(["sha256sum", "--quiet", "-c", "inputs.sha256", "outputs.sha256",
                    "audit.sha256"], check=True)
    if not args.sta:
        subprocess.run(["sha256sum", "--quiet", "-c", args.reports / "measurements.sha256"], check=True)
    timing = {}
    for corner in CORNERS:
        folder = args.reports / corner
        if args.sta:
            replay(run, folder, corner)
        timing[corner] = check_timing(run, folder, corner, metrics)
    status = verdict(timing, metrics)
    print("STA:", status, flush=True)
    data = dict(timing=timing, electrical={c: electrical(metrics, c) for c in CORNERS},
                physical=physical(run, metrics), tests=tests())
    if args.sta:
        evidence(run, args.reports, data["physical"]["log"])
    exits = {name: int(Path(f"{name}.exit").read_text()) for name in ("flow", "gls", "precheck")}
    if any(exits.values()) and status == "PASS":
        status = "FAILED"
    data.update(status=status, exits=exits)
    summary = args.reports / "summary.json"
    if args.sta:
        summary.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
    else:
        require(data == json.loads(summary.read_text()), "Summary differs from raw measurements")
    print(f"Exit codes {exits}, signoff {status}")
    require(status == "PASS", status)


if __name__ == "__main__":
    main()
