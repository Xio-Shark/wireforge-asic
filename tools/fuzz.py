# SPDX-License-Identifier: Apache-2.0
"""Seeded dual-core SPI and pin differential tests against Verilated WireForge."""

import argparse
from collections import Counter
import ctypes
from pathlib import Path
from random import Random
import subprocess
import sys
import tempfile
from time import perf_counter

if __package__:
    from . import asm
    from .golden import GoldenModel
else:
    import asm
    from golden import GoldenModel

ROOT = Path(__file__).resolve().parents[1]
TOP = "tt_um_xioshark_wireforge"
CASES = 100
BRANCHES = (*asm.COND.names, "DJNZ")

# Drive both phases. All state, including the input synchronizers, uses posedge clk.
DRIVER = """
#include "Vwireforge.h"

extern "C" unsigned tick(unsigned ui, unsigned uio, unsigned rst_n) {
    static Vwireforge dut;
    dut.ena = 1;
    dut.ui_in = ui;
    dut.uio_in = uio;
    dut.rst_n = rst_n;
    dut.clk = 0;
    dut.eval();
    dut.clk = 1;
    dut.eval();
    unsigned pins = (dut.uo_out << 16) | (dut.uio_out << 8) | dut.uio_oe;
    dut.clk = 0;
    dut.eval();
    return pins;
}
"""


def build(directory):
    driver = directory / "driver.cpp"
    driver.write_text(DRIVER)
    library = directory / "wireforge.so"
    sources = sorted((ROOT / "src").glob("*.v"))
    sources += sorted((ROOT / "test/sram_model").glob("*.v"))
    subprocess.run(
        [
            "verilator",
            "--cc",
            "--exe",
            "--build",
            "-j",
            "4",
            "-MAKEFLAGS",
            "-s",
            "--prefix",
            "Vwireforge",
            "--top-module",
            TOP,
            "--Mdir",
            directory,
            "--timing",
            "--timescale",
            "1ns/1ps",
            "-DSIM",
            "-DFUNCTIONAL",
            "-CFLAGS",
            "-fPIC",
            "-LDFLAGS",
            "-dynamiclib" if sys.platform == "darwin" else "-shared",
            "-o",
            library,
            *sources,
            driver,
        ],
        check=True,
    )
    tick = ctypes.CDLL(str(library)).tick
    tick.argtypes = (ctypes.c_uint,) * 3
    tick.restype = ctypes.c_uint
    return tick


def random_op(rng):
    """Constrain registers, pin indexes and immediates using the ISA assembler."""
    name = rng.choice(
        asm.ALU
        + asm.SHIFTS
        + [
            "PIN_GET",
            "PIN_WR_BUS",
            "PIN_RD_BUS",
            "AUX_SET",
            "PIN_MASK_OUT",
            "PIN_MASK_OE",
            "TIM_RD",
            "CRC_FEED_BIT",
            "CRC_RD_HI",
            "XPUT",
            "XGET",
            "SHOUT_DIFF",
            "MOVI",
        ]
    )
    args = [
        rng.choice(f.names) if f.names else str(rng.randint(0, f.limit))
        for f in asm.FORMS[name][1:]
    ]
    return name + " " + ", ".join(args)


