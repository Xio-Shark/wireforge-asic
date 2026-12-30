# SPDX-License-Identifier: Apache-2.0
"""WireForge firmware integration through the TT pins, including functional GLS."""

from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge

from test import Bench
from tools.asm import assemble

PROGRAMS = Path(__file__).resolve().parents[1] / "programs"
HZ = 48_000_000


def image(name, **defines):
    return assemble((PROGRAMS / f"{name}.asm").read_text(), defines)


class Pins(Bench):
    """Reuse Bench's Mode 0 transport with only physical pin sampling."""

    def __init__(self, dut):
        self.dut = dut
        self.cycles = 0
        dut.ena.value = 1
        cocotb.start_soon(Clock(dut.clk, 20830, unit="ps").start(start_high=False))

    async def tick(self, ui=None, uio=None, reset=False):
        if uio is not None:
            self.uio = uio
        d = self.dut
        d.rst_n.value = int(not reset)
        d.ui_in.value = self.ui if ui is None else ui
        d.uio_in.value = self.uio
        if not self.cycles:
            await RisingEdge(d.clk)
        await FallingEdge(d.clk)
        self.cycles += 1
        self.out, self.oe = int(d.uio_out.value), int(d.uio_oe.value)
        self.uo = int(d.uo_out.value)
        return self.uo & 1

    async def boot(self, *images, own=0, idle=0, tx=b"", crc=None, dmem=(), capture=0):
        self.ui, self.uio = 4, idle
        await self.reset()
        await self.write(0, own)
        await self.write(2, 0x1D00)  # Hold HOST_RUN_EN low throughout the last SPI frame.
        for bank, words in enumerate(images):
            await self.load(bank, words, verify=False)
        if crc:
            width, poly, seed, reflected = crc
            await self.write(3, poly)
            await self.write(5, seed)
            await self.write(7, reflected << 8 | (width - 1))
        if capture:
            await self.write(8, capture)
        if dmem:
            await self.load(2, dmem, verify=False)
        if tx:
            await self.spi([0x30, len(tx), *tx])
        await self.ctrl((1 << len(images)) - 1)
        self.ui = 0x0C
        await self.idle(2)  # Two synchronizer stages. The next tick is active cycle 0.
        assert (self.uo, self.out, self.oe) == (2, 0, 0)

    async def check(self, *, running=0, done=0, error=False):
        a, b, faults, system = await self.status()
        assert faults == 0 and system & 7 == 4 * error, (a, b, faults, system)
        assert a & 3 == (running & 1) | ((done & 1) << 1)
        assert b & 3 == (running >> 1) | (done & 2)
        assert bool(system & 8) == (error or bool((a | b) & 8))
        return a, b

    async def pop(self, bank=0):
        count, *data = await self.spi([0x32 + bank, 0, 0, 0, 0, 0])
        assert count <= 4 and not any(data[count:])
        return bytes(data[:count])


def bits(value, width=8):
    return [(value >> i) & 1 for i in range(width)]


def unpack(lsb_first):
    return sum(b << i for i, b in enumerate(lsb_first))


def waveform(symbols, clocks):
    for i, bit in enumerate(symbols):
        for _ in range(round((i + 1) * clocks) - round(i * clocks)):
            yield bit


def uart(data, clocks):
    return list(waveform([b for value in data for b in (0, *bits(value), 1)], clocks))


def check_uart(line, data, clocks):
    pos = 0
    for byte in data:
        start = line.index(0, pos)
        assert start > 0 and line[start - 1] == 1
        pos = start + 10 * clocks
        assert line[start:pos] == uart([byte], clocks)
    assert all(line[pos:])


@cocotb.test()
async def uart_8n1(dut):
    b = Pins(dut)
    for baud in (115_200, 1_000_000):
        period = round(HZ / baud)
        data = b"\x55\x00\xff\xa3"
        await b.boot(image("uart_tx", PERIOD=period), own=1, idle=1, tx=data)
        line = []
        for t in range(41 * period + 100):
            await b.tick()
            assert b.oe == 1 or (t < 4 and not b.oe)
            line.append(b.out if b.oe else 1)
        check_uart(line, data, period)
        # 0x55 gives an edge at every boundary through the start of the stop bit.
        edges = [i for i in range(1, len(line)) if line[i] != line[i - 1]]
        measured = (edges[9] - edges[0]) / 9
        assert measured == period and abs(HZ / measured / baud - 1) < 0.001
        await b.check(running=1)

        for skew in (-0.01, 0, 0.01):
            await b.boot(image("uart_rx", PERIOD=period), idle=1)
            await b.idle(32)
            for level in uart(data, HZ / (baud * (1 + skew))):
                await b.tick(uio=level)
                assert b.oe == 0
            assert await b.pop() == data
            await b.check(running=1)


