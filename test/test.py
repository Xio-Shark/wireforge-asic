# SPDX-License-Identifier: Apache-2.0
"""SPI pin-level integration tests. One GoldenModel step per rising edge."""

from random import Random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge

from tools.asm import assemble
from tools.golden import GoldenModel


def core_state(c, faults):
    regs = sum(value << (16 * i) for i, value in enumerate(c.regs))
    timers = c.tim << 40 | c.dt << 16 | c.dp
    pipeline = (
        c.pc << 55
        | c.ex_pc << 46
        | (c.ex is not None) << 45
        | (c.ex or 0) << 29
        | c.flags << 25
        | c.ptr << 16
        | len(c.stack) << 13
        | c.fault_pc << 4
        | faults
    )
    io = (
        len(c.tx) << 29
        | len(c.rx) << 26
        | len(c.xrx) << 23
        | c.out << 15
        | c.oe << 7
        | c.aux << 1
        | (c.memory_result is not None)
    )
    return c.age << 224 | regs << 160 | timers << 96 | pipeline << 32 | io


class Bench:
    def __init__(self, dut):
        self.dut = dut
        self.chip = GoldenModel()
        self.uio = 0
        self.ui = 0x0C
        self.cycles = 0
        self.probes = (
            [dut.monitor[i].state for i in range(2)] if hasattr(dut, "shared_state") else []
        )
        dut.ena.value = 1
        cocotb.start_soon(Clock(dut.clk, 20830, unit="ps").start(start_high=False))

    async def tick(self, ui=None, uio=None, reset=False):
        if uio is not None:
            self.uio = uio
        if ui is None:
            ui = self.ui
        dut, chip = self.dut, self.chip
        dut.rst_n.value = int(not reset)
        dut.ui_in.value = ui
        dut.uio_in.value = self.uio
        expect = chip.step(ui, self.uio, rst_n=not reset)
        if not self.cycles:
            await RisingEdge(dut.clk)
        await FallingEdge(dut.clk)
        self.cycles += 1
        actual = (int(dut.uo_out.value), int(dut.uio_out.value), int(dut.uio_oe.value))
        assert actual == expect, (self.cycles, ui, self.uio, actual, expect)
        if self.probes:
            status = int.from_bytes(chip.status_bytes(), "big")
            cap = chip.capture
            shared = (
                chip.uio_sync1 << 153
                | chip.uio_sync2 << 145
                | cap.drain_addr << 135
                | cap.previous << 123
                | chip.sync1 << 115
                | chip.sync2 << 107
                | chip.pins << 95
                | status << 63
                | chip.crc.state << 31
                | cap.count << 21
                | cap.delta << 5
                | cap.armed << 4
                | chip.events
            )
            assert int(dut.shared_state.value) == shared, (
                self.cycles,
                hex(shared),
                dut.shared_state.value,
            )
            if cap.fifo or reset:
                queue = int(dut.cap_queue.value)
                if reset:
                    assert queue == 0
                for addr, word in enumerate(cap.fifo, cap.drain_addr):
                    slot = addr & 3
                    assert (queue >> (70 + slot)) & 1 == (word is None)
                    if word is not None:
                        entry = (queue >> (14 * slot)) & 0x3FFF
                        high = (queue >> 56) & 0x3FFF if addr == cap.drain_addr else 0
                        assert high << 18 | (entry >> 12) << 16 | (entry & 0xFFF) == word
            for i, probe in enumerate(self.probes):
                expected = core_state(chip.cores[i], (status >> (8 + i * 4)) & 15)
                observed = int(probe.value)
                assert observed == expected, (
                    f"cycle {self.cycles}, core {i} ex_pc={chip.cores[i].ex_pc}, "
                    f"got {observed:059x}, want {expected:059x}, xor {observed ^ expected:x}"
                )
        return actual[0] & 1

    async def reset(self):
        for _ in range(4):
            await self.tick(reset=True)
            assert (
                int(self.dut.uo_out.value),
                int(self.dut.uio_out.value),
                int(self.dut.uio_oe.value),
            ) == (2, 0, 0)
        await self.idle(3)

    async def idle(self, n):
        for _ in range(n):
            await self.tick()

    async def spi(self, data, *, changes=None, truncate=0, gap=6):
        """Mode 0, MSB first at clk/6. Sample MISO just before raising SCLK."""
        # changes uses synchronized capture times. Drive pads two clocks earlier.
        changes = {t - 2: pins for t, pins in (changes or {}).items()}
        result = bytearray(len(data))
        base = self.ui & 0xF8
        for k in range(8 * len(data) - truncate):
            i, bit = divmod(k, 8)
            mosi = ((data[i] >> (7 - bit)) & 1) << 1
            for phase in range(6):
                miso = await self.tick(base | mosi | (phase >= 3), changes.get(6 * k + phase))
                if phase == 2:
                    result[i] = result[i] << 1 | miso
        # Deselect with the final fall. The next speculative word may be unwritten.
        for j in range(gap):
            await self.tick(base | 4, changes.get(6 * (8 * len(data) - truncate) + j))
        return bytes(result[1:])

    async def ctrl(self, value):
        await self.spi([3, value])

    async def write(self, addr, value):
        await self.spi([4, addr, value >> 8, value & 255])

    async def read(self, addr):
        return int.from_bytes((await self.spi([5, addr, 0, 0]))[1:], "big")

    async def status(self):
        return await self.spi([2, 0, 0, 0, 0])

    async def load(self, bank, words, addr=0, verify=True):
        size = 4 if bank == 2 else 2
        payload = b"".join(w.to_bytes(size, "big") for w in words)
        cmd = (0x10, 0x11, 0x20)[bank]
        await self.spi(bytes([cmd, addr >> 8, addr & 255]) + payload)
        if verify:
            assert await self.fetch(bank, addr, len(words)) == list(words)

    async def fetch(self, bank, addr, count, **kwargs):
        size = 4 if bank == 2 else 2
        cmd = (0x12, 0x13, 0x21)[bank]
        frame = bytes([cmd, addr >> 8, addr & 255]) + bytes(count * size)
        payload = (await self.spi(frame, **kwargs))[2:]
        return [int.from_bytes(payload[i : i + size], "big") for i in range(0, len(payload), size)]

    def report(self):
        self.dut._log.info("%d rising edges matched the model", self.cycles)


