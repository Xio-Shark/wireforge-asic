"""WireForge v0.3 tests. Protocol peers only see pins and transferred bytes."""

from pathlib import Path
import random
import subprocess
import sys

import pytest

import asm
from golden import (
    C,
    N,
    TO,
    Z,
    CRC,
    Capture,
    FAULT_DL,
    FAULT_LOAD,
    FAULT_OWN,
    FAULT_STK,
    GoldenModel,
)
from host_rp2350 import WireForge

ROOT = Path(__file__).resolve().parents[1]
IDLE = 0b1100


def firmware(name):
    return (ROOT / "programs" / (name + ".asm")).read_text()


def machine(*sources, **defines):
    chip = GoldenModel()
    for index, source in enumerate(sources):
        words = asm.assemble(source, defines)
        chip.imem[index][: len(words)] = words
        chip.cores[index].run = True
    return chip


def run(chip, steps, pins=0):
    for _ in range(steps):
        chip.step(IDLE, pins)


def test_encodings():
    # Fixed vectors independent of disassembler tables.
    cases = {
        "WAIT_EVT 3,63": 0x05FF,
        "TRIG 2": 0x0402,
        "DELAY #4095": 0x1FFF,
        "MOVI R3,511,1": 0x2FFF,
        "CMP R1,R2": 0x3660,
        "SHR R3,15": 0x3C8F,
        "SHOUT_LSB R1,7,1,1": 0x4770,
        "SHIN_MSB R3,0,0,0": 0x4C03,
        "PIN_SET 7,3": 0x5073,
        "PIN_RD_BUS R2": 0x5B00,
        "WAIT_PIN FALLING,11,63": 0x6EFF,
        "JMP 511": 0x71FF,
        "BR RX_NOT_FULL,511": 0x8FFF,
        "CALL 511": 0x91FF,
        "DJNZ R3,511": 0xADFF,
        "XPUT R3": 0xBF00,
        "CRC_FEED_BIT #1": 0xC181,
        "CRC_FEED_BIT R2": 0xC900,
        "DM_ST_HI R3,1": 0xD341,
        "DM_LD_LO R2,1": 0xD811,
        "TIM_RD R3,1": 0xEF01,
        "WAIT_DL": 0xE200,
        "AUX_SET 63,1": 0xF0FD,
        "PIN_MASK_OE R3,63": 0xFFFC,
    }
    assert asm.assemble("\n".join(cases)) == list(cases.values())
    assert {x >> 12 for x in cases.values()} == set(range(16))


def test_every_word_round_trips():
    mnemonics = set()
    for offset in range(0, 65536, 512):
        words = list(range(offset, offset + 512))
        listing = asm.disassemble(words)
        assert asm.assemble(listing) == words
        mnemonics.update(row.split()[0] for row in listing.splitlines())
    assert mnemonics == set(asm.FORMS) | {".word"}


def test_symbols():
    src = """.equ first, tail
        JMP FIRST ; forward reference
        .equ RATE 48
        delay #rate // override with -D
        Tail: call tail
    """
    assert asm.assemble(src, {"RATE": 417}) == [0x7002, 0x11A1, 0x9002]
    with pytest.raises(asm.AssemblyError, match="line 513"):
        asm.assemble("nop\n" * 513)
    with pytest.raises(asm.AssemblyError, match="cyclic"):
        asm.assemble(".equ A, B\n.equ B, A")


@pytest.mark.parametrize(
    "bad",
    [
        "TRIG 4",
        "WAIT_EVT 0,64",
        "DELAY 4096",
        "MOVI R2,512",
        "MOVI R4,0",
        "ADDI R0,-1",
        "SUBI R0,16",
        "SHOUT_LSB R3,8,0,0",
        "SHIN_DIFF R0,7,0,0",
        "PIN_SET 8,0",
        "WAIT_PIN 0,12,0",
        "JMP 512",
        "BR 8,0",
        "CALL nope",
        "DJNZ R1,512",
        "RX_PUSH",
        "CRC_FEED_BIT 2",
        "CAP_CTL 16",
        "TIM_RD R0,2",
        "AUX_SET 64,0",
        "start: NOP",
        ".word 65536",
        ".equ ZED, f()",
        "bogus",
    ],
)
def test_errors_have_source_lines(bad):
    with pytest.raises(asm.AssemblyError, match="line 2:"):
        asm.assemble("start: nop\n" + bad)


def test_cli(tmp_path):
    cli = [sys.executable, str(ROOT / "tools" / "asm.py")]
    prefix = tmp_path / "pair"
    subprocess.run(
        [
            *cli,
            "programs/uart_tx.asm",
            "--core1",
            "programs/uart_rx.asm",
            "-f",
            "all",
            "-o",
            prefix,
            "-D",
            "PERIOD=417",
        ],
        check=True,
        cwd=ROOT,
    )
    for i, name in enumerate(("uart_tx", "uart_rx")):
        words = asm.assemble(firmware(name), {"PERIOD": 417})
        for ext in ("bin", "hex", "py"):
            image = tmp_path / f"pair.imem{i}.{ext}"
            assert asm.read_image(image) == words
            listing = subprocess.check_output([*cli, "-d", image], text=True)
            assert asm.assemble(listing) == words
        assert (tmp_path / f"pair.imem{i}.bin").read_bytes()[:2] == b"\x29\xa1"


def test_pipeline():
    chip = machine(
        """MOVI R0,2
        DELAY 2
        DJNZ R0,1
        CALL sub
        BR Z,fail
        BR NZ,end
    fail: IRQ
    end: HALT
    sub: RET"""
    )
    core = chip.cores[0]
    trace = []
    for _ in range(18):
        trace.append(core.ex_pc if core.ex is not None else None)
        assert chip.step(IDLE, 0)[0] == 2
    assert trace == [None, 0, 1, 1, 1, 2, None, 1, 1, 1, 2, 3, None, 8, None, 4, 5, None]
    run(chip, 5)
    assert core.done and not core.run and not core.stack and core.tim == 19
    assert core.regs[0] == 0


def test_delay_limits_and_pc_wrap():
    chip = machine("DELAY 0\nDELAY 4095\nIRQ\nHALT")
    core = chip.cores[0]
    run(chip, 4097)
    assert (core.ex_pc, core.pc) == (1, 2)
    assert chip.step(IDLE, 0)[0] == 2
    assert chip.step(IDLE, 0)[0] == 0
    assert chip.step(IDLE, 0)[0] == 0
    chip.control(0x40)
    assert chip.outputs()[0] == 2
    chip = machine("NOP")
    run(chip, 512)
    assert (chip.cores[0].ex_pc, chip.cores[0].pc) == (511, 0)


def test_alu():
    chip = machine(
        """MOVI R0,127
        MOVI R0,511,1
        ADDI R0,1
        SUBI R0,1
        MOV R1,R0
        NOT R0
        MOVI R2,0x96
        BSWAP R2,1
        BSWAP R2
        OR R0,R2
        AND R0,R1
        XOR R0,R1
        ANDI R0,15
        ORI R0,8
        SUB R0,R1
        ADD R0,R1
        SHL R1,1
        BR C,carry
        HALT
    carry: SHR R1,2
        BITT R0,3
        HALT"""
    )
    run(chip, 3)
    c = chip.cores[0]
    assert c.regs[0] == 65535
    run(chip, 1)
    assert c.regs[0] == 0
    run(chip, 30)
    assert c.regs == [15, 0x3FFF, 0x6900, 0]
    assert c.done and c.flag(C) and not c.flag(Z)


@pytest.mark.parametrize("program,depth", [("RET", 0), ("CALL 0", 4)])
def test_stack_fault_preserves_frames(program, depth):
    chip = machine(program + "\nMOVI R1,42\nHALT")
    run(chip, 4 + depth * 2)
    c = chip.cores[0]
    assert c.stack == [1] * depth and FAULT_STK in c.faults
    assert c.fault_pc == 0 and c.done and c.regs[1] == 42


def test_ownership_bus_aux_and_reset():
    chip = GoldenModel()
    assert chip.outputs() == (2, 0, 0)
    chip.set_ownership(3, 6, 1, 2)
    assert [c.own for c in chip.cores] == [3, 4]
    sources = [
        "MOVI R0,3\nMOVI R0,6,1\nPIN_WR_BUS R0\nAUX_SET 3,1\nHALT",
        "PIN_SET 2,1\nPIN_SET 1,0\nMOVI R0,3\nAUX_WR R0\nHALT",
    ]
    for i, source in enumerate(sources):
        words = asm.assemble(source)
        chip.imem[i][: len(words)] = words
    chip.control(3)
    run(chip, 8)
    a, b = chip.cores
    assert (a.out, a.oe, b.out, b.oe) == (3, 3, 4, 4)
    assert chip.outputs() == (12, 7, 7)
    assert b.fault_pc == 1 and b.faults == {FAULT_OWN} and not a.faults
    chip.reset()
    assert chip.outputs() == (2, 0, 0)
    assert all(not c.faults and c.flags == c.tim == c.pc == 0 for c in chip.cores)
    assert chip.imem[1][0] == 0x5021


def test_unconditional_sync_and_pin_bus():
    chip = machine("PIN_RD_BUS R0\nPIN_RD_BUS R1\nPIN_GET R0,8\nPIN_RD_BUS R2\nHALT")
    chip.write_csr(2, 0x1C0F)
    assert chip.read_csr(2) == 0x1C00
    for ui, uio, pins in [
        (0xAC, 0x42, 0),
        (0xFC, 0x56, 0),
        (0x5C, 0, 0xA42),
        (0x0C, 0xFF, 0xF56),
        (0x0C, 0, 0x500),
    ]:
        chip.step(ui, uio)
        assert chip.pins == pins
    assert chip.cores[0].regs[:3] == [1, 0xA042, 0x5000]
    chip.step(255, 255, rst_n=False)
    assert chip.uio_sync1 == chip.uio_sync2 == chip.pins == 0


