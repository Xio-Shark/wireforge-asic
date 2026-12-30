#!/usr/bin/env python3
"""Prove reset and transition correspondence at every flop and SRAM boundary."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from time import monotonic

TOP = "tt_um_xioshark_wireforge"
FREEZE = json.loads((Path(__file__).resolve().parents[1] / "scripts/m5_v2.json").read_text())
SNAPSHOT = FREEZE["snapshot"]
NET, GDS = FREEZE["netlist"], FREEZE["gds"]
LIB = "34163f3e7de9f854afac57332ba06f1739b78e7ac35660a8a5ddd39c570124ad"
GATE = Path("../../../m2") / SNAPSHOT / "tt_submission" / (TOP + ".v")
LIBERTY = Path("../typ.lib")
MACROS = {"imem0": 16, "imem1": 16, "dmem": 32}
PRIMITIVES = {"$_AND_", "$_OR_", "$_NOT_", "$_MUX_", "$_XOR_"}
INPUTS = {"clk": 1, "ena": 1, "rst_n": 1, "ui_in": 8, "uio_in": 8}
OUTPUTS = {"uo_out": 8, "uio_out": 8, "uio_oe": 8}


def require(test, detail):
    if not test:
        raise ValueError(detail)


def yosys(name, script):
    Path(name + ".ys").write_text(script)
    with open(name + ".log", "w") as log:
        result = subprocess.run(["yosys", "-Q", "-s", name + ".ys"],
                                stdout=log, stderr=subprocess.STDOUT)
    Path(name + ".rc").write_text(str(result.returncode) + "\n")
    return result.returncode, Path(name + ".log").read_text()


def extract(net, prefix):
    # hierarchy -check rejects any instance omitted by the Liberty reader.
    # Keep unused N flags on both sides. Optimize a second gate copy just
    # for alias discovery. The miter uses the unmerged 1432-flop design.
    rc, log = yosys(prefix + "_extract", f"""