class SpiPeer:
    """MSB-first slave. The optional 16-bit register protocol is used by Demo A."""

    def __init__(self, mode=0, half=12, replies=None):
        self.cpol, self.cpha = mode >> 1, mode & 1
        self.half = half
        self.replies = replies
        self.registers = {}
        self.frames = []
        self.previous = 8 | self.cpol
        self.miso = 0

    def observe(self, t, out, oe):
        # Local pin order is SCLK, MOSI, MISO, CS_N. Pull CS_N high before boot.
        assert not oe & ~11
        pins = out & oe | (8 & ~oe)
        changed = pins ^ self.previous
        self.previous = pins
        if changed & 8:
            assert pins & 1 == self.cpol and oe == 11
            if not pins & 8:
                self.selected = t
                self.edges = []
                self.received = []
                byte = 0x96 if self.replies is None else self.replies[len(self.frames)]
                self.response = bits(byte)[::-1]
                if not self.cpha:
                    self.miso = self.response[0]
            else:
                width = 16 if self.replies is None else 8
                assert len(self.edges) == width * 2 and len(self.received) == width
                assert self.edges[0] - self.selected >= self.half
                assert t - self.edges[-1] == self.half
                assert all(y - x == self.half for x, y in zip(self.edges, self.edges[1:]))
                word = unpack(self.received[::-1])
                self.frames.append(word)
                if width == 16 and word & 0x8000:
                    self.registers[word >> 8 & 127] = word & 255
            return
        if pins & 8:
            if oe & 1:
                assert pins & 1 == self.cpol
            return
        assert oe == 11
        if changed & 1:
            self.edges.append(t)
            leading = (pins & 1) != self.cpol
            if leading != self.cpha:
                assert not changed & 2
                self.received.append(pins >> 1 & 1)
                if self.replies is None and len(self.received) == 8:
                    address = unpack(self.received[::-1]) & 127
                    self.response += bits(self.registers.get(address, 0))[::-1]
            elif len(self.received) < len(self.response):
                self.miso = self.response[len(self.received)]


@cocotb.test()
async def spi_master_modes(dut):
    b = Pins(dut)
    data, replies = b"\x81\x5a\x76", b"\x9e\x31\xa5"
    for mode in range(4):
        for half in (6, 12, 24):
            peer = SpiPeer(mode, half, replies)
            await b.boot(image("spi_master", MODE=mode, HALF=half), own=11, tx=data)
            for t in range((20 * half + 32) * len(data)):
                await b.tick(uio=peer.miso << 2)
                peer.observe(t, b.out, b.oe)
            assert bytes(peer.frames) == data and b.out & 8
            assert await b.pop() == replies
            await b.check(running=1)


async def slave_byte(b, mode, byte, half, edges=16):
    cpol, cpha = mode >> 1, mode & 1
    for _ in range(24):
        await b.tick(uio=8 | cpol)
        assert b.oe == 0
    bus = cpol | (0 if cpha else byte >> 7 << 1)
    b.uio = bus
    await b.idle(12)
    value = 0
    for edge in range(edges):
        bus ^= 1
        if edge % 2 == cpha:
            assert b.oe == 4
            value = value << 1 | (b.out >> 2 & 1)
        else:
            index = edge // 2 + (1 - cpha)
            if index < 8:
                bus = bus & 1 | ((byte >> (7 - index) & 1) << 1)
        b.uio = bus
        await b.idle(half)
    return value