@cocotb.test()
async def selected_during_reset(dut):
    b = Bench(dut)
    # Keep CS_N asserted through reset, then send PING without a deselect gap.
    for ui in (0, 3, 1, 0):
        await b.tick(ui=ui, uio=255, reset=True)
    assert await b.spi([1, 0, 0], gap=1) == b"WF"
    # A one-clock CS glitch must not re-arm the parser for a stray write.
    await b.write(0, 0xFF)
    assert await b.read(0) == 0
    assert await b.status() == bytes([4, 4, 0, 0])
    b.report()


@cocotb.test()
async def host_and_memories(dut):
    b = Bench(dut)
    await b.reset()
    assert await b.spi([1, 0, 0, 0]) == b"WF\0"
    assert await b.status() == bytes([4, 4, 0, 0])
    for addr in [*range(0x16), 0xFF]:
        assert await b.read(addr) == {2: 0x1C00, 7: 7}.get(addr, 0)
        value = 0xFFFF - 0x101 * addr
        await b.write(addr, value)
        if addr == 0:
            expected = 0x00FF
        elif addr == 1:
            expected = 0x003E
        elif addr == 2:
            expected = value & 0x1F00
        elif addr == 7:
            expected = value & 0x11F
        else:
            expected = value if 3 <= addr <= 10 else 0
        assert await b.read(addr) == expected, addr

    for bank in range(3):
        words = [0xA501 ^ bank, 0x5A7E, 0xFFFF]
        if bank == 2:
            words = [0xA501FFFF, 0x80005A7E, 0x1DB7C418]
        await b.load(bank, words)
        await b.load(bank, words, 510, verify=False)
        assert await b.fetch(bank, 510, 3) == words[:2] + [0]
        assert await b.fetch(bank, 0xFFFF, 2) == [0, 0]
        assert await b.fetch(bank, 0, 1) == words[:1]
    await b.spi([0x10, 0, 0, 0x70, 0, 0x12, 0x34], truncate=1)
    assert await b.fetch(0, 0, 2) == [0x7000, 0x5A7E]
    await b.reset()
    assert await b.fetch(2, 0, 1) == [0xA501FFFF]
    await b.load(1, [0x7000])
    await b.ctrl(3)
    await b.load(0, [0x0100], verify=False)
    assert await b.status() == bytes([0x25, 5, 8, 8])
    assert await b.fetch(1, 0, 1) == [0]
    assert await b.status() == bytes([0x25, 0x25, 0x88, 8])
    await b.ctrl(0x43)
    await b.write(0, 0xFF)
    assert await b.read(0) == 0
    assert await b.status() == bytes([0x25, 0x25, 0x88, 8])
    await b.ctrl(0x4F)  # reset wins over run
    assert await b.status() == bytes([4, 4, 0, 0])
    assert await b.fetch(0, 0, 1) == [0x7000]
    b.report()