read_liberty -ignore_miss_func {LIBERTY}
read_verilog ../src/sram_bb.v {net}
hierarchy -check -top {TOP}
select -assert-count 1432 t:sg13cmos5l_dfrbpq_1
proc
flatten -noscopeinfo
setattr -set keep 1 w:*flags*
opt_expr
opt_dff
opt_clean
check -assert
stat
write_json {prefix}.json
opt
write_json {prefix}_aliases.json
""")
    require(rc == 0, log[-1000:])
    require("Imported 82 cell types from liberty file." in log, "wrong cell library")


def module(name):
    return json.loads(Path(name + ".json").read_text())["modules"][TOP]


def bit_names(mod):
    names = defaultdict(set)
    for name, wire in mod["netnames"].items():
        if wire["hide_name"]:
            continue
        for i, bit in enumerate(wire["bits"], wire.get("offset", 0)):
            suffix = f"[{i}]" if len(wire["bits"]) > 1 or i else ""
            names[bit].add(name + suffix)
    return names


def split(mod, count):
    ports = mod["ports"]
    for direction, expected in [("input", INPUTS), ("output", OUTPUTS)]:
        actual = {k: len(v["bits"]) for k, v in ports.items() if v["direction"] == direction}
        require(actual == expected, actual)
    cells = mod["cells"]
    responses, pins = [], {}
    for instance, width in MACROS.items():
        cell = cells.pop(instance)
        require(cell["type"] == f"RM_IHPSG13_1P_512x{width}_c2_bm_bist", instance)
        widths = dict(CLK=1, MEN=1, WEN=1, REN=1, ADDR=9, DIN=width, BM=width)
        spec = {"A_" + k: v for k, v in widths.items()}
        spec.update({"A_BIST_" + k: v for k, v in widths.items()})
        spec.update(A_BIST_EN=1, A_DLY=1, A_DOUT=width)
        require(set(cell["connections"]) == set(spec), instance)
        for name, size in spec.items():
            bits = cell["connections"][name]
            output = name == "A_DOUT"
            require(len(bits) == size and cell["port_directions"][name] ==
                    ("output" if output else "input"), (instance, name))
            if output:
                responses.extend(bits)
            else:
                pins[instance + "." + name] = bits
    dffs = {}
    for name, cell in list(cells.items()):
        if cell["type"] in PRIMITIVES:
            continue
        c = cell["connections"]
        require(cell["type"] == "$_DFF_P_" and c["C"] == ports["clk"]["bits"]
                and len(c["Q"]) == len(c["D"]) == 1 and c["Q"][0] not in dffs,
                (name, cell["type"]))
        dffs[c["Q"][0]] = c["D"][0]
        del cells[name]
    require(len(dffs) == count, len(dffs))
    require(len(set(responses)) == 64 and all(isinstance(b, int) for b in responses),
            "SRAM responses")
    outputs = {k: ports.pop(k)["bits"] for k in OUTPUTS}
    outputs.update(pins)
    labels = [f"{key}[{i}]" for key, bits in outputs.items() for i in range(len(bits))]
    require(len(labels) == 364, len(labels))
    ports["dout"] = dict(direction="input", bits=responses)
    ports["obs"] = dict(direction="output", bits=sum(outputs.values(), []))
    return dffs, labels


def pair(gold, gate, aliases, rtl_q, gate_q, prefix):
    names = bit_names(gold)
    rtl = {n: bit for bit in rtl_q for n in names[bit]}
    merged = bit_names(aliases)
    hints = {n: merged[b] for b in merged for n in merged[b] if n.endswith(".Q")}
    raw = bit_names(gate)
    mapping = {}
    with open(prefix + "_state.tsv", "w") as f:
        for q in sorted(gate_q):
            flops = [n for n in raw[q] if n.endswith(".Q")]
            require(len(flops) == 1, flops)
            matches = sorted(hints[flops[0]].intersection(rtl))
            require(len({rtl[n] for n in matches}) == 1, (flops, matches))
            mapping[q] = rtl[matches[0]]
            print(len(mapping)-1, flops[0], matches[0], sep="\t", file=f)
    require(set(mapping.values()) == set(rtl_q), "incomplete Q mapping")
    return mapping


def cut(mod, q, d):
    ports = mod["ports"]
    ports["q"] = dict(direction="input", bits=q)
    ports["d"] = dict(direction="output", bits=d)
    # Every surviving don't-care gets its own free input. A difference
    # for even one assignment is a proof failure.
    free = []
    highest = max(b for w in mod["netnames"].values() for b in w["bits"] if isinstance(b, int))
    for cell in mod["cells"].values():
        for bits in cell["connections"].values():
            for i, bit in enumerate(bits):
                if bit == "x":
                    free.append(highest + 1 + len(free))
                    bits[i] = free[-1]
                require(bit != "z", cell)
    if free:
        ports["free"] = dict(direction="input", bits=free)
    for port in ports.values():
        require(all(isinstance(b, int) or b in ("0", "1") for b in port["bits"]), "X/Z port")
    return dict(ports=ports, cells=mod["cells"]), len(free)


def prove(prefix):
    gold, gate = module("rtl"), module(prefix)
    rtl, labels = split(gold, 1420)
    impl, labels2 = split(gate, 1432)
    require(labels == labels2, "different port sets")
    Path(prefix + "_ports.txt").write_text("\n".join(labels) + "\n")
    mapping = pair(gold, gate, module(prefix + "_aliases"), rtl, impl, prefix)
    q = sorted(rtl)
    idx = {b: i for i, b in enumerate(q)}
    red, nx = cut(gold, q, [rtl[b] for b in mapping.values()])
    blue, ny = cut(gate, list(mapping), [impl[b] for b in mapping])
    require(nx == 2105 and ny == 0, (nx, ny))
    Path(prefix + "_cut.json").write_text(json.dumps({"modules": {"rtl": red, "impl": blue}}))
    shared = ", ".join(f".{p}({p})" for p in [*INPUTS, "dout"])
    aligned = ", ".join(f"q[{idx[b]}]" for b in reversed(mapping.values()))
    Path(prefix + "_miter.v").write_text(f"""
module miter(input clk, ena, rst_n, base, input [7:0] ui_in, uio_in,
  input [63:0] dout, input [1419:0] q, input [1431:0] powerup,
  input [{nx-1}:0] free, output [363:0] reference, implementation,
  output bad_state, bad);
  wire [1431:0] aligned = {{{aligned}}};
  wire [1431:0] next_r, next_g;
  rtl r({shared}, .free(free), .q(q), .d(next_r), .obs(reference));
  impl g({shared}, .q(base ? powerup : aligned), .d(next_g), .obs(implementation));
  assign bad_state = next_r != next_g;
  assign bad = bad_state || (reference != implementation);
endmodule
""")
    rc, log = yosys(prefix + "_proof", f"""