@cocotb.test()
async def spi_slave_modes(dut):
    b = Pins(dut)
    incoming, replies = bytes([0x25, 0xE2, 0x01, 0x96]), bytes([0xC3, 0x69, 0xBA, 0xA5])
    for mode in range(4):
        idle = 8 | (mode >> 1)
        await b.boot(image("spi_slave", MODE=mode), idle=idle, own=4, tx=replies)
        for byte, expected, half in zip(incoming, replies, (6, 12, 24, 240)):
            assert await slave_byte(b, mode, byte, half) == expected
            await b.idle(4)
            assert b.oe == 0
        b.uio = idle
        assert await b.pop() == incoming
        await b.check(running=1)


@cocotb.test()
async def spi_slave_abort(dut):
    b = Pins(dut)
    latencies = []
    for mode in range(4):
        idle = 8 | (mode >> 1)
        await b.boot(image("spi_slave", MODE=mode), idle=idle, own=4, tx=[0xA5, 0x69])
        assert await slave_byte(b, mode, 0xD3, 6, edges=6) == 0b101
        assert b.oe == 4
        for latency in range(1, 49):
            await b.tick(uio=idle)  # Deassert CS_N with SCLK frozen at CPOL.
            if not b.oe:
                break
        assert b.oe == 0, (mode, latency)
        latencies.append(latency)
        await b.idle(4)
        await b.check(running=1, error=True)
        assert await b.pop() == b""
        await b.ctrl(0x41)
        assert await slave_byte(b, mode, 0x97, 60) == 0x69
        b.uio = idle
        assert await b.pop() == bytes([0x97])
        await b.check(running=1)
    dut._log.info("SPI slave abort to high-Z in modes 0..3 (clocks) %s", latencies)


async def i2c_transaction(b, *, stretch=0, nack=None):
    """External register device on a wired-AND bus. Sample only actual SCL rises."""
    registers = {0x42: 0xA6, 0x43: 0x39}
    await b.boot(image("i2c_master", HOLD=60), own=3, idle=3, tx=[0xA0, 0x42, 2])
    pointer = None
    reading = False
    events = []
    sda = scl = 1
    pull_data = False
    held = transfers = 0
    release = sample = None
    received = []
    for t in range(12_000):
        assert not b.out and not b.oe & ~3
        last_data, last_clk = sda, scl
        if not last_clk and not b.oe & 2 and release is None:
            release, held = t, stretch
        if held:
            assert not b.oe & 2, "master reasserted SCL during stretch"
        scl = int(not (b.oe & 2 or held))
        sda = int(not (b.oe & 1 or pull_data))
        held = max(0, held - 1)
        if last_clk and scl and last_data != sda:
            # A rising clock before START/STOP is not part of the next byte.
            assert not received
            sample = None
            events.append("STOP" if sda else "START")
        elif not last_clk and scl:
            if not received and not transfers:
                assert t - release == stretch
            if (reading and len(received) < 8) or (not reading and len(received) == 8):
                assert not b.oe & 1, "master must release SDA for slave data/ACK"
            sample = sda
        elif last_clk and not scl:
            if sample is not None:
                received.append(sample)
                sample = None
            if len(received) == 9:
                byte = unpack(received[:8][::-1])
                events.append((byte, received[8]))
                if reading:
                    pointer += 1
                    reading = not received[8]
                elif not received[8]:
                    if transfers == 1:
                        pointer = byte
                    elif byte == 0xA1:
                        reading = True
                transfers += 1
                received.clear()
            pull_data = False
            if reading and len(received) < 8:
                pull_data = not (registers[pointer] >> (7 - len(received)) & 1)
            elif not reading and len(received) == 8:
                byte = unpack(received[::-1])
                accepted = (
                    byte in registers if transfers == 1 else byte == (0xA0 | (transfers == 2))
                )
                pull_data = accepted and transfers != nack
        await b.tick(uio=sda | scl << 1)
        if events and events[-1] == "STOP":
            break
    else:
        raise AssertionError(("missing STOP", events))

    expected = ["START", (0xA0, 0), (0x42, 0), "START", (0xA1, 0), (0xA6, 0), (0x39, 1), "STOP"]
    if nack is not None:
        index = (1, 2, 4)[nack]
        expected = expected[:index] + [(expected[index][0], 1), "STOP"]
    assert events == expected and b.oe == 0
    await b.check(done=1, error=nack is not None)
    assert await b.pop() == (b"\xa6\x39" if nack is None else b"")
    return t