@cocotb.test()
async def dual_core_and_trace(dut):
    b = Bench(dut)
    await b.reset()
    await b.write(0, 0xFF0F)
    await b.write(1, 0x3F07)
    assert await b.read(0) == 0xF00F
    assert await b.read(1) == 0x3807
    for addr, value in enumerate(
        [0x1C05, 0x1DB7, 0x04C1, 0xFFFF, 0xFFFF, 0x11F, 0x0FFF, 0x0101, 0x0101], start=2
    ):
        await b.write(addr, value)
    await b.load(2, [0xCCDD1122, 0x76543210], 128)
    await b.load(
        0,
        assemble(
            """
        MOVI R0, 0x155
        CRC_RST
        CRC_FEED_BIT R0
        CRC_RD_HI R3
        MOVI R1, 128
        DM_ADDR R1
        DM_ST_LO R0
        NOP
        DM_LD_HI R2
        XPUT R2
        WAIT_EVT 1, 3
        XGET R3
        TRIG 0
        RX_PUSH R3
        MOVI R1, 9
        DL_SET_P R1
        DL_SYNC
        SHOUT_LSB R0, 0
        WAIT_DL
        SHOUT_MSB R0, 1
        WAIT_DL
        SHOUT_DIFF R0, 2
        WAIT_DL
        CAP_CTL 1
        WAIT_EVT 3, 8
        PIN_RD_BUS R1
        AUX_WR R1
        PIN_SET 0, 3
        DELAY 7
        CAP_CTL 2
        CAP_CNT R3
        RX_PUSH R3
        IRQ
        HALT
    """
        ),
    )
    await b.load(
        1,
        assemble(
            """
        MOVI R0, 0xAB
        CRC_FEED_BIT #1
        CRC_FEED_BIT #0
        CRC_RD_LO R3
        MOVI R1, 128
        DM_ADDR R1
        DM_ST_HI R0, 1
        DM_ADDR R1
        DM_LD_LO R2, 1
        XPUT R2
        TRIG 1
        WAIT_EVT 0, 3
        XGET R3
        RX_PUSH R3
        ADD R3, R0
        SHOUT_LSB R3, 4
        SHOUT_MSB R3, 5, 0, 1
        WAIT_EVT 3, 8
        PIN_SET 7, 1
        SHIN_LSB R3, 8
        SHIN_MSB R3, 1
        AUX_SET 0x38, 1
        HALT
    """
        ),
    )
    await b.ctrl(3)
    await b.idle(50)
    assert b.chip.capture.armed
    # Even with 0x1C05 written, AUX and UIO reach capture together at k+2.
    await b.tick(ui=0x3C, uio=1)
    await b.tick(ui=0x3C, uio=2)
    assert b.chip.events == b.chip.capture.count == 0
    await b.tick(ui=0x3C, uio=2)
    assert b.chip.events == 8
    await b.tick(ui=0x3C, uio=0)
    assert b.chip.events == 0
    await b.idle(20)
    assert await b.status() == bytes([14, 14, 0, 12])
    assert await b.read(0x14) == 4
    assert await b.fetch(2, 128, 2) == [0x00AB0155, 0x76543210]
    trace = await b.fetch(2, 0, 4)
    assert trace[0] & 0xFFFF == 0x301 and trace[0] >> 16 > 0
    assert trace[1:] == [0x302, 0x10300, 0]
    assert await b.spi([0x32, 0, 0, 0, 0]) == bytes([2, 0x55, 4, 0])
    assert await b.spi([0x33, 0, 0, 0]) == bytes([1, 0xAB, 0])
    await b.write(2, 0)
    assert await b.status() == bytes([6, 6, 0, 4])
    await b.ctrl(0x40)
    assert await b.status() == bytes([6, 6, 0, 0])
    b.report()


