#!/usr/bin/env python3
"""Audit a WireForge M1 run from its snapshot directory on dev172."""

import csv
import filecmp
import json
import math
from pathlib import Path
import xml.etree.ElementTree as ET

import klayout.db as db

RUN = Path("runs/m1")
TOP = "tt_um_xioshark_wireforge"
# Placement in nm. FS mirrors local Y around the macro's nominal height.
SRAMS = {"imem0": (16, 3360), "dmem": (32, 632800), "imem1": (16, 1442080)}


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def check_gds():
    layout = db.Layout()
    layout.read(f"tt_submission/{TOP}.gds")
    top = layout.top_cell()
    die = db.Box(0, 0, 1724160, 710640)
    require(top.name == TOP and layout.dbu == 0.001 and top.bbox() == die,
            f"Unexpected top, scale or die: {top.name} {layout.dbu} {top.bbox()}")
    m4 = layout.layer(50, 0)
    labels = layout.layer(50, 25)
    nwell = layout.layer(31, 0)
    boundary = layout.layer(189, 4)
    # Inspect top-level metal separately from metal inside the SRAM masters.
    # A LEF port alone cannot satisfy this check.
    stripes = [s.bbox() for s in top.shapes(m4).each()
               if s.is_path() and s.bbox().bottom <= 3780 and s.bbox().top >= 706860]
    macros = [i for i in top.each_inst() if i.cell.name.startswith("RM_IHPSG13")]
    require(len(macros) == 3, f"Found {len(macros)} SRAM instances")
    for name, (width, x) in SRAMS.items():
        master = f"RM_IHPSG13_1P_512x{width}_c2_bm_bist"
        expected = db.Trans(db.Trans.M0, x, 3780 + 191340)
        matches = [i for i in macros if i.cell.name == master and i.trans == expected]
        require(len(matches) == 1, f"{name} missing at {expected}")
        inst = matches[0]
        nw = inst.cell.bbox_per_layer(nwell).transformed(inst.trans)
        pr = inst.cell.bbox_per_layer(boundary).transformed(inst.trans)
        require(nw.bottom == pr.bottom == 3780 and nw.top == 195345 and
                pr.top == (195345 if width == 32 else 195120) and
                (nw & die) == nw and (pr & die) == pr,
                f"{name} NWell or prBoundary mismatch: {nw} {pr}")
        hits = {"VDD!": 0, "VDDARRAY!": 0, "VSS!": 0}
        for s in inst.cell.shapes(labels).each():
            if s.is_text() and s.text.string in hits:
                offset = s.text.trans.disp
                pos = inst.trans * db.Point(offset.x, offset.y)
                if any(box.contains(pos) for box in stripes):
                    hits[s.text.string] += 1
        pairs = 19 if width == 32 else 11
        require(hits == {"VDD!": pairs, "VDDARRAY!": pairs - 2, "VSS!": pairs},
                f"{name} power stripe coverage changed: {hits}")
        print(f"{name} FS NWell={nw} prBoundary={pr} nm, Metal4 label hits={hits}")


def check_tests(path):
    suite = ET.parse(path)
    tests = suite.findall(".//testcase")
    require(tests and not any(suite.findall(f".//{tag}") for tag in ("failure", "error", "skipped")),
            f"Missing, failed or skipped tests in {path}")
    print(f"{path}: {len(tests)} passed")


def check_power():
    step, = RUN.glob("*-project-sramirdropreport")
    before, after = [json.loads((step / f"state_{side}.json").read_text()) for side in ("in", "out")]
    require(before["odb"] == after["odb"] and before["def"] == after["def"],
            "IR model leaked into stream-out")
    require(filecmp.cmp(step / "before.def", step / "after.def", shallow=False),
            "Physical design changed during IR analysis")
    report = (step / "irdrop.rpt").read_text()
    for net, pins in (("VPWR", {"VDD!", "VDDARRAY!"}), ("VGND", {"VSS!"})):
        require(f"All shapes on net {net} are connected" in report,
                f"Missing connectivity confirmation for {net}")
        with (step / f"net-{net}.csv").open() as f:
            terminals = {(row["Instance"], row["Terminal"]) for row in csv.DictReader(f)
                         if row["Instance"] in SRAMS and math.isfinite(float(row["Voltage"]))}
        require(terminals == {(name, pin) for name in SRAMS for pin in pins},
                f"Missing voltage sample for {net}: {terminals}")
        print(f"{net} connected, {len(terminals)} macro terminals")


def main():
    cfg = json.loads((RUN / "resolved.json").read_text())
    require(cfg["CLOCK_PERIOD"] == 20.83 and cfg["PDN_VPITCH"] == 44.96 and
            cfg["PDN_VERTICAL_LAYER"] == "Metal4", "Clock or grid mismatch")
    metrics = json.loads((RUN / "final/metrics.json").read_text())
    require(metrics["design__instance__count__macros"] == 3, "Expected three hard macros")
    for key in ("klayout__drc_error__count", "design__lvs_error__count", "route__drc_errors"):
        require(metrics[key] == 0, f"{key}={metrics[key]}")
        print(f"{key}=0")
    for check in ("setup", "hold"):
        slack = metrics[f"timing__{check}__ws__corner:nom_slow_1p08V_125C"]
        require(math.isfinite(slack) and slack > 0, f"Slow {check} failed: {slack}")
        print(f"Slow {check} slack {slack:.6f} ns")
    check_power()
    check_gds()
    check_tests("tt/precheck/reports/results.xml")
    check_tests("test/results.xml")
    print("M1 physical and simulation checks passed")


if __name__ == "__main__":
    main()