@cocotb.test()
async def i2c_repeated_start_and_stretch(dut):
    b = Pins(dut)
    baseline = await i2c_transaction(b)
    assert await i2c_transaction(b, stretch=197) == baseline + 197
    for nack in range(3):
        await i2c_transaction(b, nack=nack)


@cocotb.test()
async def autonomous_uart_spi_bridge(dut):
    b = Pins(dut)
    peer = SpiPeer()
    await b.boot(image("bridge_uart_spi_c0"), image("bridge_uart_spi_c1"), own=0x2C02, idle=1)
    requests = [(0x92A5, 0x9600), (0x1200, 0x96A5), (0x92FF, 0x96A5), (0x1200, 0x96FF)]
    for index, (request, expected) in enumerate(requests):
        line = []
        rx = [1] * 64 + uart(request.to_bytes(2, "big"), 48)
        for level in rx + [1] * 1600:
            await b.tick(uio=level | peer.miso << 4)
            assert b.uo == 2 and not b.oe & 1
            peer.observe(b.cycles, b.out >> 2, b.oe >> 2)
            line.append(int(not b.oe & 2 or bool(b.out & 2)))
        assert all(line[: len(rx)]) and peer.frames == [r for r, _ in requests[: index + 1]]
        check_uart(line, expected.to_bytes(2, "big"), 48)
    assert peer.registers == {0x12: 0xFF}
    # The host stays deselected from RUN until the last reply's stop bit.
    assert await b.check(running=3) == (5, 5)


@cocotb.test()
async def bridge_idle_boundary(dut):
    b = Pins(dut)
    await b.boot(image("bridge_uart_spi_c0"), image("bridge_uart_spi_c1"), own=0x2C02, idle=1)
    for idle in range(4095, 4107):
        for word in (0x0303, 0x92A5):
            # Retain IMEM. Restart with the same gated RUN alignment as boot().
            b.ui, b.uio = 4, 1
            await b.ctrl(0x4C)
            await b.ctrl(3)
            b.ui = 0x0C
            await b.idle(2)
            peer, line = SpiPeer(), []
            for level in [1] * idle + uart(word.to_bytes(2, "big"), 48) + [1] * 1600:
                await b.tick(uio=level | peer.miso << 4)
                assert b.uo == 2 and not b.oe & 1
                peer.observe(b.cycles, b.out >> 2, b.oe >> 2)
                line.append(int(not b.oe & 2 or bool(b.out & 2)))
            assert peer.frames == [word], (idle, word, peer.frames)
            assert peer.registers == ({0x12: 0xA5} if word == 0x92A5 else {})
            check_uart(line, bytes([0x96, 0]), 48)
            assert await b.check(running=3) == (5, 5)


# Low speed, in UIO[1:0] order (D-, D+).
J, K, SE0 = 2, 1, 0
PACKETS = [(0x69, 0x70 | 4 << 7), (0xC3, b"\xff" * 8)]


def usb_packet(pid, payload):
    if pid in (0xE1, 0x69, 0x2D):
        profile = (5, 0x05, 0x1F, True)
        descriptor = [pid, payload]
        field = bits(payload, 11)
        reflected_poly = 0x14
    else:
        profile = (16, 0x8005, 0xFFFF, True)
        descriptor = [pid, len(payload), *payload]
        field = [bit for byte in payload for bit in bits(byte)]
        reflected_poly = 0xA001
    width, _, seed, _ = profile
    crc = seed
    for bit in field:
        crc = (crc >> 1) ^ (reflected_poly if (crc ^ bit) & 1 else 0)
    return profile, descriptor, bits(0x80) + bits(pid) + field + bits(crc ^ seed, width)


def usb_wire(raw):
    level, ones = J, 0
    symbols = []
    for bit in raw:
        if not bit:
            level ^= 3
        symbols.append(level)
        ones = ones + 1 if bit else 0
        if ones == 6:
            level ^= 3
            symbols.append(level)
            ones = 0
    return symbols + [SE0, SE0, J]