@cocotb.test()
async def step_pause_fifos_and_resume(dut):
    b = Bench(dut)
    await b.reset()
    await b.write(0, 0xFF)
    await b.load(2, [0x89ABCAFE, 0xDEADBEEF])
    await b.load(
        0,
        assemble(
            """
        DM_LD_LO R0, 1
        PIN_WR_BUS R0
        HALT
        MOVI R0, 4
        loop: TX_POP R1
        RX_PUSH R1
        XPUT R1
        DJNZ R0, loop
        XPUT R0
        RX_PUSH R0
        TX_POP R1
        HALT
    """
        ),
    )
    await b.ctrl(0x13)
    for _ in range(2):
        await b.spi([0x40, 1])
    assert await b.read(0x10) == 1
    # Neither a host IMEM read nor another DMEM access may destroy a paused load.
    assert await b.fetch(0, 2, 1) == [0x100]
    assert await b.fetch(2, 1, 1) == [0xDEADBEEF]
    await b.spi([0x40, 1])
    await b.spi([0x40, 1])
    assert b.chip.outputs()[1:] == (0xFE, 0xCA)
    await b.ctrl(1)
    await b.spi([0x40, 1])
    assert await b.read(0x10) == 3
    assert await b.status() == bytes([6, 4, 0, 0])
    await b.spi([0x30, 6, 0x77, 0xA2, 0x13, 0xCE, 5, 6, 7])
    await b.ctrl(1)
    await b.idle(40)
    assert await b.status() == bytes([14, 20, 0, 8])
    await b.spi([0x32, 0, 0], truncate=2)
    assert await b.spi([0x32] + [0] * 6) == bytes([4, 0x77, 0xA2, 0x13, 0xCE, 0])
    assert await b.spi([0x32, 0, 0]) == bytes(2)
    await b.ctrl(0x0C)
    assert await b.status() == bytes([4, 4, 0, 0])
    assert await b.read(0) == 0xFF
    b.report()


def transitions(first, n):
    # UIO0 toggles every cycle. The other bits distinguish adjacent FIFO slots.
    return {first + i: (i + 1) & 255 for i in range(n)}


async def check_capture_bursts(b):
    for write, lengths in ((False, (3, 4, 16, 512)), (True, (191, 192, 193, 512))):
        for n in lengths:
            b.uio = 0
            await b.reset()
            await b.write(8, 1)
            words = [0xA5390817, 0x913257E0] if write else [0xCAFE0081] * 3
            if write and n == 512:
                words.append(0x3CC301AB)
            # With 512 events the trace spans the entire SRAM. Write behind
            # the capture cursor so later samples cannot overwrite the test data.
            addr = 0 if write and n == 512 else 512 - len(words)
            first = (334 if n == 512 else 335) if write else 143
            await b.load(2, [0] * len(words) if write else words, addr, verify=False)
            await b.ctrl(0x20)
            changes = transitions(first, n)
            if write:
                frame = bytes([0x20, addr >> 8, addr & 255])
                frame += b"".join(w.to_bytes(4, "big") for w in words)
                await b.spi(frame, changes=changes)
                for t in range(len(frame) * 48 + 6 + 2, first + n):
                    await b.tick(uio=changes[t])
                assert await b.fetch(2, addr, len(words)) == words
            else:
                assert await b.fetch(2, addr, 3, changes=changes) == words
            assert await b.read(0x14) == (0x4200 if n == 512 else 0x8000 | n)
            expected = list(changes.values())
            expected[0] |= (first + 6) << 16
            if addr == 0:
                expected[:3] = words
            assert await b.fetch(2, 0, n) == expected
            b.dut._log.info("Capture %d consecutive edges + %s burst passed", n, "WR" if write else "RD")