def test_shift_primitives_with_default_direction():
    chip = GoldenModel()
    chip.set_ownership(3, 0)
    c = chip.cores[0]
    c.regs[0] = 0x81
    c.shift_pin(0, 0, 0, 1, 0)
    assert c.flag(C) and (c.oe, c.out, c.regs[0]) == (0, 0, 0x40)
    c.shift_pin(0, 0, 0, 1, 0)
    assert not c.flag(C) and c.oe == 1
    c.shift_pin(2, 0, 1, 0, 2)
    assert c.regs[0] == 0x90
    c.shift_pin(1, 0, 1, 0, 0)
    assert (c.out, c.regs[0]) == (2, 0x120)
    c.shift_pin(3, 0, 1, 0, 2)
    assert c.regs[0] == 0x241
    c.shift_pin(5, 0, 0, 0, 0)
    assert c.flag(Z) and not c.flag(C)


@pytest.mark.parametrize(
    "mode,before,after", [("LOW", 1, 0), ("HIGH", 0, 1), ("RISING", 0, 1), ("FALLING", 1, 0)]
)
def test_pin_condition_on_last_poll(mode, before, after):
    chip = machine(f"WAIT_PIN {mode},0,1\nIRQ\nHALT")
    chip.control(0)
    run(chip, 2, before)
    chip.control(1)
    run(chip, 14, before)
    run(chip, 2, after)
    assert chip.cores[0].ex_pc == 0
    chip.step(IDLE, after)
    assert not chip.cores[0].flag(TO)
    assert chip.step(IDLE, after)[0] == 0


@pytest.mark.parametrize("field,ticks", [(0, 4096), (1, 16), (63, 1008)])
def test_pin_timeout(field, ticks):
    chip = machine(f"WAIT_PIN HIGH,0,{field}\nBR TO,3\nIRQ\nHALT")
    run(chip, ticks)
    assert not chip.cores[0].flag(TO)
    run(chip, 1)
    assert chip.cores[0].flag(TO)
    assert all(chip.step(IDLE, 0)[0] == 2 for _ in range(3))
    assert chip.cores[0].done


def test_deadlines_and_wrap():
    chip = machine(
        """MOVI R0,8
        DL_SET_P R0
        DL_SYNC
        WAIT_DL
        TIM_RD R1
        DELAY 3
        WAIT_DL
        TIM_RD R2
        WAIT_DL
        TIM_RD R3
        HALT"""
    )
    c = chip.cores[0]
    c.tim = 0xFFFFF4
    run(chip, 30)
    assert c.done and not c.faults
    assert c.regs == [8, 0, 8, 16]
    assert c.dt == 23
    chip = machine("DL_SYNC\nDELAY 1\nWAIT_DL\nDL_SYNC\nHALT")
    run(chip, 5)
    assert chip.cores[0].faults == {FAULT_DL}
    run(chip, 1)
    assert not chip.cores[0].faults


@pytest.mark.parametrize("sender", [0, 1])
def test_cross_core_visibility(sender):
    src = [
        "MOVI R0,1\nMOVI R0,511,1\nXPUT R0\nTRIG 2\nHALT",
        "DELAY 1\nBR XRX_VALID,5\nXGET R1\nWAIT_EVT 2,1\nHALT\nIRQ",
    ]
    chip = machine(*src[:: 1 if not sender else -1])
    receiver = chip.cores[1 - sender]
    run(chip, 4)
    assert list(receiver.xrx) == [0xFF81] and receiver.ex_pc == 2
    run(chip, 1)
    assert receiver.regs[1] == 0xFF81 and chip.event_pulse == chip.events == 4
    run(chip, 1)
    assert chip.event_pulse == chip.events == 0 and not receiver.xrx
    run(chip, 1)
    assert receiver.done and not receiver.flag(TO)


def test_events_and_fifo_depth():
    chip = machine("TRIG 0\nTRIG 1\nCLR_EVT 0\nWAIT_EVT 3,1\nHALT")
    run(chip, 19)
    assert chip.events == 2 and chip.cores[0].ex_pc == 3
    run(chip, 2)
    assert chip.cores[0].flag(TO) and chip.cores[0].done
    chip = machine("XPUT R0\n" * 5)
    run(chip, 6)
    assert chip.cores[0].flag(C)
    assert list(chip.cores[1].xrx) == [0] * 4


@pytest.mark.parametrize(
    "width,poly,seed,reflect,result",
    [
        (8, 0x07, 0, False, 0xF4),
        (16, 0x1021, 65535, False, 0x29B1),
        (32, 0x04C11DB7, 0xFFFFFFFF, True, 0x340BC6D9),
        (1, 1, 0, False, 1),
    ],
)
def test_crc(width, poly, seed, reflect, result):
    sequence = ["CRC_RST"]
    for byte in b"123456789":
        bits = f"{byte:08b}"
        sequence.extend("CRC_FEED_BIT #" + bit for bit in (bits[::-1] if reflect else bits))
    sequence.extend(["CRC_RD_LO R0", "CRC_RD_HI R1", "HALT"])
    chip = machine("\n".join(sequence))
    chip.crc = CRC(width, poly, seed, reflect)
    run(chip, len(sequence) + 1)
    assert chip.cores[0].regs[:2] == [result & 65535, result >> 16]


def test_dmem_mask_increment_arbitration():
    chip = machine(
        """MOVI R0,511
        DM_ADDR R0
        MOVI R1,0xAB
        DM_ST_LO R1
        DM_ST_HI R0,1
        DM_LD_HI R2
        HALT""",
        """MOVI R0,511
        DM_ADDR R0
        NOP
        DM_LD_LO R2,1
        HALT""",
    )
    chip.dmem[511] = 0xCDEF1234
    chip.dmem[0] = 0xBEEF0000
    a, b = chip.cores
    run(chip, 5)
    assert a.ex_pc == b.ex_pc == 3
    run(chip, 1)
    assert chip.dmem[511] == 0xCDEF00AB and a.ex_pc == 4 and b.ex_pc == 3
    run(chip, 1)
    assert b.regs[2] == 0xAB and b.ptr == 0
    run(chip, 4)
    assert a.done and a.ptr == 0 and a.regs[2] == 0xBEEF
    assert chip.dmem[511] == 0x01FF00AB


def test_capture_trigger_count_and_stop():
    chip = machine("CAP_CTL 1\nWAIT_EVT 3,2\nCAP_CNT R0\nCAP_CTL 2\nHALT")
    chip.capture = Capture(mask=3, trigger_mask=3, trigger_value=2)
    run(chip, 3)
    run(chip, 3, 5)
    run(chip, 3, 2)
    assert chip.events == 8 and chip.dmem[:2] == [0x30005, 0x20002]
    run(chip, 4, 2)
    run(chip, 2, 3)
    assert chip.events == 0 and not chip.capture.armed
    assert chip.cores[0].regs[0] == chip.capture.count == 2


def test_capture_capacity():
    chip = GoldenModel()
    chip.capture = Capture(1, 2, 2)
    chip.control(0x20)
    for t in range(1, 521):
        chip.step(IDLE, t & 1)
    assert chip.capture.count == 512
    assert chip.dmem == [0x20001, 0] + [1, 0] * 255
    assert chip.read_csr(0x14) == 0x4200 and chip.status_bytes()[3] == 2


class SpiPins:
    """Bit-level machine.SPI and CS test double, exactly 3 chip clocks per half."""

    def __init__(self, chip):
        self.chip = chip
        self.frames = []

    def hold(self, ui):
        for _ in range(3):
            uo, _, _ = self.chip.step(ui | 8, 0)
        return uo & 1

    def value(self, level):
        self.hold(level << 2)

    def write_readinto(self, tx, rx):
        self.frames.append(tx)
        for i, byte in enumerate(tx):
            for shift in reversed(range(8)):
                mosi = (byte >> shift & 1) << 1
                bit = self.hold(mosi)
                assert self.hold(mosi | 1) == bit
                rx[i] = ((rx[i] << 1) | bit) & 255
        self.hold(0)


def connect(chip):
    port = SpiPins(chip)
    return WireForge(port, port), port


def test_wire_ping_sram_and_debug():
    chip = GoldenModel()
    host, port = connect(chip)
    assert host.ping() == 0x5746
    assert port.frames[-1] == bytes.fromhex("01 00 00")
    host.wr_dmem(510, [0x12345678, 0x90ABCDEF])
    assert port.frames[-1] == bytes.fromhex("20 01 fe 12 34 56 78 90 ab cd ef")
    assert host.rd_dmem(510, 2) == [0x12345678, 0x90ABCDEF]
    for i in (0, 1):
        host.load_imem(i, [0x2345, 0x6789], 510, verify=True)
        assert port.frames[-2] == bytes([0x10 + i, 1, 254, 0x23, 0x45, 0x67, 0x89])
        host.load_imem(i, asm.assemble("MOVI R0,42\nHALT"), verify=True)
    host.wr_ctrl(0x10)
    host.debug_step(3)
    a, b = chip.cores
    assert (a.tim, b.tim, a.regs[0], b.regs[0]) == (1, 1, 0, 0)
    host.debug_step(2)
    assert (a.tim, b.tim, a.regs[0], b.regs[0]) == (1, 2, 0, 42)
    host.wr_ctrl(12)
    assert all(c.tim == c.pc == 0 and not c.run for c in chip.cores)


