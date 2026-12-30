#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Run WireForge single-fault RTL mutants against a clean cocotb control."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
HOST = "host_and_memories"
DUAL = "dual_core_and_trace"
FIFO = "step_pause_fifos_and_resume"
ARB = "arbitration_and_rearm"
ALU = "alu_pins_waits_and_faults"
CRC = "timeouts_events_and_crc"
TRAFFIC = "concurrent_traffic"
I2C = "i2c_repeated_start_and_stretch"
MITM = "inline_arbitration"
RESET = "selected_during_reset"
AGE = "unbounded_evt_csr_timeout"
SUITE = {
    "test": (RESET, HOST, DUAL, FIFO, ARB, ALU, AGE, CRC, TRAFFIC),
    "test_protocols": (
        "uart_8n1",
        "spi_master_modes",
        "spi_slave_modes",
        "spi_slave_abort",
        I2C,
        "autonomous_uart_spi_bridge",
        "bridge_idle_boundary",
        "usb_ls_tx_and_dual_core_loopback",
        "usb_ls_rx_skew_and_bad_crc",
        "inline_crc8_capture_and_glitch",
        MITM,
    ),
}
ALL = {f"{mod}.{name}" for mod, names in SUITE.items() for name in names}

# Some probe failures need a different consumer to propagate to the pins.
# H01 uses a paused live load so Icarus never fetches uninitialized code.
PIN_TARGETS = {
    "C01": MITM, "C02": MITM, "C04": "usb_ls_rx_skew_and_bad_crc",
    "C09": "uart_8n1", "H01": MITM, "R01": "usb_ls_tx_and_dual_core_loopback",
    "R02": MITM, "R03": MITM, "R04": MITM, "P03": MITM,
}


@dataclass(frozen=True)
class Mutant:
    name: str
    module: str
    target: str
    edits: tuple[tuple[str, str], ...]


def fault(name, module, target, *edits):
    return Mutant(name, module, target, edits)