async def check_capture_ordering(b):
    b.uio = 0
    await b.reset()
    await b.write(8, 1)
    await b.load(2, [0xDEADBEAF], 449, verify=False)
    await b.ctrl(0x20)
    # Three header-only reads, then read queued word 449 on the fourth
    # request. The FIFO stays full for 62 simultaneous pops and pushes.
    for k in range(3):
        await b.spi([0x21, 1, 255], changes=transitions(143 - 150 * k, 512))
    assert await b.fetch(2, 449, 1, changes=transitions(143 - 450, 512)) == [194]
    assert await b.read(0x14) == 0x4200
    assert await b.fetch(2, 0, 512) == [149 << 16 | 1] + [i & 255 for i in range(2, 513)]

    # Four outstanding entries, three quiet clocks, then one new edge
    # on the last pop. Its timestamp must survive the slot wrap.
    b.uio = 0
    await b.ctrl(0x20)
    for k in range(4):
        changes = transitions(143 - 150 * k, 451)
        if k == 3:
            changes[147] = 196
        await b.spi([0x21, 1, 255], changes=changes)
    assert await b.read(0x14) == 0x8000 | 452
    assert await b.fetch(2, 449, 3) == [194, 195, 3 << 16 | 196]

    # Host write at the head of a live trace. At frame-relative
    # clock 335 address 341 is queued and 342 is arriving.
    for addr in (341, 342):
        b.uio = 0
        await b.ctrl(0x20)
        await b.spi([0x21, 1, 255], changes=transitions(143, 344))
        await b.spi([0x20, 1, addr & 255, 0xA5, 0x39, 8, 0x17],
                    changes=transitions(-7, 344))
        assert await b.read(0x14) == 0x8000 | 344
        expected = [86, 87, 88]
        expected[addr - 341] = 0xA5390817
        assert await b.fetch(2, 341, 3) == expected

    # WR_CTRL commits 102 cycles after the header-only read. Cancel
    # queued word 101 on that very edge, without erasing older SRAM data.
    b.uio = 0
    await b.load(2, [0xDEADBEEF], 101, verify=False)
    await b.ctrl(0x20)
    await b.spi([0x21, 1, 255], changes=transitions(143, 103))
    await b.spi([3, 0x20], changes=transitions(-7, 103))
    assert await b.read(0x14) == 0x8000
    assert await b.fetch(2, 100, 2) == [101, 0xDEADBEEF]

    # Match during a host read. WAIT_EVT wakes on the following cycle
    # and the core drives a one-clock pulse, even with a busy queue.
    b.uio = 0
    await b.reset()
    await b.write(0, 2)
    await b.write(8, 1)
    await b.write(9, 1)
    await b.write(10, 1)
    await b.load(0, assemble("WAIT_EVT 3\nPIN_SET 1,1\nPIN_SET 1,0\nHALT"), verify=False)
    await b.ctrl(0x21)
    await b.spi([0x21, 1, 255], changes={143: 1, 144: 0, 145: 1, 146: 0})
    assert b.chip.cores[0].done and b.chip.cores[0].tim == 154
    assert await b.fetch(2, 0, 4) == [149 << 16 | 1, 0, 1, 0]

    # Execute CAP_CTL one cycle after a collision. STOP must drain even
    # for the following core load. RE-ARM must cancel before retirement.
    for control in (2, 1):
        b.uio = 0
        await b.reset()
        await b.write(8, 1)
        await b.load(2, [0x55], verify=False)
        code = assemble(f"DELAY 148\nCAP_CTL {control}\nDM_LD_LO R0\nRX_PUSH R0\nHALT")
        await b.load(0, code, verify=False)
        await b.ctrl(0x21)
        assert await b.fetch(2, 0, 1, changes={143: 1, 144: 0}) == [0x55]
        word = (149 << 16 | 1) if control == 2 else 0x55
        assert await b.read(0x14) == (1 if control == 2 else 0x8000)
        assert await b.spi([0x32, 0, 0]) == bytes([1, word & 255])
        assert await b.fetch(2, 0, 1) == [word]
        if control == 1:
            await b.tick(uio=1)
            assert await b.read(0x14) == 0x8001
            assert (await b.fetch(2, 0, 1))[0] & 0xFFFF == 1


@cocotb.test()
async def arbitration_and_rearm(dut):
    b = Bench(dut)
    await b.reset()
    await b.load(2, [0xCAFE0081, 0x0167FFEE], 510)
    await b.write(8, 1)
    await b.ctrl(0x20)
    # Collision at edge 143 (zero-based), the last address bit after synchronization.
    assert await b.fetch(2, 510, 1, changes={143: 1, 144: 0, 145: 1}) == [0xCAFE0081]
    assert await b.read(0x14) == 0x8003
    assert await b.fetch(2, 0, 3) == [149 << 16 | 1, 0, 1]
    # The old four-edge failure lost the first bit. Check it independently.
    assert await b.fetch(2, 510, 1, changes={143: 0, 144: 1, 145: 0, 146: 1}) == [0xCAFE0081]
    await b.ctrl(0x20)
    assert await b.read(0x14) == 0x8000
    # Capture across CS deassertion. A complete write must survive.
    await b.spi([0x20, 1, 255, 0x91, 0x32, 0x57, 0xE0], changes={335: 0, 336: 1, 337: 0, 338: 1})
    assert await b.fetch(2, 511, 1) == [0x913257E0]
    assert await b.fetch(2, 0, 4) == [539 << 16, 1, 0, 1]
    # No trigger mask means even an exact value match must not set EVT3.
    for i in range(508):
        await b.tick(uio=i & 1)
    assert await b.read(0x14) == 0x4200
    assert await b.status() == bytes([4, 4, 0, 2])
    assert await b.fetch(2, 511, 1) == [1]
    await b.ctrl(0x20)
    await b.idle(65537)
    # Force even the saturated timestamp through the write queue.
    await b.spi([0x21, 1, 255], changes={143: 0})
    assert await b.fetch(2, 0, 1) == [0xFFFF0000]
    await check_capture_bursts(b)
    await check_capture_ordering(b)
    b.report()


