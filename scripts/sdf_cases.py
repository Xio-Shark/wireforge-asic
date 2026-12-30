"""Post-route transactions. Drive and observe only public TT ports."""
import json
from pathlib import Path

import cocotb
from cocotb.triggers import FallingEdge, Timer

from test_protocols import (Pins, SpiPeer, bits, check_uart, crc8, image, slave_byte,
                            uart, unpack, waveform)

PERIOD = 20833
PHASES = (0, 5208, 10416, 15625)
FLIGHT = 2000
SKEW = 370


class Timed(Pins):
    def __init__(self, dut):
        self.dut, self.cycles = dut, 0
        self.ui, self.uio = 12, 0
        dut.ena.value = 1
        self.phase = None
        self.last = None
        self.edges = 0

    async def tick(self, ui=None, uio=None, reset=False):
        if uio is not None:
            self.uio = uio
        d = self.dut
        d.rst_n.value = int(not reset)
        d.ui_in.value = self.ui if ui is None else ui
        if self.last != self.uio:
            if self.phase is not None:
                # Enter at a falling edge. Delay only actual changes. Offset
                # from rising clock = source phase + board flight time.
                delay = (10417 + self.phase + FLIGHT) % PERIOD
                await Timer(delay, unit="ps")
                d.uio_in.value = (self.last & ~1) | (self.uio & 1)
                await Timer(SKEW, unit="ps")
                self.edges += 1
            d.uio_in.value = self.uio
            self.last = self.uio
        await FallingEdge(d.clk)
        self.cycles += 1
        self.uo, self.out, self.oe = (int(s.value) for s in (d.uo_out, d.uio_out, d.uio_oe))
        return self.uo & 1

    async def transfer(self, packet, half):
        result = bytearray(len(packet))
        for i, byte in enumerate(packet):
            for bit in bits(byte)[::-1]:
                val = 8 | bit << 1
                for _ in range(half):
                    sample = await self.tick(ui=val)
                result[i] = result[i] << 1 | sample
                for _ in range(half):
                    await self.tick(ui=val | 1)
        await self.idle(6)
        return bytes(result[1:])


async def management(b, mhz):
    b.ui, b.uio = 12, 0
    await b.reset()
    half = 24 // mhz
    assert await b.transfer([1, 0, 0], half) == b"WF"
    data = bytes.fromhex("a55a3cc2 1234abcd")
    await b.transfer([0x20, 1, 0xFE, *data], half)
    read = await b.transfer([0x21, 1, 0xFE, *bytes(8)], half)
    assert read[2:] == data
    return dict(half_clocks=half, ping="WF", dmem_hex=read[2:].hex())


async def uart_tx(b):
    data = bytes.fromhex("55a3")
    await b.boot(image("uart_tx", PERIOD=48), own=1, idle=1, tx=data)
    line = []
    for _ in range(1100):
        await b.tick()
        line.append(b.out if b.oe else 1)
    check_uart(line, data, 48)
    await b.check(running=1)
    return dict(tx_hex=data.hex())


async def uart_rx(b):
    data = bytes.fromhex("a55a")
    await b.boot(image("uart_rx", PERIOD=48), idle=1)
    for phase in PHASES:
        b.phase = phase
        await b.idle(40)
        for bit in uart(data, 48):
            await b.tick(uio=bit)
            assert not b.oe
        b.phase = None
        assert await b.pop() == data
        await b.check(running=1)
    return dict(phases_ps=PHASES, rx_hex=data.hex())


async def bridge(b):
    await b.boot(image("bridge_uart_spi_c0"), image("bridge_uart_spi_c1"), own=0x2C02, idle=1)
    peer = SpiPeer()
    frames, responses = [], []
    for phase, request, response in zip(PHASES, [0x92A5, 0x1200, 0x92FF, 0x1200],
                                        [0x9600, 0x96A5, 0x96A5, 0x96FF]):
        line = []
        b.phase = phase
        for level in [1]*64 + uart(request.to_bytes(2, "big"), 48) + [1]*1600:
            await b.tick(uio=level | peer.miso << 4)
            assert b.uo == 2 and not b.oe & 1
            peer.observe(b.cycles, b.out >> 2, b.oe >> 2)
            line.append(int(not b.oe & 2 or bool(b.out & 2)))
        frames.append(request)
        assert peer.frames == frames
        check_uart(line, response.to_bytes(2, "big"), 48)
        responses.append(response)
    b.phase = None
    assert peer.registers == {0x12: 0xFF}
    assert await b.check(running=3) == (5, 5)
    return dict(phases_ps=PHASES, spi=frames, replies=responses)