@pytest.mark.parametrize("core", [0, 1])
def test_wire_loading_isolation(core):
    chip = GoldenModel()
    host, _ = connect(chip)
    host.load_imem(core, [0x7000, 0xABCD])
    host.wr_ctrl(1 << core)
    host.load_imem(core, [1, 2, 3])
    host.load_imem(1 - core, [3, 2, 1], verify=True)
    assert chip.cores[core].run and chip.cores[core].faults == {FAULT_LOAD}
    assert not chip.cores[1 - core].faults
    host.wr_ctrl(0)
    assert host.rd_imem(core, 0, 3) == [0x7000, 0xABCD, 0]
    host.wr_ctrl(64)
    assert not chip.cores[core].faults


@pytest.mark.parametrize("core", [0, 1])
def test_wire_fifo(core):
    chip = GoldenModel()
    host, _ = connect(chip)
    data = bytes([0, 0x55, 255, 1])
    host.push_tx(core, data)
    assert bytes(chip.cores[core].tx) == data
    host.load_imem(core, asm.assemble("TX_POP R0\nRX_PUSH R0\n" * 4 + "HALT"))
    host.wr_ctrl(1 << core)
    run(chip, 12)
    assert chip.cores[core].done and not chip.cores[core].tx
    assert host.pop_rx(core) == data
    assert host.pop_rx(core) == b""


def test_host_raw_commands_and_error_cleanup():
    class Recorder:
        def value(self, level):
            self.cs = level

        def write_readinto(self, tx, rx):
            assert self.cs == 0
            self.sent = tx
            rx[-2:] = b"\x12\x34"

    spi = Recorder()
    host = WireForge(spi, spi)
    host.wr_csr(0xAA, 0xCAFE)
    assert spi.sent == bytes.fromhex("04 aa ca fe")
    assert host.rd_csr(0x55) == 0x1234
    assert spi.sent == bytes.fromhex("05 55 00 00")
    assert host.rd_status() == bytes.fromhex("00 00 12 34")
    assert spi.sent == bytes.fromhex("02 00 00 00 00")
    with pytest.raises(ValueError):
        host.rd_imem(2)
    with pytest.raises(ValueError):
        host.load_imem(0, [1, 2], addr=511)
    with pytest.raises(ValueError):
        host.wr_dmem(0, [-1])
    with pytest.raises(OSError, match="readback"):
        host.load_imem(0, [1], verify=True)
    assert spi.cs == 1
    chip = GoldenModel()
    host, port = connect(chip)
    assert host.rd_status() == bytes.fromhex("04 04 00 00")
    assert port.chip.spi.prev & 4


def test_reset_defaults_and_capture_stall():
    chip = machine("NOP\nSHIN_MSB R0,1,0,0\nCRC_RST\nWAIT_EVT 2,0")
    run(chip, 5, 2)
    assert chip.cores[0].regs[0] == 1 and chip.crc.state == 0
    assert chip.cores[0].ex_pc == 3 and chip.cores[0].age == 1
    chip = machine("DM_ADDR R0\nDM_LD_LO R1")
    chip.capture = Capture(1, 1, 1)
    chip.control(0x21)
    run(chip, 3, 1)
    assert chip.port == "capture" and chip.cores[0].ex_pc == 1
    run(chip, 2, 1)
    assert chip.cores[0].regs[1] == 1


def device(name, own, data=b"", **defines):
    chip = GoldenModel()
    chip.set_ownership(own, 0)
    words = asm.assemble(firmware(name), defines)
    chip.imem[0][: len(words)] = words
    chip.cores[0].tx.extend(data)
    chip.control(1)
    return chip


@pytest.mark.parametrize("period", [48, 417])
def test_uart_tx(period):
    data = bytes([0x55, 0x00, 0xFF, 0xA3])
    chip = device("uart_tx", 1, data, PERIOD=period)
    line = []
    for _ in range(len(data) * (11 * period + 32)):
        _, out, oe = chip.step(IDLE, 0)
        line.append(out & 1 if oe & 1 else 1)
    pos = 0
    for byte in data:
        start = line.index(0, pos)
        frame = [0] + [(byte >> k) & 1 for k in range(8)] + [1]
        pos = start + 10 * period
        assert line[start:pos] == [bit for bit in frame for _ in range(period)]
    assert all(line[pos:]) and not chip.cores[0].faults


@pytest.mark.parametrize("period", [48, 417])
@pytest.mark.parametrize("skew", [-0.01, 0, 0.01])
def test_uart_rx(period, skew):
    chip = device("uart_rx", 0, PERIOD=period)
    # Long idle crosses WAIT_PIN's maximum bound. Reject a short false start.
    run(chip, 4200, 1)
    run(chip, 4)
    run(chip, period, 1)
    payload = b"\x00\xff\x81\x5a"
    bits = "".join("0" + f"{byte:08b}"[::-1] + "1" for byte in payload)
    exact = (48 if period == 48 else 48_000_000 / 115200) * (1 + skew)
    for k, bit in enumerate(bits):
        run(chip, round((k + 1) * exact) - round(k * exact), int(bit))
    assert bytes(chip.cores[0].rx) == payload
    assert not chip.cores[0].faults


@pytest.mark.parametrize("idle", range(4095, 4107))
def test_uart_rx_timeout_rearm(idle):
    # uart_rx already tests the low level again after its WAIT_PIN timeout.
    chip = device("uart_rx", 0)
    run(chip, idle, 1)
    for bit in "0110000001":  # 0x03, LSB first, with start and stop
        run(chip, 48, int(bit))
    assert list(chip.cores[0].rx) == [3] and not chip.irq_sw_sticky


def test_uart_framing_error():
    chip = device("uart_rx", 0)
    run(chip, 50, 1)
    outputs = [chip.step(IDLE, 0)[0] for _ in range(480)]
    assert 0 in outputs and not any(outputs[outputs.index(0) :])
    assert chip.irq_sw_sticky and not chip.cores[0].rx


@pytest.mark.parametrize("mode", range(4))
@pytest.mark.parametrize("half", [6, 12, 24])
def test_spi_master(mode, half):
    tx, reply = b"\xaa\x61", b"\x96\x38"
    chip = device("spi_master", 0b1011, tx, MODE=mode, HALF=half)
    cpol, cpha = mode >> 1, mode & 1
    previous = 8 | cpol
    frames = []
    edges = []
    miso = 0
    for tick in range(48 * half + 100):
        _, out, oe = chip.step(IDLE, miso << 2)
        assert not oe & 4
        pins = out & oe | (8 & ~oe)
        if previous & 8 and not pins & 8:
            assert pins & 1 == cpol and oe == 11
            edges, bits = [], []
            response = f"{reply[len(frames)]:08b}"
            if not cpha:
                miso = int(response[0])
        if not pins & 8 and (previous ^ pins) & 1:
            edges.append(tick)
            leading = pins & 1 != cpol
            if leading != cpha:
                assert not (previous ^ pins) & 2
                bits.append(str(pins >> 1 & 1))
            elif len(bits) < 8:
                miso = int(response[len(bits)])
        if pins & 8 and not previous & 8:
            assert pins & 1 == cpol and len(edges) == 16
            assert all(b - a == half for a, b in zip(edges, edges[1:]))
            assert len(bits) == 8
            frames.append(int("".join(bits), 2))
        previous = pins
    assert bytes(frames) == tx
    assert bytes(chip.cores[0].rx) == reply and not chip.cores[0].faults


@pytest.mark.parametrize("mode", range(4))
@pytest.mark.parametrize("half", [6, 12, 24, 35, 60, 64, 240])
def test_spi_slave(mode, half):
    outgoing, incoming = b"\xc3\x69", b"\x25\xe2"
    chip = device("spi_slave", 4, outgoing, MODE=mode)
    cpol, cpha = mode >> 1, mode & 1
    idle = 8 | cpol
    for rx, tx in zip(incoming, outgoing):
        for _ in range(24):
            assert chip.step(IDLE, idle)[2] == 0
        bus = cpol
        if not cpha:
            bus |= (rx >> 7) << 1
        run(chip, 12, bus)
        result = 0
        for edge in range(16):
            leading = not (edge & 1)
            bus ^= 1
            if leading != cpha:
                _, out, oe = chip.outputs()
                assert oe == 4
                result = (result << 1) | (out >> 2 & 1)
            else:
                index = edge // 2 + (not cpha)
                if index < 8:
                    bus = (bus & ~2) | ((rx >> (7 - index)) & 1) << 1
            run(chip, half, bus)
        run(chip, 4, bus)
        assert result == tx
        assert chip.step(IDLE, idle)[2] == 0
    assert bytes(chip.cores[0].rx) == incoming and not chip.cores[0].faults
    assert not chip.irq_sw_sticky