@cocotb.test()
async def alu_pins_waits_and_faults(dut):
    b = Bench(dut)
    await b.reset()
    await b.write(0, 0x003F)
    await b.write(1, 0x001F)
    await b.write(2, 0x1D00)
    b.ui = 4
    code = assemble(
        """
        MOVI R0, 0x7F
        MOVI R0, 0x1FF, 1
        MOVI R1, 1
        MOV R2, R0
        ADD R2, R1
        SUB R2, R1
        CMP R2, R0
        SHL R2, 0
        SHR R2, 0
        SHL R2, 15
        BITT R2, 15
        SHR R2, 15
        SUBI R2, 2
        ADDI R2, 1
        AND R2, R0
        OR R2, R1
        XOR R2, R0
        ANDI R2, 15
        ORI R2, 1
        NOT R2
        BSWAP R2
        BSWAP R2, 1
        AUX_WR R2
        PIN_MASK_OUT R0, 0x3F
        PIN_MASK_OE R1, 0x3F
        PIN_SET 3, 1
        PIN_SET 3, 2
        PIN_GET R2, 11
        SHOUT_DIFF R0, 2
        SHOUT_DIFF R0, 2, 1
        SHOUT_DIFF R0, 2, 0, 1
        SHOUT_DIFF R0, 2, 1, 1
        SHIN_DIFF R0, 2
        SHIN_DIFF R0, 2
        SHIN_DIFF R0, 2
        SHIN_DIFF R0, 2
        SHOUT_LSB R1, 7, 0, 1
        PIN_SET 7, 2
        PIN_SET 7, 3
        WAIT_PIN HIGH, 0, 1
        BR TO, hit
        HALT
    hit: WAIT_PIN LOW, 0
        WAIT_EVT 2, 1
        TRIG 2
        WAIT_EVT 2
        WAIT_PIN RISING, 1, 1
        WAIT_PIN FALLING, 1, 1
        DELAY 0
        TIM_RD R0
        TIM_RD R1, 1
        WAIT_DL
        WAIT_DL
        RET
        CALL nest
        HALT
    nest: CALL nest
        .word 0x4FF0
        .word 0x50F1
        .word 0x6FC0
        .word 0xD0F0
        .word 0x0F00
        HALT
    """
    )
    await b.load(0, code, verify=False)
    await b.ctrl(1)
    assert b.chip.cores[0].tim == 0
    b.ui = 0x8C
    first_sample = code.index(0x4025) - 2
    diff_flags = []
    for _ in range(160):
        c = b.chip.cores[0]
        if c.done:
            break
        insn = c.ex
        index = c.ex_pc - first_sample
        if 0 <= index < 4:
            await b.tick(uio=index << 2)
        else:
            await b.tick(uio=2 if insn == 0x6841 else 0)
        if insn == 0x4025:
            diff_flags.append(c.flags & 7)
    assert diff_flags == [2, 4, 0, 7]
    assert c.done and c.flags < 8 and len(c.stack) == 4
    assert await b.status() == bytes([0x26, 4, 7, 8])
    assert await b.read(0x12) == len(code) - 7
    assert await b.read(0x10) == len(code)

    # WR_CTRL commits 6 idle + 2*48 clocks after RUN. Fetch takes one
    # clock and DELAY 99 takes 100, placing EX on that exact edge.
    for instruction, faults, sys_stat in (
        ("PIN_SET 0,1", 1, 8),
        ("RET", 2, 8),
        ("WAIT_DL", 4, 8),
        ("IRQ", 0, 12),
    ):
        await b.reset()
        await b.load(0, assemble(f"DELAY 99\n{instruction}\nHALT"), verify=False)
        await b.ctrl(1)
        await b.ctrl(0x41)
        assert await b.status() == bytes([0x26 if faults else 6, 4, faults, sys_stat])
        assert await b.read(0x12) == (1 if faults else 0)
        await b.ctrl(0x40)
        assert await b.status() == bytes([6, 4, 0, 0])
        assert await b.read(0x12) == (1 if faults else 0)

    # Re-raise STK while clearing old OWN, STK and software IRQ together.
    await b.reset()
    await b.load(0, assemble("PIN_SET 0,1\nRET\nIRQ\nDELAY 96\nRET\nHALT"), verify=False)
    await b.ctrl(1)
    await b.ctrl(0x41)
    assert await b.status() == bytes([0x26, 4, 2, 8])
    assert await b.read(0x12) == 4

    # The blocked ownership write commits on clock 198. STK and DL
    # predate the clear, while LOAD must be recorded at the clearing PC.
    for instruction, faults in (("CLR_FAULT", 8), ("DL_SYNC", 10)):
        await b.reset()
        code = assemble(f"RET\nWAIT_DL\nDELAY 193\n{instruction}\nHALT")
        await b.load(0, code, verify=False)
        await b.ctrl(1)
        await b.write(0, 1)
        assert await b.status() == bytes([0x26, 4, faults, 8])
        assert await b.read(0x12) == 3
        assert await b.read(0) == 0

    # Reset core 0 with a nonzero old fault PC and a new request in EX.
    # Only a simultaneous IRQ from the other core may survive the clear.
    for instruction, peer in (("PIN_SET 0,1", False), ("IRQ", False), ("IRQ", True)):
        await b.reset()
        code = assemble(f"NOP\nRET\nDELAY 97\n{instruction}\nHALT")
        await b.load(0, code, verify=False)
        if peer:
            await b.load(1, assemble("DELAY 99\nIRQ\nHALT"), verify=False)
        run = 3 if peer else 1
        await b.ctrl(run)
        await b.ctrl(0x44 | run)
        assert await b.status() == bytes([4, 6 if peer else 4, 0, 12 if peer else 0])
        assert await b.read(0x12) == await b.read(0x10) == 0
    b.report()