@cocotb.test()
async def usb_ls_tx_and_dual_core_loopback(dut):
    b = Pins(dut)
    # USB-IF CRC examples, in transmission order.
    assert usb_packet(0x69, 0x70 | 4 << 7)[2][-5:] == [0, 1, 1, 1, 0]
    assert usb_packet(0xC3, bytes(range(4)))[2][-16:] == list(map(int, "1111011101011110"))
    for pid, payload in [*PACKETS, (0x4B, b"\x23\x45\x67\x89"), (0xC3, b"\xf9")]:
        profile, words, raw = usb_packet(pid, payload)
        await b.boot(
            image("usb_ls_tx"),
            image("usb_ls_rx"),
            own=3,
            idle=J,
            crc=profile,
            dmem=words + [0xDEADBEEF] * 2,
        )
        symbols = usb_wire(raw)
        if payload == b"\xff" * 8:
            assert len(symbols) >= len(raw) + 3 + 10
        for _ in range(128):
            if b.oe:
                break
            await b.tick(uio=J)
        for t, level in enumerate(waveform(symbols, 32)):
            assert (b.oe, b.out) == (3, level), (pid, t, b.oe, b.out, level)
            await b.tick(uio=b.out)
        for _ in range(1024):
            assert not b.oe
            await b.tick(uio=J)
        await b.check(done=3)
        assert await b.pop(1) == b"\0"
        trailer = [unpack(raw[-16:-8]), unpack(raw[-8:])]
        assert await b.fetch(2, 0, len(words) + 2) == words + trailer


@cocotb.test()
async def usb_ls_rx_skew_and_bad_crc(dut):
    b = Pins(dut)
    for pid, payload in PACKETS:
        for skew, bad_crc in [(-0.015, False), (0.015, False), (0, True)]:
            profile, words, raw = usb_packet(pid, payload)
            raw[-1] ^= bad_crc  # Restuff and NRZI encode after corrupting the checksum.
            await b.boot(image("usb_ls_rx"), idle=J, crc=profile, dmem=[0xDEADBEEF] * 12)
            await b.idle(64)
            for symbol in waveform(usb_wire(raw), 32 / (1 + skew)):
                await b.tick(uio=symbol)
                assert not b.oe
            await b.idle(1024)
            await b.check(done=1, error=bad_crc)
            assert await b.pop() == bytes([2 if bad_crc else 0])
            if not bad_crc:
                assert await b.fetch(2, 0, len(words)) == words


def crc8(data):
    crc = 0xA7
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc << 1 ^ (0x9B if crc & 0x80 else 0)) & 255
    return crc


@cocotb.test()
async def inline_crc8_capture_and_glitch(dut):
    b = Pins(dut)
    cases = [(p, s, 0xD3, False) for p in (63.36, 64.0, 64.125, 64.64) for s in (-1, 0, 1)]
    cases.extend([(64, 0, 0xD2, False), (64, 0, 0xD2, True)])
    for period, shift, header, bad_crc in cases:
        await b.boot(
            image("mitm_relay_c0"),
            image("mitm_glitch_c1", OFFSET=279 + shift) if shift else image("mitm_glitch_c1"),
            own=0x0402,
            idle=7,
            crc=(8, 0x9B, 0xA7, False),
            capture=7,
        )
        body = bytes([header, 0x35, 0xFF])
        frame = body + bytes([crc8(body) ^ bad_crc])
        symbols = [0, *(bit for byte in frame for bit in bits(byte)[::-1]), 1]
        start = 96
        upstream = [1] * start + list(waveform(symbols, period)) + [1] * 2000
        downstream, tap = [], []
        for t, source in enumerate(upstream):
            assert not b.out & b.oe and not b.oe & ~6
            level = int(not b.oe & 6)  # Tied open-drain relay and injection tap.
            downstream.append(level)
            if b.oe & 4:
                tap.append(t)
            await b.tick(uio=source | level * 6)

        selected = header == 0xD3
        target = start + 37 + 20 * 64 + 32 + shift
        assert tap == ([target] if selected else [])
        expected = [1] * (start + 37) + list(waveform(symbols, 64))
        expected.extend([1] * (len(upstream) - len(expected)))
        if selected:
            expected[target] = 0
        assert downstream == expected
        origin = downstream.index(0)
        sampled = downstream[origin + 32 : origin + 34 * 64 : 64]
        assert sampled[0] == 0 and sampled[-1] == 1
        received = bytes(unpack(sampled[i : i + 8][::-1]) for i in (1, 9, 17, 25))
        flipped = selected and not shift
        assert received == frame[:2] + bytes([0xEF if flipped else 0xFF, frame[3]])
        if selected:
            assert frame == bytes.fromhex("D335FF50")
            assert received == (bytes.fromhex("D335EF50") if flipped else frame)
        assert (crc8(received[:3]) != received[3]) == (flipped or bad_crc)
        await b.check(done=3, error=bad_crc)
        assert await b.pop() == bytes([bad_crc])

        # CAP_CTL at active cycle 4 uses the pad sample from cycle 2.
        packed = [source | level * 6 for source, level in zip(upstream, expected)]
        transitions = [(t, packed[t]) for t in range(3, len(packed)) if packed[t] != packed[t - 1]]
        count = await b.read(0x14)
        assert count == len(transitions) and 0 < count < 512
        trace, elapsed = [], 2
        for word in await b.fetch(2, 0, count):
            elapsed += (word >> 16) + 1
            trace.append((elapsed, word & 0xFFFF))
        assert trace == transitions
        if selected:
            assert [(t - start, p) for t, p in trace if target <= t <= target + 1] == [
                (1349 + shift, 1),
                (1350 + shift, 7),
            ]