def i2c_bus(stretch=0, nack=None, hold=236):
    """Pull-up bus and a register device. Decode only edges, never CPU state."""
    response = b"\xa6\x39"
    chip = device("i2c_master", 3, [0xA0, 0x42, len(response)], HOLD=hold)
    sda = scl = True
    pull_data = False
    held = 0
    stretch_at = None
    pending = None
    transfer = []
    bits = []
    events = []
    last_rise = None
    reading = False
    irq = False
    for tick in range(40000):
        uo, out, oe = chip.outputs()
        assert out == 0 and oe & ~3 == 0
        irq |= not uo & 2
        old_data, old_clk = sda, scl
        if not old_clk and not oe & 2 and stretch_at is None:
            stretch_at = tick
            held = stretch
        scl = not (oe & 2 or held)
        if held:
            held -= 1
        sda = not (oe & 1 or pull_data)
        if old_clk and scl and old_data != sda:
            assert not bits
            events.append("STOP" if sda else "START")
            pending = None
        elif not old_clk and scl:
            if last_rise is None:
                assert tick - stretch_at == stretch
            else:
                assert tick - last_rise >= 2 * hold
            last_rise = tick
            pending = int(sda)
        elif old_clk and not scl:
            if pending is not None:
                bits.append(pending)
                pending = None
            if len(bits) == 9:
                byte = int("".join(map(str, bits[:8])), 2)
                events.append((byte, bits[-1]))
                transfer.append(byte)
                if len(transfer) == 3 and byte == 0xA1 and not bits[-1]:
                    reading = True
                bits.clear()
            pull_data = False
            if reading:
                index = len(transfer) - 3
                if index < len(response) and len(bits) < 8:
                    pull_data = not (response[index] >> (7 - len(bits)) & 1)
            elif len(bits) == 8:
                pull_data = len(transfer) != nack
        chip.step(IDLE, int(sda) | int(scl) << 1)
        if chip.cores[0].done:
            assert chip.outputs()[2] == 0 and not chip.cores[0].faults
            return events, bytes(chip.cores[0].rx), irq, tick
    pytest.fail("I2C transaction did not terminate")


@pytest.mark.parametrize("hold", [236, 60])
def test_i2c_ack_repeated_start_stretch_and_final_nack(hold):
    baseline = i2c_bus(hold=hold)
    delayed = i2c_bus(stretch=197, hold=hold)
    expected = [
        "START",
        (0xA0, 0),
        (0x42, 0),
        "START",
        (0xA1, 0),
        (0xA6, 0),
        (0x39, 1),
        "STOP",
    ]
    assert baseline[0] == delayed[0] == expected
    assert baseline[1] == delayed[1] == b"\xa6\x39"
    assert delayed[-1] - baseline[-1] == 197


@pytest.mark.parametrize("nack", range(3))
def test_i2c_device_nack(nack):
    events, data, irq, _ = i2c_bus(nack=nack)
    assert events[-2:] == [((0xA0, 0x42, 0xA1)[nack], 1), "STOP"]
    assert not data and irq


def test_i2c_permanent_stretch():
    events, data, irq, tick = i2c_bus(stretch=10000)
    assert events == ["START"] and not data and irq
    assert 4096 <= tick < 5500


@pytest.mark.parametrize("writer", [0, 1])
def test_back_to_back_dmem_requests(writer):
    sources = [
        "DM_ADDR R0\nMOVI R1,42\nDM_ST_LO R1\nHALT",
        "DM_ADDR R0\nDELAY 1\nDM_LD_LO R1\nHALT",
    ]
    chip = machine(sources[writer], sources[1 - writer])
    run(chip, 7)
    assert chip.cores[1 - writer].regs[1] == chip.dmem[0] == 42


def test_wire_halt_during_final_load_bit():
    chip = GoldenModel()
    host, _ = connect(chip)
    # CLK 241 samples SCLK into sync1, 242 into sync2, 243 consumes sync2.
    chip.imem[0][:2] = asm.assemble("DELAY 240\nHALT")
    chip.control(1)
    host.load_imem(0, [0x4321])
    assert chip.cores[0].tim == 243 and chip.cores[0].done
    assert FAULT_LOAD in chip.cores[0].faults and chip.imem[0][0] == 0x10F0


def test_host_csr_frames_outside_map():
    chip = GoldenModel()
    host, _ = connect(chip)
    host.wr_csr(0xCB, 0x71AA)
    assert host.rd_csr(0xBC) == host.rd_csr(0xCB) == 0


def test_raw_host_framing(monkeypatch):
    # Opaque test bytes. No simulated CSR or status bit assignment.
    chip = GoldenModel()
    host, _ = connect(chip)
    writes = []
    monkeypatch.setattr(chip, "write_csr", lambda a, v: writes.append((a, v)))
    monkeypatch.setattr(chip, "read_csr", lambda a: a << 8 | 0xBA)
    monkeypatch.setattr(chip, "status_bytes", lambda: bytes.fromhex("87 65 43 21"))
    host.wr_csr(0xCB, 0x71AA)
    assert writes == [(0xCB, 0x71AA)]
    assert host.rd_csr(0xBC) == 0xBCBA
    assert host.rd_status() == bytes.fromhex("87 65 43 21")


def test_uart_pair_from_host():
    chip = GoldenModel()
    chip.set_ownership(1, 0)
    host, _ = connect(chip)
    for i, name in enumerate(("uart_tx", "uart_rx")):
        host.load_imem(i, asm.assemble(firmware(name)), verify=True)
    host.push_tx(0, b"\x32\x01\xf0")
    host.wr_ctrl(3)
    for _ in range(1650):
        _, out, oe = chip.outputs()
        chip.step(IDLE, out & 1 if oe & 1 else 1)
    host.wr_ctrl(0)
    assert host.pop_rx(1) == b"\x32\x01\xf0"
    assert not any(c.faults for c in chip.cores)


def test_external_pause_and_unbounded_event_enable():
    chip = machine("WAIT_EVT 0,0\nIRQ\nHALT", "DELAY 4095\nTRIG 0\nHALT")
    chip.allow_unbounded_evt = True
    chip.external_gate = True
    run(chip, 20)
    for _ in range(100):
        chip.step(4, 0)
    assert [c.tim for c in chip.cores] == [20, 20]
    run(chip, 4080)
    assert chip.events == 1 and not chip.cores[0].flag(TO)
    run(chip, 1)
    assert not chip.events
    assert chip.step(IDLE, 0)[0] == 0


def test_mask_ownership_and_fault_clear():
    chip = GoldenModel()
    chip.set_ownership(1, 0)
    chip.imem[0][:6] = asm.assemble(
        "MOVI R0,3\nPIN_MASK_OUT R0,3\nPIN_MASK_OE R0,3\nCLR_FAULT\nPIN_SET 0,2\nHALT"
    )
    chip.control(1)
    run(chip, 4)
    assert chip.outputs()[1:] == (1, 1) and chip.cores[0].faults == {FAULT_OWN}
    run(chip, 2)
    assert not chip.cores[0].faults and chip.outputs()[2] == 0


def test_register_crc_feed_and_high_timer():
    chip = machine("MOVI R0,1\nCRC_RST\nCRC_FEED_BIT R0\nCRC_RD_LO R1\nTIM_RD R2,1\nHALT")
    chip.crc = CRC(5, 5, 0, False)
    chip.cores[0].tim = 0x9A0000
    run(chip, 7)
    assert chip.cores[0].regs[1:3] == [5, 0x9A]


@pytest.mark.parametrize("mode", range(4))
@pytest.mark.parametrize("edges", [5, 6])
def test_spi_slave_abort_and_stalled_clock(mode, edges):
    chip = device("spi_slave", 4, b"\x55", MODE=mode)
    bus = mode >> 1
    run(chip, 24, bus | 8)
    run(chip, 12, bus)
    for _ in range(edges):
        bus ^= 1
        run(chip, 6, bus)
    run(chip, 4100, bus)
    assert chip.outputs()[2] == 4 and not chip.irq_sw_sticky
    run(chip, 48, bus | 8)
    assert chip.outputs()[2] == 0 and chip.irq_sw_sticky
    assert chip.cores[0].run and not chip.cores[0].rx


@pytest.mark.parametrize("mode", range(4))
def test_spi_pair_fastest_rate(mode):
    chip = GoldenModel()
    chip.set_ownership(11, 4)
    for i, (name, data) in enumerate([("spi_master", b"\x91\xaf"), ("spi_slave", b"\x36\x5a")]):
        defines = {"MODE": mode}
        if i == 0:
            defines["HALF"] = 6
        words = asm.assemble(firmware(name), defines)
        chip.imem[i][: len(words)] = words
        chip.cores[i].tx.extend(data)
    chip.control(2)
    run(chip, 24, 8)
    chip.control(3)
    pins = 8
    for _ in range(350):
        _, out, oe = chip.step(IDLE, pins)
        pins = out & oe | 8 & ~oe
    a, b = chip.cores
    assert bytes(a.rx) == b"\x36\x5a" and bytes(b.rx) == b"\x91\xaf"
    assert not (a.faults or b.faults)


def test_trailing_defaults_preserve_raw_shift_fields():
    assert asm.assemble("SHOUT_LSB R0,7\nSHIN_MSB R3,11\nSHOUT_DIFF R2,6,1") == [
        0x4070,
        0x4CB3,
        0x4A64,
    ]
    assert asm.disassemble(0x4164) == "SHOUT_DIFF R0, #6, #0, #1"
    assert asm.disassemble(0x4065) == "SHIN_DIFF R0, #6"
    assert asm.assemble("WAIT_EVT 1\nWAIT_PIN LOW,0") == [0x501, 0x6000]