# fmt: off
# A multi-edit entry changes one decision, including all its data muxes.
MUTANTS = (
    fault("C01-sub-borrow", "wf_core", ALU,
          ("{1'b1, a} - {1'b0, rhs}", "{fn != 2, a} - {1'b0, rhs}")),
    fault("C02-cmp-borrow", "wf_core", ALU,
          ("{1'b1, a} - {1'b0, rhs}", "{fn != 6, a} - {1'b0, rhs}")),
    fault("C03-deadline-late", "wf_core", DUAL,
          ("(wait_dl && early)", "(wait_dl && (early || tim == dt))")),
    fault("C04-sticky-to", "wf_core", CRC,
          ("flags[3] <= !matched;", "flags[3] <= !matched || (wait_pin && flags[3]);")),
    fault("C05-unowned-oe", "wf_core", MITM, ("wr_oe = oe_mask & own", "wr_oe = oe_mask")),
    fault("C06-call-depth", "wf_core", ALU, ("call_op && sp != 4", "call_op && sp != 3")),
    fault("C07-ret-depth", "wf_core", I2C, ("ret && sp != 0", "ret && sp > 1")),
    fault("C08-se0-drive", "wf_core", ALU,
          ("if (!rs[0])\n              out_value", "if (rs != 3)\n              out_value")),
    fault("C09-djnz", "wf_core", FIFO, ("4'ha && a != 1", "4'ha && a != 0")),
    fault("C10-no-fault-reset", "wf_core", MITM,
          ("if (!reset_n) begin\n      faults <= 0", "if (!rst_n) begin\n      faults <= 0")),
    fault("C11-fault-clear-wins", "wf_core", ALU,
          ("faults <= (faults & ~fault_clear) | raised;",
           "faults <= (faults & ~fault_clear) | (clear_all ? 4'b0 : raised);")),
    fault("C12-age-wrap", "wf_core", AGE, ("(&age ? age : age + 1'b1)", "age + 1'b1")),
    fault("H01-live-load", "wf_host_spi", HOST,
          ("im_attempt & ~run", "im_attempt & (~run | {2{im_write}})")),
    fault("H02-raw-mask-read", "wf_host_spi", DUAL,
          ("csr_out = {c1_own, c0_own}", "csr_out = {raw_c1_own, c0_own}")),
    fault("H03-irq-polarity", "wf_host_spi", HOST, ("irq_n = ~|", "irq_n = |")),
    fault("H04-cs-reset", "wf_host_spi", RESET, ("sync2_q <= 8'h04", "sync2_q <= 8'h00")),
    fault("H05-drop-burst-read", "wf_host_spi", HOST,
          ("(word_end || (cmd == RD_DM && pos == 1))",
           "((word_end && cmd == WR_DM) || (cmd == RD_DM && pos == 1))")),
    fault("H06-irq-clear-wins", "wf_host_spi", ALU,
          ("(irq_sw_sticky && !clear_faults) || |(irq & ~core_reset)",
           "(irq_sw_sticky || |(irq & ~core_reset)) && !clear_faults")),
    fault("H07-aux-bypass", "wf_host_spi", DUAL,
          ("aux_in_eff = sync2_q[7:4]", "aux_in_eff = ui_in[7:4]")),
    fault("H08-short-cs-rearm", "wf_host_spi", RESET, ("frame_ready <= idle_q", "frame_ready <= 1'b1")),
    fault("F01-full-overwrite", "wf_fifo", FIFO, ("if (put) begin", "if (push) begin")),
    fault("F02-push-count", "wf_fifo", FIFO, ("put ? count + 1'b1", "put ? count + 3'd2")),
    fault("F03-pop-head", "wf_fifo", FIFO, ("head + 1'b1", "head + 2'd2")),
    fault("F04-early-full", "wf_fifo", FIFO, ("push && count != 4", "push && count != 3")),
    fault("R01-lost-tap", "wf_crc", CRC,
          ("reversed >> ~width_m1", "(reversed >> ~width_m1) & 32'hffff_fffe")),
    fault("R02-core1-wins", "wf_crc", CRC,
          ("wr[0] ? din[0] : din[1]", "wr[1] ? din[1] : din[0]"),
          ("wr[0] ? feed[0] : feed[1]", "wr[1] ? feed[1] : feed[0]")),
    fault("R03-unmasked-seed", "wf_crc", CRC,
          ("? next_bit : seed) & mask", "? (next_bit & mask) : seed)")),
    fault("R04-wrong-feedback", "wf_crc", CRC,
          ("state[0] : state[width_m1]", "state[0] : state[31]")),
    fault("D01-core1-first", "wf_dmem_cap", TRAFFIC,
          ("{core_req[1] && !core_req[0], core_req[0]}", "{core_req[1], core_req[0] && !core_req[1]}"),
          ("core_req[0] ? addr0 : addr1", "core_req[1] ? addr1 : addr0"),
          ("core_req[0] ? data0 : data1", "core_req[1] ? data1 : data0")),
    fault("D02-wrap-delta", "wf_dmem_cap", ARB, ("else if (!(&cap_delta))", "else")),
    fault("D03-zero-trigger", "wf_dmem_cap", ARB, ("&& (|trig_mask) &&", "&&")),
    fault("D04-rearm-first", "wf_dmem_cap", MITM,
          ("else if (control[1])", "else if (control[1] && !control[0])")),
    fault("D05-reversed-halves", "wf_dmem_cap", DUAL, ("{16{high}}, {16{low}}", "{16{low}}, {16{high}}")),
    # Capture steals the port. A colliding read sees the macro's write-through
    # data, a colliding store is lost, and the winning sample is not requeued.
    fault("D06-capture-first", "wf_dmem_cap", ARB,
          ("!host_req && !rearm &&", "!rearm &&"),
          ("cap_write && (host_req || queued)", "cap_write && queued"),
          ("host_req ? host_addr : drain ? drain_addr[8:0]", "drain ? drain_addr[8:0] : host_req ? host_addr"),
          ("host_req ? host_data : drain ? (queued ? oldest : sample)",
           "drain ? (queued ? oldest : sample) : host_req ? host_data")),
    fault("D07-miss-bypass", "wf_dmem_cap", ARB,
          ("bypass_valid <= host_req && !host_wr && hit && !replaced;", "bypass_valid <= 0;")),
    fault("D08-overwrite-queued", "wf_dmem_cap", ARB,
          ("(hit || (cap_write && target == count))", "(cap_write && target == count)")),
    fault("D09-overwrite-arriving", "wf_dmem_cap", ARB,
          ("(hit || (cap_write && target == count))", "hit")),
    fault("D10-shift-head-time", "wf_dmem_cap", ARB,
          ("head_high <= cap_delta[15:2]", "head_high <= cap_delta[14:1]")),
    fault("D11-stop-loses-drain", "wf_dmem_cap", ARB,
          ("capture_store = drain &&", "capture_store = drain && !control[1] &&")),
    fault("D12-rearm-leaks-head", "wf_dmem_cap", ARB,
          ("!host_req && !rearm &&", "!host_req &&")),
    fault("D13-full-drops-push", "wf_dmem_cap", ARB,
          ("push = cap_write &&", "push = cap_write && count - drain_addr != 4 &&")),
    fault("D14-drop-gap-bit", "wf_dmem_cap", ARB,
          ("entry[13:12], 4'b0, entry[11:0]", "1'b0, entry[12], 4'b0, entry[11:0]")),
    fault("P01-reset-drive", "project", HOST, ("assign uio_oe = ", "assign uio_oe = !rst_n ? 8'h01 : ")),
    fault("P02-c1-overlap", "project", DUAL, ("raw_c1_own & ~c0_own", "raw_c1_own")),
    fault("P03-clear-wins", "project", TRAFFIC,
          ("""(events & ~(event_clear[0] | event_clear[1])) |
                event_set[0] | event_set[1] | {trigger, 3'b0}""",
           "(events | event_set[0] | event_set[1] | {trigger, 3'b0}) & ~(event_clear[0] | event_clear[1])")),
    fault("P04-stale-drive", "project", MITM, ("(enables[1] & c1_own)", "enables[1]")),
    fault("P05-uio-bypass", "project", DUAL, ("{aux_in_eff, uio_sync2_q}", "{aux_in_eff, uio_in}")),
)
# fmt: on


