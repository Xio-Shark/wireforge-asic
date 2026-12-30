#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check the synthesized WireForge pad fanout, register chains and clocks."""

from collections import defaultdict
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

TOP = "tt_um_xioshark_wireforge"
SRC = Path(__file__).resolve().parents[1] / "src"


def check(module):
    cells, ports = module["cells"], module["ports"]
    clock, reset = ports["clk"]["bits"], ports["rst_n"]["bits"]
    loads = defaultdict(list)
    for port, info in ports.items():
        if info["direction"] != "input":
            for bit in info["bits"]:
                loads[bit].append(("top", port))
    for name, cell in cells.items():
        kind = cell["type"]
        if "LATCH" in kind.upper():
            raise ValueError(f"latch {name} {kind}")
        if "DFF" in kind.upper():
            if not re.match(r"\$_[A-Z]*DFF[A-Z]*_P", kind) or cell["connections"]["C"] != clock:
                raise ValueError(f"unexpected clock or polarity on {name} {kind}")
        for pin, bits in cell["connections"].items():
            if cell["port_directions"][pin] != "output":
                for bit in bits:
                    loads[bit].append((name, pin))

    # Check individual cell ports, including SRAM inputs and top-level aliases.
    # Every stage-one Q must also have exactly one consumer, its stage-two D.
    seen = set()
    for port, prefix in (("ui_in", "host.sync"), ("uio_in", "uio_sync")):
        if ports[port]["direction"] != "input" or len(ports[port]["bits"]) != 8:
            raise ValueError(f"expected eight inputs on {port}")
        for i, bit in enumerate(ports[port]["bits"]):
            reset_value = int(port == "ui_in" and i == 2)
            for stage in (1, 2):
                net = prefix + str(stage) + "_q"
                where = f"{port}[{i}] -> {net}[{i}]"
                if len(loads[bit]) != 1 or loads[bit][0][1] != "D":
                    raise ValueError(f"{where}: {len(loads[bit])} loads, expected one D input")
                wire = module["netnames"].get(net)
                if not wire or len(wire["bits"]) != 8:
                    raise ValueError(f"{where}: missing synchronizer bits")
                name = loads[bit][0][0]
                cell = cells[name]
                bit = wire["bits"][i]
                if (
                    name in seen
                    or wire["attributes"].get("async_reg") != "true"
                    or cell["type"] != f"$_SDFF_PN{reset_value}_"
                    or cell["connections"]["R"] != reset
                    or cell["connections"]["Q"] != [bit]
                ):
                    raise ValueError(f"{where}: wrong register, reset or attribute on {name}")
                seen.add(name)
        print(f"{port}[7:0] -> {prefix}1_q[7:0] -> {prefix}2_q[7:0]")
    if len(seen) != 32:
        raise ValueError(f"expected 32 distinct synchronizer flops, got {len(seen)}")
    print("CDC PASS: 16/16 exclusive inputs, 32/32 synchronizer flops, 0 latches, 0 negedge flops")


def main():
    yosys = os.environ.get("YOSYS") or shutil.which("yosys") or "yowasp-yosys"
    with tempfile.TemporaryDirectory(prefix="wf-cdc-") as directory:
        for source in SRC.glob("*.v"):
            shutil.copyfile(source, Path(directory) / source.name)
        script = (
            f"read_verilog project.v wf_*.v sram_bb.v; synth -top {TOP} -flatten; "
            "check -assert; write_json netlist.json"
        )
        subprocess.run([yosys, "-p", script], cwd=directory, check=True)
        check(json.loads((Path(directory) / "netlist.json").read_text())["modules"][TOP])


if __name__ == "__main__":
    main()