@pytest.mark.parametrize(
    "instruction,a,b,result,flags",
    [
        ("MOV R0,R1", 1, 0x8000, 0x8000, C | N),
        ("ADD R0,R1", 0xFFFF, 1, 0, C | Z),
        ("ADD R0,R1", 0x7FFF, 1, 0x8000, N),
        ("SUB R0,R1", 0, 1, 0xFFFF, N),
        ("SUB R0,R1", 1, 1, 0, C | Z),
        ("SUB R0,R1", 0xFFFF, 1, 0xFFFE, C | N),
        ("AND R0,R1", 0xFFFF, 0, 0, C | Z),
        ("OR R0,R1", 1, 0x8000, 0x8001, C | N),
        ("XOR R0,R1", 0xAAAA, 0xAAAA, 0, C | Z),
        ("CMP R0,R1", 7, 7, 7, C | Z),
        ("CMP R0,R1", 0, 1, 0, N),
        ("CMP R0,R1", 0x8000, 1, 0x8000, C),
        ("SHL R0,0", 0x8000, 0, 0x8000, C | N),
        ("SHL R0,1", 0x8000, 0, 0, C | Z),
        ("SHL R0,15", 1, 0, 0x8000, N),
        ("SHL R0,15", 2, 0, 0, C | Z),
        ("SHR R0,0", 0, 0, 0, C | Z),
        ("SHR R0,1", 1, 0, 0, C | Z),
        ("SHR R0,15", 0x8000, 0, 1, 0),
        ("SHR R0,15", 0x4000, 0, 0, C | Z),
        ("ADDI R0,15", 0xFFF1, 0, 0, C | Z),
        ("ADDI R0,1", 0x7FFF, 0, 0x8000, N),
        ("SUBI R0,15", 15, 0, 0, C | Z),
        ("SUBI R0,1", 0, 0, 0xFFFF, N),
        ("ANDI R0,15", 0xFFF0, 0, 0, C | Z),
        ("ORI R0,15", 0x8000, 0, 0x800F, C | N),
        ("NOT R0", 0xFFFF, 0, 0, C | Z),
        ("BITT R0,15", 1, 0, 1, C | Z | N),
        ("BITT R0,0", 1, 0, 1, C | N),
        ("BSWAP R0", 0x0180, 0, 0x8001, C | N),
        ("BSWAP R0,1", 0xBE01, 0, 0xBE80, C | N),
    ],
)
def test_alu_flag_masks(instruction, a, b, result, flags):
    # Vary the incoming bits independently of the arithmetic result.
    for initial in (0, TO | C | Z | N):
        chip = machine(instruction)
        c = chip.cores[0]
        c.regs[:2] = a, b
        c.flags = initial
        run(chip, 2)
        preserved = TO
        if instruction.startswith("BITT"):
            preserved |= C | N
        elif not instruction.startswith(
            ("ADD", "SUB", "CMP", "SHL", "SHR")
        ) or instruction.endswith(",0"):
            preserved |= C
        assert c.flags == (flags & ~preserved) | (initial & preserved)
        assert c.regs == [result, b, 0, 0]


@pytest.mark.parametrize(
    "instruction,a,pins,result,out,oe,flags",
    [
        ("SHOUT_LSB R1,2,1", 0x101, 0, 0x80, 4, 4, C),
        ("SHOUT_LSB R1,2,0,1", 1, 0, 0, 0, 0, Z | C),
        ("SHOUT_MSB R1,2,0,1", 0x4000, 0, 0x8000, 0, 4, Z),
        ("SHOUT_MSB R1,2", 0x8081, 0, 0x102, 4, 4, C),
        ("SHIN_LSB R1,11,1,1", 0xAB03, 0x800, 0xAB81, 0, 0, C),
        ("SHIN_LSB R1,0", 0xAB01, 0, 0xAB00, 0, 0, Z),
        ("SHIN_MSB R1,2,1,1", 0xFFFF, 4, 0xFFFF, 0, 0, C),
        ("SHIN_MSB R1,2", 0x4080, 0, 0x8100, 0, 0, Z),
    ],
)
def test_single_ended_shift(instruction, a, pins, result, out, oe, flags):
    chip = machine("NOP\n" + instruction)
    c = chip.cores[0]
    c.own, c.regs[1], c.flags = 4, a, TO | N | Z
    chip.step(IDLE | (pins >> 8) << 4, pins & 255)
    chip.step(IDLE, 0)
    assert chip.step(IDLE, 0) == (2, out, oe)
    assert c.regs[1] == result and c.flags == TO | flags


@pytest.mark.parametrize(
    "direction,od,a,result,out,oe,flags",
    [
        (0, 0, 1, 0, 1, 3, C | Z),
        (0, 0, 0x80, 0x40, 2, 3, 0),
        (1, 0, 0x80, 0x100, 1, 3, C | Z),
        (1, 0, 0x8001, 2, 2, 3, 0),
        (0, 1, 0xA5, 0xA5, 0, 3, C | N),
        (1, 1, 0xA5, 0xA5, 3, 0, C | N),
    ],
)
def test_shout_diff(direction, od, a, result, out, oe, flags):
    chip = machine(f"SHOUT_DIFF R3,6,{direction},{od}")
    c = chip.cores[0]
    c.own = c.oe = c.out = 0xC1
    c.regs[3], c.flags = a, TO | C | N
    run(chip, 2)
    assert chip.outputs() == (2, out << 6 | 1, oe << 6 | 1)
    assert (c.regs[3], c.flags) == (result, TO | flags)


@pytest.mark.parametrize(
    "dp,dm,result,flags",
    [(0, 0, 0xAB01, Z), (1, 0, 0xAB80, C), (0, 1, 0xAB00, 0), (1, 1, 0xAB01, Z | C | N)],
)
def test_shin_diff(dp, dm, result, flags):
    chip = machine("NOP\nSHIN_DIFF R0,2,1,1")
    c = chip.cores[0]
    c.flags, c.regs[0] = TO | N | Z, 0xAB01
    run(chip, 3, dp << 2 | dm << 3)
    assert (c.regs[0], c.flags) == (result, TO | flags)


def test_diff_ownership_violation_masks_only_forbidden_pin():
    chip = machine("NOP\nSHOUT_DIFF R0,0")
    c = chip.cores[0]
    c.own = 1
    run(chip, 3)
    assert chip.outputs() == (0, 0, 1)
    assert (c.faults, c.fault_pc) == ({FAULT_OWN}, 1)


@pytest.mark.parametrize(
    "word",
    [
        0x0800,
        0x0FFF,
        0x4006,
        0x4FFF,
        0x4080,
        0x4081,
        0x40C2,
        0x40C3,
        0x4074,
        0x4075,
        0x5080,
        0x5004,
        0x51C0,
        0x6300,
        0xD070,
        0xD0FF,
    ],
)
def test_reserved_subfunctions_are_clean_nops(word):
    chip = machine(f".word {word}\nHALT")
    c = chip.cores[0]
    c.regs, c.flags = [0xABCD] * 4, TO | C | N
    run(chip, 3)
    assert c.done and c.tim == 3 and c.pc == 2 and c.flags == TO | C | N
    assert c.regs == [0xABCD] * 4 and c.ptr == 0 and not c.faults
    assert not chip.events and not chip.capture.armed and chip.outputs() == (2, 0, 0)


def test_wait_default_timeout_and_to_clear():
    chip = machine("WAIT_EVT 0\nWAIT_PIN LOW,0\nWAIT_PIN HIGH,0,1\nWAIT_EVT 3\nHALT")
    c = chip.cores[0]
    c.flags = C | Z | N
    run(chip, 4096)
    assert c.flags == 7 and c.ex_pc == 0
    run(chip, 1)
    assert c.flags == 15 and c.ex_pc == 1
    run(chip, 1)
    assert c.flags == 7 and c.ex_pc == 2
    run(chip, 16)
    assert c.flags == 15 and c.ex_pc == 3
    chip.events = 8
    run(chip, 1)
    assert c.flags == 7 and c.ex_pc == 4 and not chip.events


def test_missed_deadline_resync_across_wrap():
    chip = machine("NOP\nWAIT_DL\nWAIT_DL\nHALT")
    c = chip.cores[0]
    c.tim, c.dt, c.dp = 0xFFFFFC, 0xFFFFFD, 3
    run(chip, 3)
    assert (c.dt, c.tim, c.faults, c.fault_pc) == (1, 0xFFFFFF, {FAULT_DL}, 1)
    run(chip, 2)
    assert c.ex_pc == 2 and c.tim == 1
    run(chip, 1)
    assert c.dt == 4 and c.ex_pc == 3 and c.fault_pc == 1


def test_all_csr_addresses_over_spi():
    chip = GoldenModel()
    host, _ = connect(chip)
    for addr in range(0x16):
        assert host.rd_csr(addr) == {2: 0x1C00, 7: 7}.get(addr, 0)
    for addr, value in enumerate(
        [
            0xFF35,
            0xFFCA,
            0xFFFF,
            0x1234,
            0x5678,
            0x9ABC,
            0xDEF0,
            0xFFFF,
            0x8001,
            0xABCD,
            0xDCBA,
        ]
    ):
        host.wr_csr(addr, value)
    for addr in range(0x0B, 0x16):
        host.wr_csr(addr, 0xFFFF)
    assert [host.rd_csr(i) for i in range(0x16)] == [
        0xCA35,
        0x350A,
        0x1F00,
        0x1234,
        0x5678,
        0x9ABC,
        0xDEF0,
        0x11F,
        0x8001,
        0xABCD,
        0xDCBA,
    ] + [0] * 11
    assert chip.crc.poly == 0x56781234 and chip.crc.seed == 0xDEF09ABC
    assert chip.crc.width == 32 and chip.crc.reflected
    assert chip.allow_unbounded_evt and chip.external_gate
    assert chip.step(255, 255, rst_n=False) == (2, 0, 0)
    assert chip.sync1 == chip.sync2 == 4 and chip.crc.state == 0
    assert [chip.read_csr(i) for i in range(0x16)] == [0, 0, 0x1C00, 0, 0, 0, 0, 7] + [0] * 14