def source_hashes():
    return {
        str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted((ROOT / "src").rglob("*"))
        if p.is_file()
    }


def inject(source, mutant):
    for before, after in mutant.edits:
        if source.count(before) != 1 or before == after:
            raise ValueError(f"{mutant.name}: expected exactly one site for {before!r}")
        source = source.replace(before, after)
    return source


def check_xml(path, target, rc):
    cases = ET.parse(path).findall(".//testcase")
    hits = {}
    for case in cases:
        name = case.attrib["classname"] + "." + case.attrib["name"]
        if case.find("skipped") is not None and target and name != target:
            continue  # cocotb 2.0 also reports cases excluded by the filter.
        if (
            name in hits
            or case.find("skipped") is not None
            or case.find("error") is not None
            or not float(case.attrib["sim_time_ns"]) > 0
        ):
            raise RuntimeError(f"duplicate, skipped or invalid result for {name}")
        failure = case.find("failure")
        if failure is not None and failure.get("error_type") != "AssertionError":
            raise RuntimeError(f"{name}: non-assertion failure {failure.attrib}")
        hits[name] = failure
    expected = {target} if target else ALL
    if set(hits) != expected:
        raise RuntimeError(f"unexpected test set: {set(hits) ^ expected}")
    failures = {name: f.get("error_msg", "")[:300] for name, f in hits.items() if f is not None}
    if rc < 0 or bool(rc) != bool(failures):
        raise RuntimeError(f"make status {rc} disagrees with XML")
    return failures


def simulate(work, sim, pins_only, evidence, target=None):
    cmd = [
        "make",
        "-C",
        "test",
        f"SIM={sim}",
        "GATES=no",
        f"PROBES={int(not pins_only)}",
        "WAVES=0",
        "BUILD_ARGS=-j2",
        "COCOTB_RESULTS_FILE=results.xml",
        "COCOTB_RANDOM_SEED=22342",
        "results.xml",  # Direct target: recursive make inherits and duplicates COMPILE_ARGS.
    ]
    if target:
        mod, name = target.split(".")
        cmd += [f"COCOTB_TEST_MODULES={mod}", f"COCOTB_TEST_FILTER=[.]{name}$$"]
    env = dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTHONDONTWRITEBYTECODE="1")
    for key in (
        "COMPILE_ARGS",
        "COCOTB_TEST_FILTER",
        "COCOTB_TESTCASE",
        "TESTCASE",
        "MODULE",
        "MAKEFLAGS",
        "PYTHONOPTIMIZE",
        "PYTHONPATH",
        "SIM_BUILD",
        "EXTRA_ARGS",
        "COCOTB_TEST_MODULES",
    ):
        env.pop(key, None)
    xml = work / "test/results.xml"
    fresh = not (work / "test/sim_build").exists()
    xml.unlink(missing_ok=True)
    with subprocess.Popen(
        cmd,
        cwd=work,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        text=True,
    ) as proc:
        try:
            log = proc.communicate(timeout=300)[0]
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            raise
    if evidence:
        stem = evidence / ("target" if target else "suite")
        stem.with_suffix(".log").write_text(log)
        if xml.exists():
            stem.with_suffix(".xml").write_bytes(xml.read_bytes())
    try:
        if fresh:
            compile_cmd, = (line for line in log.splitlines() if "/tb.v" in line and "-DSIM" in line)
            if ("-DGL_TEST" in compile_cmd.split()) != pins_only:
                raise RuntimeError("wrong RTL probe mode")
        return check_xml(xml, target, proc.returncode)
    except Exception as exc:
        raise RuntimeError(f"{exc}\n{log[-1600:]}") from exc