async def capture(b):
    b.ui, b.uio = 12, 0
    await b.reset()
    await b.write(8, 3)
    await b.ctrl(0x20)
    await b.idle(12)
    levels = [3, 0, 1, 2, 3, 0]
    for phase in PHASES:
        b.phase = phase
        for level in levels:
            await b.tick(uio=level)
            await b.idle(11)
    b.phase = None
    count = await b.read(0x14) & 1023
    assert count == 4 * len(levels), count
    samples = await b.fetch(2, 0, count)
    assert [word & 0xFFFF for word in samples] == levels * 4
    for i, word in enumerate(samples[1:], 1):
        interval = (word >> 16) + 1
        assert interval == 12 if i % len(levels) else 11 <= interval <= 13
    return dict(phases_ps=PHASES, count=count, words=samples)


async def slave(b, mode):
    idle = 8 | (mode >> 1)
    await b.boot(image("spi_slave", MODE=mode), idle=idle, own=4, tx=[0xC3, 0xA5, 0x69])
    assert await slave_byte(b, mode, 0x25, 12) == 0xC3
    b.uio = idle
    assert await b.pop() == b"\x25"
    assert await slave_byte(b, mode, 0xD3, 6, edges=6) == 0b101
    assert b.oe == 4
    for latency in range(1, 49):
        await b.tick(uio=idle)
        if not b.oe:
            break
    assert not b.oe
    await b.idle(4)
    await b.check(running=1, error=True)
    assert await b.pop() == b""
    await b.ctrl(0x41)
    assert await slave_byte(b, mode, 0x97, 60) == 0x69
    b.uio = idle
    assert await b.pop() == b"\x97"
    await b.check(running=1)
    return dict(mode=mode, abort_high_z_clocks=latency, recovered=True)


async def inline(b, shift):
    await b.boot(image("mitm_relay_c0"), image("mitm_glitch_c1", OFFSET=279+shift),
                 own=0x0402, idle=7, crc=(8, 0x9B, 0xA7, False), capture=7)
    frame = bytes.fromhex("d335ff50")
    assert crc8(frame[:3]) == frame[3]
    symbols = [0, *(bit for byte in frame for bit in bits(byte)[::-1]), 1]
    up = [1]*96 + list(waveform(symbols, 64)) + [1]*1600
    down, tap, bus = [], [], []
    for t, bit in enumerate(up):
        assert not b.out & b.oe and not b.oe & ~6
        level = int(not b.oe & 6)
        down.append(level)
        if b.oe & 4:
            tap.append(t)
        bus.append(bit | level * 6)
        await b.tick(uio=bus[-1])
    assert tap == [1445 + shift], tap
    expected = [1]*133 + list(waveform(symbols, 64))
    expected.extend([1]*(len(down)-len(expected)))
    expected[tap[0]] = 0
    assert down == expected
    sample = down[133+32:133+34*64:64]
    rx = bytes(unpack(sample[i:i+8][::-1]) for i in (1, 9, 17, 25))
    assert rx == (frame if shift else bytes.fromhex("d335ef50"))
    assert (crc8(rx[:3]) != rx[3]) == (shift == 0)
    await b.check(done=3)
    assert await b.pop() == b"\0"
    count = await b.read(0x14)
    assert 0 < count < 512
    trace, t = [], 2
    for word in await b.fetch(2, 0, count):
        t += (word >> 16) + 1
        trace.append((t, word & 0xFFFF))
    assert trace == [(i, bus[i]) for i in range(3, len(bus)) if bus[i] != bus[i-1]]
    return dict(shift=shift, tap=tap, sent=frame.hex(), received=rx.hex(), captured=count)


@cocotb.test()
async def routed(dut):
    await Timer(1500, unit="ps")
    b = Timed(dut)
    results = {}
    for procedure, args in [(management, (1,)), (management, (4,)), (uart_tx, ()),
                            (uart_rx, ()), (bridge, ()), (capture, ()),
                            *((slave, (mode,)) for mode in range(4)),
                            *((inline, (shift,)) for shift in (-1, 0, 1))]:
        name = "_".join(map(str, (procedure.__name__, *args)))
        dut.segment.value = args[0] if procedure == management else 0
        start, edges = b.cycles, b.edges
        details = await procedure(b, *args)
        results[name] = dict(status="PASS", clocks=b.cycles-start, phased_changes=b.edges-edges, **details)
        dut._log.info("PASS %s %s", name, results[name])
        Path("workloads.json").write_text(json.dumps(results, indent=2) + "\n")
    assert b.edges > 0