@cocotb.test()
async def inline_arbitration(dut):
    b = Pins(dut)
    # Hand the tap back to the relay after a conflicting capture request.
    # Both cores issue CAP_CTL at cycle 7. Stop must preserve the pad edge at 4, consumed at 6.
    await b.boot(
        assemble("CAP_CTL 1\nDELAY 4\nCAP_CTL 2\nHALT"),
        assemble("""
            CALL drive
            CAP_CTL 1
            HALT
        drive:
            PIN_SET 2, 0
            PIN_SET 1, 0
            RET
            HALT
        """),
        own=0x0402, idle=7, capture=7,
    )
    for _ in range(12):
        await b.tick(uio=1 if b.oe & 4 else 7)
    assert await b.read(0x11) == 3  # RET at depth one returned to the first HALT.
    assert await b.read(0x14) == 1
    assert await b.fetch(2, 0, 1) == [0x00040001]
    assert await b.status() == bytes([6, 0x26, 0x10, 8])
    assert await b.read(0x13) == 4  # Core 1 attempted the relay's UIO1.
    await b.write(0, 0x0600)
    assert b.oe == 4  # The rejected write cannot become visible on a later grant.
    await b.write(0, 0x0006)
    assert b.oe == 0  # Revoking UIO2 must immediately isolate the halted tap.
    await b.ctrl(0x08)  # Reset only Core 1, without CLEAR_FAULTS.
    assert await b.status() == bytes([6, 4, 0, 0])
    assert await b.read(0x13) == 0

    # Check the arbitration and data seen by the relay through its RX FIFO.
    # The peer feeds CRC and clears EVT0 on the same edges as reset and set.
    relay = assemble("""
        CRC_RST
        TRIG 0
        CRC_RD_LO R0
        RX_PUSH R0
        SHR R0, 8
        RX_PUSH R0
        MOVI R1, 2
        MOVI R2, 1
        SUB R1, R2
        BR C, compare
        HALT
    compare:
        RX_PUSH R1
        CMP R2, R1
        BR C, equal
        HALT
    equal:
        RX_PUSH R2
        HALT
    """)
    peer = assemble("CRC_FEED_BIT #1\nCLR_EVT 0\nHALT")
    await b.boot(relay, peer, crc=(8, 0x9B, 0x1A7, False))
    await b.idle(32)
    assert await b.pop() == bytes([0xA7, 0, 1, 1])
    assert (await b.status())[3] & 0x10

    # Pause execution with HOST_RUN_EN while RUN stays set. A rejected
    # reload must leave the first instruction intact, even across core reset.
    b.ui = 4
    await b.ctrl(4)
    await b.ctrl(1)
    await b.load(0, assemble("HALT"), verify=False)
    assert await b.status() == bytes([0x25, 6, 8, 0x18])
    await b.ctrl(4)
    assert await b.fetch(0, 0, 1) == relay[:1]