def run(inputs, args, mutant=None):
    start = time.monotonic()
    name = mutant.name if mutant else "baseline"
    evidence = args.evidence / name if args.evidence else None
    if evidence:
        evidence.mkdir()
    with tempfile.TemporaryDirectory(prefix=f"wf-{name}-") as tmp:
        work = Path(tmp)
        for path, data in inputs.items():
            dest = work / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        target = None
        failures = {}
        if mutant:
            path = work / "src" / f"{mutant.module}.v"
            path.write_text(inject(path.read_text(), mutant))
            if not args.full:
                test = PIN_TARGETS.get(name.split("-")[0], mutant.target) if args.pins_only else mutant.target
                target = next(n for n in ALL if n.endswith("." + test))
                failures = simulate(work, args.sim, args.pins_only, evidence, target)
        if not failures:
            failures = simulate(work, args.sim, args.pins_only, evidence)
            target = None
        if not mutant and failures:
            raise RuntimeError(f"baseline failed: {failures}")
        return dict(
            name=name,
            module=mutant.module if mutant else None,
            result=("Killed" if failures else "Survived") if mutant else "PASS",
            tests=1 if target else len(ALL),
            assertions=failures,
            xml_sha256=hashlib.sha256((work / "test/results.xml").read_bytes()).hexdigest(),
            seconds=round(time.monotonic() - start, 3),
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-j", "--jobs", type=int, default=min(4, os.cpu_count() or 1))
    parser.add_argument("--sim", choices=("icarus", "verilator"), default="verilator")
    parser.add_argument("--pins-only", action="store_true",
                        help="compile RTL with GL_TEST to exclude all internal probes")
    parser.add_argument("--evidence", type=Path, help="new directory for per-run logs and XML")
    parser.add_argument(
        "--full", action="store_true", help="run the entire suite even on a targeted hit"
    )
    parser.add_argument("--only", nargs="+", help="restrict to IDs, e.g. D04 P03")
    args = parser.parse_args()
    ids = {m.name.split("-")[0]: m for m in MUTANTS}
    if args.jobs < 1 or len(ids) != len(MUTANTS) or set(args.only or ()) - ids.keys():
        parser.error("invalid jobs or mutant IDs")
    selected = [m for key, m in ids.items() if not args.only or key in args.only]
    before = source_hashes()
    globs = (
        "src/*.v",
        "test/Makefile",
        "test/tb.v",
        "test/test*.py",
        "test/sram_model/*.v",
        "tools/asm.py",
        "tools/golden.py",
        "programs/*.asm",
    )
    inputs = {p.relative_to(ROOT): p.read_bytes() for pattern in globs for p in ROOT.glob(pattern)}
    for m in selected:
        inject(inputs[Path(f"src/{m.module}.v")].decode(), m)
    if args.evidence:
        args.evidence.mkdir(parents=True)
    try:
        baseline = run(inputs, args)
        print(f"baseline PASS {len(ALL)}/{len(ALL)} ({baseline['seconds']} s)", flush=True)
        results = {}
        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            futures = {pool.submit(run, inputs, args, m): m for m in selected}
            for future in as_completed(futures):
                m = futures[future]
                try:
                    row = future.result()
                except Exception as exc:
                    print(f"{m.name}: {exc}", flush=True)
                    row = dict(name=m.name, module=m.module, result="Error")
                results[m.name] = row
                print(m.name, row["result"], *row.get("assertions", {}), flush=True)
    finally:
        if source_hashes() != before:
            raise RuntimeError("workspace src/ changed during mutation testing")
    counts = {
        kind: sum(r["result"] == kind for r in results.values())
        for kind in ("Killed", "Survived", "Equivalent", "Error")
    }
    # Never infer equivalence from a passing simulation. No waivers in this catalog.
    rate = None if counts["Error"] else counts["Killed"] / (len(results) - counts["Equivalent"])
    report = dict(
        sim=args.sim,
        pins_only=args.pins_only,
        full=args.full,
        baseline=baseline,
        src_sha256=before,
        input_sha256={str(p): hashlib.sha256(data).hexdigest() for p, data in inputs.items()},
        counts=counts,
        kill_rate=rate,
        mutants=[results[m.name] for m in selected],
    )
    stem = "mutation_subset" if args.only else "mutation"
    suffix = "_icarus" if args.sim == "icarus" else ""
    if args.pins_only:
        suffix += "_pins"
    out = ROOT / "artifacts" / f"{stem}{suffix}.json"
    out.parent.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=out.parent, delete=False) as temp:
        json.dump(report, temp, indent=2, sort_keys=True)
        temp.write("\n")
    Path(temp.name).replace(out)
    print(counts, "Kill Rate", "invalid" if rate is None else f"{rate:.2%}")
    return int(rate != 1.0)


if __name__ == "__main__":
    raise SystemExit(main())