read_json {prefix}_cut.json
read_verilog {prefix}_miter.v
prep -top miter -flatten
check -assert
scc -expect 0
sat -verify -set base 1 -set rst_n 0 -prove bad_state 0 -dump_vcd {prefix}_reset.vcd
delete -input miter/base
connect -set base 0
techmap
opt
abc -g simple
opt_clean
check -assert
sat -verify -prove bad 0 -show-inputs -show-outputs -dump_vcd {prefix}_step.vcd
""")
    print(f"{prefix}: 1420 RTL Q, 1432 gate D, {nx} free X, 24 pad + 340 SRAM bits")
    success = log.count("SAT proof finished - no model found: SUCCESS!")
    if prefix == "gate":
        require(rc == 0 and success == 2, log[-1600:])
        direct = Path("gate_proof.ys").read_text().replace("abc -g simple\n", "")
        require("abc " not in direct, "unexpected ABC in direct SAT")
        rc, log = yosys("direct", direct.replace("gate_reset.vcd", "direct_reset.vcd")
                        .replace("gate_step.vcd", "direct_step.vcd"))
        require(rc == 0 and log.count("SAT proof finished - no model found: SUCCESS!") == 2,
                log[-1600:])
        print("PASS reset + step: 364/364 observations, 1432/1432 next states, 0 unresolved")
    else:
        require(rc == 1 and success == 1 and "model found: FAIL!" in log
                and Path(prefix + "_step.vcd").stat().st_size > 0, log[-1600:])
        values = {}
        for key in ("reference", "implementation"):
            match = re.search(r"^\s*\\" + key + r"\s+.*?([01]{364})\s*$", log, re.M)
            require(match, log[-1500:])
            values[key] = int(match[1], 2)
        require(values["reference"] ^ values["implementation"] == 2, values)
        print(f"EXPECTED SAT rc={rc}: uo_out[1] RTL={(values['reference'] >> 1) & 1} "
              f"gate={(values['implementation'] >> 1) & 1}, {prefix}_step.vcd")


def main():
    start = monotonic()
    original = GATE.read_bytes()
    require(sha256(original).hexdigest() == NET, "wrong netlist")
    require(sha256(GATE.with_suffix(".gds").read_bytes()).hexdigest() == GDS, "wrong GDS")
    require(sha256(LIBERTY.read_bytes()).hexdigest() == LIB, "wrong Liberty")
    instances = re.findall(rb"^ +(sg13cmos5l_\w+) (\S+) \(", original, re.M)
    cells = Counter(k.decode() for k, _ in instances)
    require(len(instances) == FREEZE["stdcells"] and len(cells) == FREEZE["masters"], "standard cell inventory")
    physical = {n.decode() + ".Q" for k, n in instances if k == b"sg13cmos5l_dfrbpq_1"}
    require(len(physical) == 1432, "physical DFFs")
    Path("cells.tsv").write_text("".join(f"{k}\t{v}\n" for k, v in sorted(cells.items())))
    rc, log = yosys("rtl", f"""
read_verilog ../src/*.v
hierarchy -check -top {TOP}
proc
flatten -noscopeinfo
opt
memory -nordff
opt
techmap
opt
dffunmap
opt_clean
check -assert
stat
write_json rtl.json
""")
    require(rc == 0, log[-1000:])
    extract(GATE, "gate")
    prove("gate")
    rows = Path("gate_state.tsv").read_text().splitlines()
    require({row.split("\t")[1] for row in rows} == physical, "missing physical flop")
    positive = monotonic()
    print(f"Gate proof including extraction: {positive-start:.2f}s")
    # A single IRQ output driver, identical pin load, no mutation to state.
    buf, = re.findall(rb"sg13cmos5l_buf_1 \S+ \(\.A\(\S+\),\s+\.X\(uo_out\[1\]\)\)", original)
    inv = buf.replace(b"_buf_1 ", b"_inv_1 ").replace(b".X(", b".Y(")
    require(original.count(buf) == 1, "IRQ_N driver changed")
    mutant = Path("flipped.v")
    mutant.write_bytes(original.replace(buf, inv))
    Path("mutation.sha256").write_text(sha256(mutant.read_bytes()).hexdigest() + "  flipped.v\n")
    extract(mutant, "flipped")
    prove("flipped")
    for suffix in ("_ports.txt", "_state.tsv", "_miter.v"):
        require(Path("gate" + suffix).read_bytes() == Path("flipped" + suffix).read_bytes(), suffix)
    print(f"Mutation including extraction: {monotonic()-positive:.2f}s")


if __name__ == "__main__":
    main()