def program(rng, core):
    """Shuffle bounded control-flow fragments around a shared-port collision."""
    pin = 4 * core + rng.randrange(4)
    addr = rng.choice((510, 511))
    cond = rng.choice(asm.COND.names[:4])
    event = rng.randrange(4)
    blocks = [
        f"""WAIT_PIN {rng.choice(asm.MODE.names)}, {rng.randrange(12)}, 1
            BR TO, sampled
            PIN_GET R0, {rng.randrange(12)}
        sampled: PIN_RD_BUS R1
            XOR R0, R1""",
        f"""TRIG {core}
            WAIT_EVT {event}, 1
            CLR_EVT {event}""",
        """BR TX_VALID, pop
            PIN_RD_BUS R2
        pop: TX_POP R2
            ADD R0, R2""",
        """XPUT R0
            BR XRX_VALID, peer
            TIM_RD R1
        peer: XGET R1
            XOR R0, R1""",
        """BR RX_NOT_FULL, push
            NOT R0
        push: RX_PUSH R0""",
        f"""MOVI R3, {rng.randint(1, 12)}
            DL_SET_P R3
            DL_SYNC
            DELAY {rng.randrange(8)}
            WAIT_DL""",
        f"""DM_LD_{rng.choice(('LO', 'HI'))} R2
            XOR R0, R2
            DM_ST_{rng.choice(('LO', 'HI'))} R0""",
        f"""MOVI R3, {rng.randint(2, 5)}
        feed: CRC_FEED_BIT R0
            SHR R0, 1
            DJNZ R3, feed
            CRC_RD_LO R2
            XOR R0, R2""",
        f"""BITT R0, {rng.randrange(16)}
            BR {cond}, skip
            {random_op(rng)}
        skip: CALL output""",
        f"""CAP_CNT R2
            AUX_WR R2
            {rng.choice(('CAP_CTL 1', 'CAP_CTL 2', 'NOP')) if core == 0 else 'NOP'}""",
    ]
    blocks.extend(random_op(rng) for _ in range(rng.randint(4, 12)))
    rng.shuffle(blocks)
    # Stack underflow, unowned drive and missed deadline are legal, non-trapping cases.
    prefix = f"""
        MOVI R3, {addr}
        DM_ADDR R3
        MOVI R0, {rng.randrange(512)}
        MOVI R0, {rng.randrange(512)}, 1
        CRC_RST
        CRC_FEED_BIT R0
        DM_ST_{'HI' if core else 'LO'} R0
        {rng.choice(('RET', 'IRQ', 'NOP'))}
        PIN_SET {rng.randrange(8)}, {rng.randrange(4)}
        WAIT_DL
    loop:
    """
    suffix = f"""
        JMP loop
    output:
        AUX_WR R0
        SHOUT_{rng.choice(('LSB', 'MSB'))} R0, {pin}, 0, {rng.randrange(2)}
        RET
    """
    return asm.assemble("\n".join([prefix, *blocks, suffix]))


class Coverage:
    def __init__(self):
        self.opcodes = [Counter(), Counter()]
        self.branches = [Counter(), Counter()]
        self.faults = [0, 0]
        self.ports = Counter()
        self.checks = Counter()
        self.contention = self.triggers = self.streams = 0
        self.active = self.random_clocks = self.total = 0

    @staticmethod
    def requesting(core):
        word = core.ex
        return (
            word is not None
            and word >> 12 == 13
            and 1 <= (word >> 4 & 15) <= 4
            and core.memory_result is None
        )

    def observe(self, chip, words):
        # A completed instruction clears age. A taken branch invalidates EX for refill.
        self.active += 1
        self.ports[chip.port] += 1
        self.triggers += bool(chip.event_pulse & 8)
        self.streams += len(chip.xputs)
        for i, core in enumerate(chip.cores):
            word = words[i]
            if word is None or core.age:
                continue
            op = word >> 12
            self.opcodes[i][op] += 1
            if op in (8, 10):
                name = BRANCHES[(word >> 9) & 7] if op == 8 else "DJNZ"
                self.branches[i][name, core.ex is None] += 1

    def report(self, full):
        for i, (ops, branches) in enumerate(zip(self.opcodes, self.branches)):
            hits = " ".join(f"{op:X}={ops[op]}" for op in range(16))
            print(f"core{i} retired opcodes {len(ops)}/16: {hits}")
            outcomes = " ".join(f"{n}={branches[n, True]}/{branches[n, False]}" for n in BRANCHES)
            print(f"core{i} branch outcomes {len(branches)}/18 (taken/fallthrough): {outcomes}")
            print(f"core{i} RD_STATUS fault union=0x{self.faults[i]:x}")
        print(
            f"DMEM grants capture={self.ports['capture']} host={self.ports['host']} "
            f"c0={self.ports[0]} c1={self.ports[1]} dual_requests={self.contention} "
            f"EVT3={self.triggers} XPUT={self.streams}"
        )
        print(f"SPI snapshots RD_STATUS={self.checks['status']} RD_CSR={self.checks['csr']}")
        if full:
            if any(len(ops) != 16 for ops in self.opcodes) or any(
                len(b) != 18 for b in self.branches
            ):
                raise AssertionError("incomplete opcode or conditional branch coverage")
            if self.faults != [15, 15] or not all(
                (
                    self.contention,
                    self.triggers,
                    self.streams,
                    *(self.ports[k] for k in (0, 1, "capture", "host")),
                )
            ):
                raise AssertionError("missing fault or shared-resource coverage")