def test_host_helpers_drive_real_csrs():
    import host_rp2350 as wf

    chip = GoldenModel()
    host, _ = connect(chip)
    host.set_ownership(0xF, 0xFF, 1, 3)
    assert host.rd_csr(wf.PIN_OWN_MASK) == 0xF00F
    assert host.rd_csr(wf.AUX_OWN_MASK) == 0x201
    host.configure_capture(0xF01, 3, 2)
    assert [host.rd_csr(i) for i in (wf.CAP_MASK, wf.CAP_TRIG_MASK, wf.CAP_TRIG_VAL)] == [
        0xF01,
        3,
        2,
    ]
    host.configure_crc(32, 0x04C11DB7, 0xFFFFFFFF, reflected=True)
    host.load_imem(0, asm.assemble("CRC_RST\nCRC_FEED_BIT #0\nRET\nHALT"))
    host.load_imem(1, asm.assemble("TRIG 1\nWAIT_DL\nHALT"))
    host.control(run=3, cap_arm=True)
    assert host.rd_csr(wf.DBG_CAP_CNT) == 0x8000
    assert host.rd_csr(wf.DBG_EVENTS) == 2
    assert host.rd_csr(wf.DBG_CORE0_PC) == 4 and host.rd_csr(wf.DBG_CORE1_PC) == 3
    assert host.rd_csr(wf.DBG_CORE0_FAULT_PC) == 2 and host.rd_csr(wf.DBG_CORE1_FAULT_PC) == 1
    assert chip.crc.state == 0x92477CDF
    assert host.rd_status() == bytes.fromhex("26 26 42 29")
    host.control(reset=3, clear_faults=True)
    assert host.rd_status() == bytes.fromhex("04 04 00 21")
    assert host.rd_csr(wf.PIN_OWN_MASK) == 0xF00F
    with pytest.raises(ValueError):
        host.configure_crc(5, 32)
    with pytest.raises(ValueError):
        host.set_ownership(0, 0, 64)
    with pytest.raises(ValueError):
        host.control(run=4)
    with pytest.raises(ValueError):
        host.configure_capture(-1)


def test_wire_status_all_fields_and_snapshot_timing():
    chip = machine("DELAY 4095", "IRQ\nHALT")
    a, b = chip.cores
    a.tx.append(42)
    a.rx.append(0)
    b.xrx.append(0)
    a.faults.update((FAULT_OWN, FAULT_DL))
    b.faults.update((FAULT_STK, FAULT_LOAD))
    chip.events = 10
    chip.arm()
    host, _ = connect(chip)
    assert host.rd_status() == bytes.fromhex("29 36 A5 AD")
    assert host.status() == {
        "cores": [
            dict(run=True, done=False, tx_empty=False, rx_valid=True, xrx_valid=False, faults=5),
            dict(run=False, done=True, tx_empty=True, rx_valid=False, xrx_valid=True, faults=10),
        ],
        "cap_armed": True,
        "cap_full": False,
        "irq_sw_sticky": True,
        "irq_active": True,
        "events": 10,
    }

    chip = GoldenModel()
    host, _ = connect(chip)
    # The last CMD bit and IRQ execute together at edge 3 + 8*6.
    chip.imem[0][:4] = asm.assemble("DELAY 48\nIRQ\nTRIG 2\nHALT")
    chip.control(1)
    assert host.rd_status() == bytes.fromhex("05 04 00 00")
    assert host.rd_status() == bytes.fromhex("06 04 00 4C")


def test_independent_irq_gates_and_sticky_clear():
    chip = machine("IRQ\nCLR_FAULT\nHALT", "RET\nHALT")
    host, _ = connect(chip)
    assert chip.irq_sw_sticky and chip.cores[1].faults == {FAULT_STK}
    host.wr_csr(2, 0)
    assert chip.irq_n == 1 and host.rd_status()[3] == 4
    for enable in (0x800, 0x1000):
        host.wr_csr(2, enable)
        assert chip.irq_n == 0 and host.rd_status()[3] == 12
    host.wr_csr(2, 0x400)
    assert chip.irq_n == 1
    chip.cores[1].rx.append(42)
    host.wr_ctrl(0xC0)
    assert host.rd_status() == bytes.fromhex("06 0E 00 08")
    assert host.pop_rx(1) == b"*" and chip.outputs() == (2, 0, 0)


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize(
    "instruction, expected",
    [("PIN_SET 0,1", {FAULT_OWN}), ("RET", {FAULT_STK}), ("WAIT_DL", {FAULT_DL}), ("IRQ", set())],
)
def test_sticky_host_clear(index, instruction, expected):
    chip = GoldenModel()
    host, _ = connect(chip)
    # CS setup + two bytes = 99 clocks, including fetch and the colliding EX.
    chip.imem[index][:3] = asm.assemble(f"DELAY 96\n{instruction}\nHALT")
    chip.control(1 << index)
    for c in chip.cores:
        c.faults.update((FAULT_OWN, FAULT_STK, FAULT_DL, FAULT_LOAD))
        c.fault_pc = 17
    chip.irq_sw_sticky = instruction != "IRQ"
    host.wr_ctrl(0x40 | (1 << index))
    core, peer = chip.cores[index], chip.cores[1 - index]
    assert core.done and core.faults == expected
    assert core.fault_pc == (1 if expected else 17)
    assert not peer.faults and peer.fault_pc == 17
    assert chip.irq_sw_sticky == (instruction == "IRQ") and chip.outputs() == (0, 0, 0)
    host.wr_ctrl(0x40)
    assert not core.faults and not chip.irq_sw_sticky and chip.irq_n == 1


@pytest.mark.parametrize("instruction, kept", [("CLR_FAULT", set()), ("DL_SYNC", {FAULT_STK})])
@pytest.mark.parametrize("command, delay", [("read", 144), ("csr", 192), ("write", 240)])
def test_sticky_load_during_core_clear(command, delay, instruction, kept):
    chip = GoldenModel()
    host, _ = connect(chip)
    # Read address, ownership write and IMEM data commit after 3, 4 and 5 bytes.
    chip.imem[0][:3] = asm.assemble(f"DELAY {delay}\n{instruction}\nHALT")
    chip.control(1)
    c = chip.cores[0]
    c.faults.update((FAULT_DL, FAULT_STK))
    if command == "read":
        assert host.rd_imem(0) == [0]
    elif command == "csr":
        host.wr_csr(0, 1)
        assert c.own == 0
    else:
        host.load_imem(0, [0])
        assert chip.imem[0][0] == 0x1000 | delay
    assert c.done and c.fault_pc == 1 and c.faults == kept | {FAULT_LOAD}
    assert chip.irq_n == 0


@pytest.mark.parametrize("instruction", ["PIN_SET 0,1", "IRQ"])
def test_sticky_reset_beats_new_request(instruction):
    chip = GoldenModel()
    host, _ = connect(chip)
    chip.imem[0][:4] = asm.assemble(f"RET\nDELAY 95\n{instruction}\nHALT")
    chip.control(1)
    host.wr_ctrl(0x45)
    assert chip.status_bytes() == bytes([4, 4, 0, 0])
    assert chip.cores[0].fault_pc == chip.cores[0].pc == 0


@pytest.mark.parametrize("mask", [1, 2, 3])
def test_running_ownership_and_imem_interlocks(mask):
    chip = GoldenModel()
    host, _ = connect(chip)
    host.set_ownership(1, 2, 4, 8)
    for i in range(2):
        host.load_imem(i, [0x7000])
    host.wr_ctrl(mask)
    for addr in (0, 1):
        host.wr_csr(addr, 0xFFFF)
        assert host.rd_csr(addr) == (0x201, 0x804)[addr]
        assert [bool(c.faults) for c in chip.cores] == [bool(mask & 1), bool(mask & 2)]
        host.wr_ctrl(mask | 0x40)
    for i, c in enumerate(chip.cores):
        running = mask & (1 << i)
        assert host.rd_imem(i) == ([0] if running else [0x7000])
        assert c.faults == ({FAULT_LOAD} if running else set())


def test_debug_ignores_running_and_done_and_halt_resumes():
    chip = GoldenModel()
    host, _ = connect(chip)
    host.load_imem(0, asm.assemble("HALT\nMOVI R0,42\nHALT"))
    host.load_imem(1, asm.assemble("DELAY 4095"))
    host.control(run=3, step_mode=True)
    a, b = chip.cores
    assert chip.step_mode and a.tim == b.tim == 0
    host.debug_step(1)
    host.debug_step(1)
    assert (a.tim, a.pc, a.ex, a.done) == (2, 1, None, True)
    host.wr_ctrl(2)
    then = chip.cycle
    prior = b.tim
    host.debug_step(3)
    assert a.tim == 2 and a.done and b.tim - prior == chip.cycle - then
    host.control(run=1)
    assert a.done and a.pc == 3 and a.tim == 5 and a.regs[0] == 42
    host.control(reset=1)
    host.debug_step(1)
    assert chip.cores[0].tim == 1 and chip.cores[0].pc == 1 and not chip.cores[0].done


@pytest.mark.parametrize("cmd,width", [(0x10, 2), (0x11, 2), (0x20, 4)])
def test_raw_spi_bursts_never_wrap(cmd, width):
    chip = GoldenModel()
    host, _ = connect(chip)
    mem = chip.dmem if width == 4 else chip.imem[cmd & 1]
    mem[0] = 42
    word = bytes(range(1, width + 1))
    read_cmd = cmd + (1 if width == 4 else 2)
    for addr in (511, 512, 65535):
        prefix = addr.to_bytes(2, "big")
        host._transfer(cmd, prefix + word * 2)
        expected = word if addr == 511 else bytes(width)
        assert host._transfer(read_cmd, prefix, width * 2) == expected + bytes(width)
    assert mem[0] == 42 and mem[511] == int.from_bytes(word, "big")