@cocotb.test()
async def unbounded_evt_csr_timeout(dut):
    b = Bench(dut)
    await b.reset()
    await b.write(0, 1)
    await b.write(2, 0x1E0F)
    assert await b.read(2) == 0x1E00
    await b.load(0, assemble("""
        WAIT_EVT 0
        BR TO, expired
        HALT
    expired:
        PIN_SET 0, 1
        PIN_SET 0, 0
        HALT
    """))
    await b.ctrl(1)
    await b.idle(4110)
    c = b.chip.cores[0]
    assert (c.ex_pc, c.age, c.flags) == (0, 4095, 0)
    # The last synchronized SCLK rise commits WR_CSR. Check from that edge.
    await b.spi([4, 2, 0x1C, 0], gap=0)
    commit = b.cycles
    assert b.chip.sys_cfg == 0x1C00 and (c.ex_pc, c.age, c.flags) == (0, 4095, 0)
    await b.tick()
    assert (c.ex_pc, c.age, c.flags) == (1, 0, 8)
    # Taken branch and refill put a one-clock pulse at commit + 4.
    for expected in (0, 0, 1, 0, 0):
        await b.tick()
        assert int(dut.uio_out.value) == expected
    assert b.cycles == commit + 6 and c.done
    assert await b.status() == bytes([6, 4, 0, 0])
    b.report()