class Lockstep:
    def __init__(self, rtl, coverage, seed, case):
        self.rtl, self.coverage = rtl, coverage
        self.rng = Random((seed << 32) | case)
        self.chip = GoldenModel()
        self.frame = b""
        self.edge = 0
        self.hold = 0

    def tick(self, host=12, rst_n=True):
        chip, cov = self.chip, self.coverage
        self.edge += 1
        cov.total += 1
        ui, uio = host, 0
        a, b = chip.cores
        active = a.run and b.run
        if active:
            cov.random_clocks += not self.frame
            # Mix bursts of switching with quiet windows longer than WAIT_PIN's 16 clocks.
            if not self.hold:
                self.levels = self.rng.getrandbits(12)
                self.hold = 24 if self.rng.randrange(8) == 7 else 1
            self.hold -= 1
            ui |= (self.levels >> 8) << 4
            uio = self.levels & 255
            words = a.ex, b.ex
            if cov.requesting(a) and cov.requesting(b):
                cov.contention += 1
        pins = self.rtl(ui, uio, rst_n)
        actual = pins >> 16, pins >> 8 & 255, pins & 255
        expected = chip.step(ui, uio, rst_n)
        if actual != expected:
            state = [(c.ex_pc, c.ex, c.pc, c.fault_pc, sorted(c.faults)) for c in chip.cores]
            raise AssertionError(
                f"edge={self.edge} ui={ui:#04x} uio={uio:#04x} "
                f"SPI={self.frame.hex()} RTL={actual} Golden={expected} "
                f"post-edge Golden (ex_pc, ir, pc, fault_pc, faults)={state}"
            )
        if active:
            cov.observe(chip, words)
        return actual[0] & 1

    def spi(self, frame):
        """Sample actual MISO, and independently check the pre-edge read snapshot."""
        self.frame = bytes(frame)
        cmd = frame[0]
        reply = bytearray()
        snapshot = None
        for pos, byte in enumerate(frame):
            received = 0
            for bit in range(7, -1, -1):
                low = 8 | (byte >> bit & 1) << 1
                self.tick(low)
                self.tick(low)
                received = received << 1 | self.tick(low)
                self.tick(low | 1)
                self.tick(low | 1)
                # Two synchronizer stages. This rising SCLK reaches the host on tick 6.
                if bit == 0:
                    if cmd == 2 and pos == 0:
                        snapshot = self.chip.status_bytes()
                    elif cmd == 5 and pos == 1:
                        snapshot = self.chip.read_csr(byte).to_bytes(2, "big")
                        if byte == 2 and snapshot != b"\x1c\x00":
                            raise AssertionError("reserved SYS_CFG bits survived write")
                self.tick(low | 1)
            reply.append(received)
        for _ in range(6):
            self.tick()
        if snapshot is not None:
            if reply[-len(snapshot) :] != snapshot:
                raise AssertionError(
                    f"edge={self.edge} SPI={self.frame.hex()} "
                    f"MISO={reply.hex()} expected suffix={snapshot.hex()}"
                )
            if cmd == 2:
                self.coverage.checks["status"] += 1
                for i in (0, 1):
                    self.coverage.faults[i] |= (reply[3] >> (4 * i)) & 15
            else:
                self.coverage.checks["csr"] += 1
        self.frame = b""

    def checkpoint(self):
        self.spi([2, 0, 0, 0, 0])
        for addr in range(0x10, 0x15):
            self.spi([5, addr, 0, 0])

    def run(self, cycles):
        rng = self.rng
        for _ in range(4):
            self.tick(host=self.edge & 3, rst_n=False)
        mask = 1 << rng.randrange(12)
        config = [
            0xF00F,
            0x3807,
            0x1C00 | rng.getrandbits(4),  # Reserved bits must read back as zero.
            *[rng.getrandbits(16) for _ in range(4)],
            rng.randrange(32) | rng.randrange(2) << 8,
            mask,
            mask,
            rng.choice((0, mask)),
        ]
        for addr, value in enumerate(config):
            self.spi([4, addr, value >> 8, value & 255])
        self.spi([5, 2, 0, 0])
        self.spi([0x20, 1, 254, *rng.randbytes(8)])
        for i in (0, 1):
            words = program(rng, i)
            self.spi(bytes([0x10 + i, 0, 0]) + b"".join(w.to_bytes(2, "big") for w in words))
            self.spi([0x30 + i, 4, *rng.randbytes(4)])
        self.spi([3, 0x23])
        traffic = [
            [0x30 + rng.randrange(2), 3, *rng.randbytes(3)],
            [0x32 + rng.randrange(2), 0, 0, 0, 0, 0],
            [0x20, 1, 254, *rng.randbytes(4)],
            [0x21, 1, 254, *bytes(8)],
            [4, rng.randrange(2), *rng.randbytes(2)],  # Running ownership interlock.
        ]
        rng.shuffle(traffic)
        for k, frame in enumerate(traffic):
            for _ in range((cycles + k) // len(traffic)):
                self.tick()
            self.spi(frame)
            if k in (1, 4):
                self.checkpoint()
        if not all(c.run for c in self.chip.cores):
            raise AssertionError("generated program stopped unexpectedly")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=lambda s: int(s, 0), default=0x5746)
    parser.add_argument(
        "--cycles",
        type=int,
        default=100_000,
        help="random clocks across 100 pairs, excluding all SPI frames",
    )
    parser.add_argument(
        "--case",
        type=int,
        choices=range(CASES),
        metavar="0..99",
        help="replay just one pair with its original share of --cycles",
    )
    args = parser.parse_args()
    if args.cycles < CASES or args.seed < 0:
        parser.error("--cycles must be >= 100 and --seed must be nonnegative")
    cases = range(CASES) if args.case is None else [args.case]
    cov = Coverage()
    with tempfile.TemporaryDirectory(prefix="wireforge-") as directory:
        rtl = build(Path(directory))
        start = perf_counter()
        for case in cases:
            count = (args.cycles + case) // CASES
            try:
                Lockstep(rtl, cov, args.seed, case).run(count)
            except Exception:
                print(
                    f"Replay: python3 tools/fuzz.py --cycles {args.cycles} "
                    f"--seed {args.seed:#x} --case {case}",
                    file=sys.stderr,
                )
                raise
        elapsed = perf_counter() - start
    if cov.random_clocks != sum((args.cycles + case) // CASES for case in cases):
        raise AssertionError("incomplete random clock budget")
    if cov.checks != {"status": 2 * len(cases), "csr": 11 * len(cases)}:
        raise AssertionError("incomplete SPI snapshots")
    cov.report(args.case is None)
    print(
        f"seed={args.seed:#x} pairs={len(cases)} random_clocks={cov.random_clocks} "
        f"active_clocks={cov.active} compared={cov.total} mismatches=0 "
        f"({cov.total / elapsed:,.0f} clocks/s excluding build)"
    )


if __name__ == "__main__":
    main()