def truncated_frame(port, prefix, extra_bits):
    port.value(0)
    data = bytes.fromhex(prefix)
    port.write_readinto(data, bytearray(len(data)))
    for bit in extra_bits:
        port.hold(bit << 1)
        port.hold(bit << 1 | 1)
    port.value(1)


@pytest.mark.parametrize("length", [0, 1, 7])
def test_truncated_spi_frames_commit_only_complete_units(length):
    chip = GoldenModel()
    host, port = connect(chip)
    bits = [1] * length
    for prefix in ("", "03", "04 02 00", "40", "FF 03 FF"):
        truncated_frame(port, prefix, bits)
        assert host.ping() == 0x5746
        assert host.rd_csr(2) == 0x1C00 and all(c.tim == 0 for c in chip.cores)
    truncated_frame(port, "10 00 00 ab cd 12", bits)
    truncated_frame(port, "20 00 00 de ad be ef 11 22 33", bits)
    truncated_frame(port, "30 05 01 02", bits)
    assert host.rd_imem(0, 0, 2) == [0xABCD, 0]
    assert host.rd_dmem(0, 2) == [0xDEADBEEF, 0]
    assert bytes(chip.cores[0].tx) == bytes([1, 2])
    chip.cores[1].rx.extend([0xAB, 0xCD])
    truncated_frame(port, "33 00 00", bits)
    assert host.pop_rx(1) == b"\xcd"
    assert chip.spi.miso == chip.spi.bits == 0


def test_wire_fifo_limits_snapshot_and_padding():
    chip = GoldenModel()
    host, port = connect(chip)
    host._transfer(0x30, bytes.fromhex("06 01 02 03 04 05 06"))
    host.push_tx(0, b"full")
    assert list(chip.cores[0].tx) == [1, 2, 3, 4]
    host._transfer(0x31, bytes.fromhex("01 55 aa"))
    assert list(chip.cores[1].tx) == [0x55]
    chip.cores[0].rx.append(0x11)
    port.value(0)
    port.write_readinto(b"\x32", bytearray(1))
    chip.cores[0].rx.append(0x22)
    data = bytearray(6)
    port.write_readinto(bytes(6), data)
    port.value(1)
    assert data == bytes.fromhex("01 11 00 00 00 00")
    assert host.pop_rx(0) == b"\x22"
    assert host._transfer(0x32, read=6) == bytes(6)


@pytest.mark.parametrize("write", [False, True])
def test_pin_level_dmem_collision_and_drain(monkeypatch, write):
    chip = GoldenModel()
    host, _ = connect(chip)
    # Read requests land at the end of the address, writes after all 32 data bits.
    collision = 3 + 6 * (56 if write else 24)
    for i, access in enumerate(("DM_ST_LO R1", "DM_LD_LO R1,1")):
        chip.imem[i][:3] = asm.assemble(f"DELAY {collision - 3}\n{access}\nHALT")
        chip.cores[i].ptr = 7
    a, b = chip.cores
    a.regs[1] = 0xC0DE
    chip.dmem[7] = 0xDEADBEEF
    chip.capture.mask = 1
    chip.control(0x23)
    start, tick = chip.cycle, chip.step
    trace = []

    def inject_edge(ui, uio):
        offset = chip.cycle + 1 - start - collision
        result = tick(ui, int(offset >= -2))
        if 0 <= offset <= 4:
            trace.append((chip.port, len(chip.capture.fifo), chip.dmem[7], b.ptr))
        return result

    monkeypatch.setattr(chip, "step", inject_edge)
    if write:
        host.wr_dmem(7, [0x12345678])
    else:
        assert host.rd_dmem(7) == [0xDEADBEEF]
    first = 0x12345678 if write else 0xDEADBEEF
    final = first & 0xFFFF0000 | 0xC0DE
    assert trace == [
        ("host", 1, first, 7),
        ("capture", 0, first, 7),
        (0, 0, final, 7),
        (1, 0, final, 7),
        (None, 0, final, 8),
    ]
    assert chip.dmem[0] == (collision - 1) << 16 | 1
    assert b.regs[1] == 0xC0DE and a.done and b.done


@pytest.mark.parametrize("write,length", [
    *((False, n) for n in (3, 4, 16, 512)),
    *((True, n) for n in (191, 192, 193, 512)),
])
def test_full_rate_capture_during_spi(monkeypatch, write, length):
    chip = GoldenModel()
    host, _ = connect(chip)
    chip.capture = Capture(1, 1, 1)
    chip.arm()
    start, tick = chip.cycle, chip.step
    collision = 3 + 6 * (56 if write else 24)
    grants = []

    def toggle(ui, uio):
        t = chip.cycle + 1 - start
        n = max(0, min(length, t - collision + 1))
        # Advance pad changes by two clocks to collide at the same SRAM edge.
        result = tick(ui, max(0, min(length, t - collision + 3)) & 255)
        if chip.port == "host":
            grants.append(t)
        if t == collision:
            assert chip.events == 8 and chip.capture.count == 1
            assert chip.capture.drain_addr == 0
        assert chip.capture.count == n
        return result

    monkeypatch.setattr(chip, "step", toggle)
    words = [0xA5390817, 0x913257E0, 0xFEEDCAFE]
    if write:
        host.wr_dmem(0, words)
    else:
        chip.dmem[509:] = [0xCAFE0081] * 3
        assert host.rd_dmem(509, 3) == [0xCAFE0081] * 3
    while chip.cycle < start + collision + length + 4:
        toggle(IDLE, 0)
    assert grants == [collision + i * 192 for i in range(3)]
    assert not chip.capture.fifo and chip.capture.drain_addr == length
    expected = [i & 255 for i in range(1, length + 1)]
    expected[0] |= (collision - 1) << 16
    if write:
        expected[:3] = words
    assert chip.dmem[:length] == expected


@pytest.mark.parametrize("control", [0, 1, 2, 3])
def test_queued_trace_control_and_coherence(control):
    chip = GoldenModel()
    cap = chip.capture = Capture(1, 1, 1)
    chip.arm()
    # Drive the arbiter directly to check each possible hit, including
    # the last address of a full trace, independently of SPI framing.
    cap.count = 512
    cap.armed = False
    cap.fifo.extend([11, 22, 33, 44])
    for addr, word in enumerate([11, 22, 33, 44], 508):
        chip.spi.request = addr, None
        chip._arbitrate_dmem()
        assert chip.spi.response == word
    chip.spi.request = 509, 0xA5A55A5A
    chip._arbitrate_dmem()
    assert cap.read(chip.dmem, 509) == chip.dmem[509] == 0xA5A55A5A
    chip.spi.request = None
    chip.cap_control = control
    chip._arbitrate_dmem()
    run(chip, 4)
    assert not cap.fifo and cap.armed == (control == 1)
    assert cap.count == cap.drain_addr == (0 if control == 1 else 512)
    assert chip.dmem[-4:] == ([0, 0xA5A55A5A, 0, 0] if control == 1
                               else [11, 0xA5A55A5A, 33, 44])


def test_crc_pre_edge_reads_and_core_zero_write_priority():
    chip = machine(
        "CRC_RST\nCRC_RD_HI R0\nCRC_FEED_BIT #1\nCRC_RST\nCRC_RST",
        "CRC_RD_LO R0\nCRC_FEED_BIT #0\nCRC_RD_LO R1\nCRC_FEED_BIT #0\nCRC_RST",
    )
    chip.crc = CRC(32, 7, 0x80000001)
    run(chip, 2)
    a, b = chip.cores
    assert b.regs[0] == 0 and chip.crc.state == 0x80000001
    run(chip, 1)
    assert a.regs[0] == 0x8000 and chip.crc.state == 5
    run(chip, 1)
    assert b.regs[1] == 5 and chip.crc.state == 13
    run(chip, 1)
    assert chip.crc.state == 0x80000001
    chip.write_csr(7, 4)
    run(chip, 1)
    assert chip.crc.state == 1 and chip.read_csr(6) == 0x8000
    chip = machine("CRC_FEED_BIT #1", "CRC_RST")
    chip.crc = CRC(8, 7, 0xAA)
    run(chip, 2)
    assert chip.crc.state == 7


@pytest.mark.parametrize("setter", [0, 1])
def test_set_beats_clear_and_both_waiters_wake(setter):
    programs = ["TRIG 2\nWAIT_EVT 2", "CLR_EVT 2\nWAIT_EVT 2"]
    chip = machine(programs[setter], programs[1 - setter])
    for c in chip.cores:
        c.flags = TO | C
    chip.events = 5
    run(chip, 2)
    assert chip.event_pulse == 4 and chip.events == 5
    run(chip, 1)
    assert chip.events == 1 and all(c.flags == C and c.ex_pc == 2 for c in chip.cores)


@pytest.mark.parametrize("sender", [0, 1])
@pytest.mark.parametrize("depth", [0, 1, 4])
def test_xput_xget_use_pre_edge_occupancy(sender, depth):
    programs = ["XPUT R0", "XGET R1"]
    chip = machine(programs[sender], programs[1 - sender])
    tx, rx = chip.cores[sender], chip.cores[1 - sender]
    tx.regs[0], rx.regs[1] = 0xBEEF, 0xDEAD
    tx.flags = rx.flags = TO | C | Z | N
    rx.xrx.extend(range(depth))
    run(chip, 2)
    assert rx.regs[1] == (0 if depth else 0xDEAD)
    assert rx.flags == TO | N | C | (0 if depth else Z)
    assert tx.flags == TO | N | Z | (C if depth == 4 else 0)
    assert list(rx.xrx) == list(range(1, depth)) + ([] if depth == 4 else [0xBEEF])