@cocotb.test()
async def timeouts_events_and_crc(dut):
    b = Bench(dut)
    await b.reset()
    await b.load(
        0,
        assemble(
            """
        WAIT_PIN HIGH, 3
        WAIT_PIN LOW, 3
        WAIT_EVT 1
        WAIT_EVT 2
        HALT
    """
        ),
        verify=False,
    )
    await b.load(
        1,
        assemble(
            """
        DELAY 4095
        DELAY 4095
        TRIG 2
        HALT
    """
        ),
        verify=False,
    )
    await b.ctrl(3)
    c = b.chip.cores[0]
    await b.idle(4096 - c.tim)
    assert c.ex_pc == 0 and c.flags == 0
    await b.tick()
    assert c.ex_pc == 1 and c.flags == 8
    await b.tick()
    assert c.ex_pc == 2 and c.flags == 0
    await b.idle(4096)
    assert c.ex_pc == 3 and c.flags == 8
    await b.idle(2)
    assert await b.status() == bytes([6, 6, 0, 0])
    assert b.chip.cores[0].flags == 0
    await b.ctrl(0x0C)
    await b.write(2, 0x1E00)
    await b.load(
        0,
        assemble(
            """
        WAIT_EVT 0
        CLR_EVT 1
        WAIT_EVT 1
        HALT
    """
        ),
        verify=False,
    )
    await b.load(
        1,
        assemble(
            """
        TRIG 0
        WAIT_EVT 0
        TRIG 1
        WAIT_EVT 1
        HALT
    """
        ),
        verify=False,
    )
    await b.ctrl(1)
    await b.idle(4100)
    assert await b.read(0x10) == 1
    await b.ctrl(3)
    assert await b.status() == bytes([6, 6, 0, 0])
    await b.ctrl(0x0C)

    # The seed and polynomial retain bits above the configured width.
    for addr, val in enumerate([0x1021, 0xEDAB, 0xD329, 0x83F0], 3):
        await b.write(addr, val)
    await b.load(
        0,
        assemble(
            """
        CRC_RST
        CRC_FEED_BIT #1
        CRC_FEED_BIT #0
        CRC_FEED_BIT #1
        CRC_RD_LO R0
        CRC_RD_HI R1
        HALT
    """
        ),
        verify=False,
    )
    await b.load(
        1,
        assemble(
            """
        CRC_RD_HI R0
        CRC_RST
        CRC_RD_LO R1
        CRC_FEED_BIT #0
        HALT
    """
        ),
        verify=False,
    )
    for width in (1, 5, 8, 15, 16, 31, 32):
        for reflected in (0, 1):
            await b.write(7, (reflected << 8) | (width - 1))
            await b.ctrl(3)
            await b.idle(4)
            c = b.chip.cores[0]
            assert c.done and c.regs[0] | c.regs[1] << 16 == b.chip.crc.state
            assert b.chip.crc.state < 1 << width
            await b.ctrl(0x0C)
    b.report()


@cocotb.test()
async def concurrent_traffic(dut):
    """Pause at arbitrary EX phases while all four DMEM clients contend."""
    b = Bench(dut)
    rng = Random(0x5746)
    await b.reset()
    for addr, value in [
        (0, 0xF00F),
        (1, 0x3807),
        (2, 0x1D06),
        (8, 0x0080),
        (9, 0x0080),
        (10, 0x0080),
    ]:
        await b.write(addr, value)
    await b.load(2, [0x24681357, 0xDEADFADE], 510)
    for i in (0, 1):
        image = assemble(
            f"""
            MOVI R0, 510
            DM_ADDR R0
            MOVI R3, 13
            DL_SET_P R3
            DL_SYNC
        loop:
            DM_LD_{'LO' if i else 'HI'} R1
            PIN_RD_BUS R0
            ADD R1, R0
            DM_ST_{'HI' if i else 'LO'} R1
            XPUT R1
            BR XRX_VALID, got
            JMP send
        got:
            XGET R2
            XOR R1, R2
        send:
            BR TX_VALID, host
            JMP drive
        host:
            TX_POP R1
        drive:
            CALL bitout
            BR RX_NOT_FULL, enqueue
            JMP pace
        enqueue:
            RX_PUSH R1
        pace:
            WAIT_DL
            CLR_EVT 3
            JMP loop
        bitout:
            AUX_WR R1
            SHOUT_LSB R1, {4*i}
            RET
        """
        )
        await b.load(i, image, verify=False)
    await b.ctrl(0x23)
    for turn in range(8):
        for _ in range(192):
            await b.tick(ui=rng.randrange(32) << 3 | 4, uio=rng.randrange(256))
        await b.spi([0x30 + turn % 2, 3, 0xA3, 0x09, 0xE7])
        await b.spi([0x32 + turn % 2, 0, 0, 0, 0, 0])
        await b.fetch(2, 510, 1, changes={143: 0x80 ^ b.uio})
        await b.load(2, [rng.getrandbits(32)], 510, verify=False)
        await b.status()
    await b.ctrl(0)
    assert b.chip.capture.count == 512
    assert all(c.tim > 10000 for c in b.chip.cores)
    assert await b.fetch(2, 510, 2) == b.chip.dmem[510:]
    b.report()