def test_stream_flags_empty_full_and_zero_extension():
    chip = machine("TX_POP R0\nTX_POP R0\nRX_PUSH R1\nRX_PUSH R1")
    c = chip.cores[0]
    c.regs[:2], c.flags = [0xFFFF, 0x12AB], TO | C | Z | N
    c.tx.append(0)
    c.rx.extend([1, 2, 3])
    run(chip, 2)
    assert c.flags == TO | C | N and c.regs[0] == 0
    c.regs[0] = 0xABCD
    run(chip, 1)
    assert c.flags == TO | C | Z | N and c.regs[0] == 0xABCD
    run(chip, 1)
    assert c.flags == TO | Z | N and list(c.rx) == [1, 2, 3, 0xAB]
    run(chip, 1)
    assert c.flags == TO | C | Z | N and list(c.rx) == [1, 2, 3, 0xAB]


@pytest.mark.parametrize("depth", [0, 4])
def test_host_tx_push_with_same_edge_core_pop(depth):
    chip = GoldenModel()
    host, _ = connect(chip)
    c = chip.cores[0]
    c.tx.extend(range(depth))
    c.regs[0] = 0xABCD
    chip.imem[0][:3] = asm.assemble("DELAY 144\nTX_POP R0\nHALT")
    chip.control(1)
    host.push_tx(0, b"*")
    assert list(c.tx) == ([1, 2, 3] if depth else [42])
    assert (c.regs[0], c.flag(Z)) == ((0, False) if depth else (0xABCD, True))


@pytest.mark.parametrize("depth", [1, 4])
def test_host_rx_pop_with_same_edge_core_push(depth):
    chip = GoldenModel()
    host, _ = connect(chip)
    c = chip.cores[0]
    c.rx.extend(range(depth))
    c.regs[0] = 0xABCD
    chip.imem[0][:3] = asm.assemble("DELAY 144\nRX_PUSH R0\nHALT")
    chip.control(1)
    assert host.pop_rx(0) == bytes(range(depth))
    assert c.flag(C) == (depth == 4)
    assert host.pop_rx(0) == (b"" if depth == 4 else b"\xcd")


def test_core_reset_cancels_step_and_clears_inflight_load():
    chip = machine("DM_LD_LO R0,1")
    chip.dmem[0] = 0xABCD
    run(chip, 2)
    assert chip.cores[0].memory_result == 0xABCD
    chip.control(0)
    chip.debug_step(1)
    chip.control(5)
    run(chip, 1)
    c = chip.cores[0]
    assert not c.run and c.ex is None and c.memory_result is None
    assert c.tim == c.pc == c.ptr == c.fault_pc == 0 and c.regs == [0] * 4
    assert chip.dmem[0] == 0xABCD


def test_capture_rearm_stop_and_packed_aux_inputs():
    chip = GoldenModel()
    chip.write_csr(2, 0x1C05)
    chip.write_csr(8, 0xFFF)
    chip.control(0x20)
    chip.step(0xFC, 0xA5)
    assert chip.pins == chip.bus == 0
    chip.step(0xFC, 0xA5)
    assert chip.pins == chip.bus == 0
    chip.step(0xFC, 0xA5)
    assert chip.pins == 0xFA5 and chip.bus == 0xF0A5
    assert chip.dmem[:2] == [0x20FA5, 0] and chip.events == 0
    chip.control(0x20)
    assert chip.read_csr(0x14) == 0x8000 and chip.capture.delta == 0
    chip.step(0xFC, 0)
    chip.step(0xFC, 0)
    chip.step(0xFC, 0)
    assert chip.dmem[:2] == [0x20F00, 0] and chip.capture.count == 1
    chip.imem[0][:4] = asm.assemble("CAP_CTL 3\nCAP_CTL 1\nCAP_CNT R0\nHALT")
    chip.control(1)
    chip.step(0xFC, 2)
    chip.step(0xFC, 3)
    assert chip.read_csr(0x14) == 1
    chip.step(0xFC, 4)
    assert chip.read_csr(0x14) == 0x8000 and chip.capture.previous == 0xF02
    chip.step(0xFC, 5)
    assert chip.dmem[0] == 0xF03 and chip.cores[0].regs[0] == 0
    assert chip.read_csr(0x14) == 0x8001


def test_capture_delta_saturates_and_trigger_wins_over_clear():
    chip = GoldenModel()
    chip.capture = Capture(1, 3, 3)
    chip.arm()
    run(chip, 65537, 2)
    assert chip.capture.delta == 0xFFFF and chip.capture.previous == 2
    assert chip.capture.count == chip.events == 0
    run(chip, 1, 3)
    chip.imem[0][:2] = asm.assemble("CLR_EVT 3\nWAIT_EVT 3")
    chip.control(1)
    run(chip, 1, 2)
    run(chip, 1, 3)
    assert chip.dmem[0] == 0xFFFF0003 and chip.capture.delta == 0
    assert chip.event_pulse == chip.events == 8
    run(chip, 1, 3)
    assert chip.event_pulse == chip.events == 0 and chip.cores[0].ex_pc == 2


@pytest.mark.parametrize("timeout", [1, 2, 63])
def test_bounded_evt_with_infinite_enabled(timeout):
    chip = machine(f"WAIT_EVT 0,{timeout}\nHALT")
    chip.write_csr(2, 0x1E00)
    c = chip.cores[0]
    run(chip, 16 * timeout)
    assert c.age == 16 * timeout - 1 and c.ex_pc == 0 and not c.flag(TO)
    run(chip, 1)
    assert c.age == 0 and c.ex_pc == 1 and c.flag(TO)


def test_unbounded_evt_cleared_over_spi(monkeypatch):
    chip = machine("WAIT_EVT 0\nBR TO,expired\nHALT\nexpired: IRQ\nHALT")
    host, _ = connect(chip)
    host.wr_csr(2, 0x1E00)
    c = chip.cores[0]
    run(chip, 4110)
    assert c.age == 4095 and c.ex_pc == 0 and not c.flag(TO)
    # Capture both sides of the actual WR_CSR commit in the wire transport.
    step, samples = chip.step, []

    def trace(ui, uio):
        result = step(ui, uio)
        samples.append((chip.allow_unbounded_evt, c.ex_pc, c.age, c.flag(TO), chip.irq_n))
        return result

    monkeypatch.setattr(chip, "step", trace)
    host.wr_csr(2, 0x1C0F)
    assert samples[193:196] == [
        (True, 0, 4095, False, 1),
        (False, 0, 4095, False, 1),
        (False, 1, 0, True, 1),
    ]
    assert samples[198][4] == 0 and chip.read_csr(2) == 0x1C00


def test_sys_cfg_run_gate_and_infinite_evt_via_csr():
    chip = machine("WAIT_EVT 1\nHALT")
    c = chip.cores[0]
    chip.write_csr(2, 0x300)
    run(chip, 2)
    assert c.tim == 0 and chip.sync1 == chip.sync2 == IDLE
    run(chip, 4100)
    assert c.ex_pc == 0 and not c.flag(TO)
    for _ in range(4):
        chip.step(4, 0)
    assert c.tim == 4102
    chip.events = 2
    run(chip, 2)
    assert chip.events == 2 and c.tim == 4102
    run(chip, 2)
    assert not chip.events and not c.flag(TO) and c.done


def test_100k_dual_core_model_invariants():
    """Seeded model stress only. RTL lockstep runs separately."""
    rng = random.Random(0x5746)
    seen = set()
    for _ in range(100):
        chip = GoldenModel()
        for image in chip.imem:
            for i in range(512):
                word = rng.getrandbits(16)
                # Keep random stalls short enough to reach many different PCs.
                if word >> 12 == 1:
                    word &= 0xF00F
                elif word >> 12 == 6:
                    word = word & 0xFFC0 | 1
                elif word >> 8 == 5:
                    word = word & 0xFF03 | 4
                image[i] = word
        chip.write_csr(0, rng.getrandbits(16))
        chip.write_csr(1, rng.getrandbits(16))
        chip.write_csr(2, 0x1C00 | rng.getrandbits(4))
        assert chip.read_csr(2) == 0x1C00
        for addr in range(3, 11):
            chip.write_csr(addr, rng.getrandbits(16))
        chip.control(0x23)
        for tick in range(1, 1001):
            a, b = chip.cores
            if a.done or b.done:
                chip.control(3)
            for c in chip.cores:
                if c.ex is not None:
                    seen.add(c.ex >> 12)
                    assert c.ex == chip.imem[c.index][c.ex_pc]
            uo, out, oe = chip.step(rng.getrandbits(8) | 4, rng.getrandbits(8))
            assert 0 <= uo <= 255 and not (oe | out) & ~(a.own | b.own)
            assert not a.own & b.own and not a.aux_own & b.aux_own
            assert 0 <= chip.events <= 15 and 0 <= chip.capture.count <= 512
            for c in chip.cores:
                assert 0 <= c.age <= 4095
                assert c.tim == tick and 0 <= c.pc < 512 and 0 <= c.ptr < 512
                assert len(c.stack) <= 4 and len(c.xrx) <= 4 and len(c.rx) <= 4
                assert 0 <= c.flags <= 15 and all(0 <= r <= 65535 for r in c.regs)
        assert all(0 <= word <= 0xFFFFFFFF for word in chip.dmem)
    assert seen == set(range(16))
