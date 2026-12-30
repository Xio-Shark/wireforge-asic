# SPDX-License-Identifier: Apache-2.0
"""Independent wire peers shared by the ISA model and pins-only cocotb tests.

No peer has access to core state. Even the Python model receives its complete
program and data via Mode 0. Pin vectors refer to the following rising edge.
"""
import asyncio
from itertools import groupby
from pathlib import Path

if __package__:
    from .asm import assemble, disassemble
    from .golden import GoldenModel
else:
    from asm import assemble, disassemble
    from golden import GoldenModel

PROGRAMS = Path(__file__).resolve().parents[1] / "programs" / "post_freeze"


def image(name, **params):
    words = assemble((PROGRAMS / (name + ".asm")).read_text(), params)
    listing = disassemble(words)
    assert (
        0 < len(words) <= 512 and ".word" not in listing and assemble(listing) == words
    )
    return words


def bits(n, width=8):
    return [(n >> i) & 1 for i in range(width)]


def msb(n, width=8):
    return bits(n, width)[::-1]


def number(seq):
    return int("".join(map(str, seq)), 2)


def little(seq):
    return number(seq[::-1])


def runs(seq):
    return [(level, sum(1 for _ in group)) for level, group in groupby(seq)]


def wave(symbols, period):
    for i, bit in enumerate(symbols):
        yield from [bit] * (round((i + 1) * period) - round(i * period))


class Port:
    """SPI driver and fixture. Backends implement just edge(ui, uio, rst_n)."""

    half = 3
    cycles = 0
    monitor = None
    trace = None
    exhaustive = False

    async def tick(self, pads=None, *, ui=None, reset=False):
        if pads is not None:
            self.idle = pads
        pins = self.ui if ui is None else ui
        self.uo, self.out, self.oe = await self.edge(pins, self.idle, not reset)
        if self.monitor is not None:
            self.monitor(self.out, self.oe)
        if self.trace is not None:
            sample = [int(not reset), pins, self.idle, self.uo, self.out, self.oe]
            if not self.trace or self.trace[-1][1:] != sample:
                self.trace.append([self.cycles, *sample])
        self.cycles += 1
        return self.uo & 1

    async def wait(self, n, pads=None):
        for _ in range(n):
            await self.tick(pads)

    async def spi(self, data):
        base = self.ui & 0xF8
        reply = bytearray()
        for byte in data:
            value = 0
            for bit in msb(byte):
                for level in (0, 1):
                    for _ in range(self.half):
                        miso = await self.tick(ui=base | bit << 1 | level)
                    if not level:
                        value = 2 * value + miso
            reply.append(value)
        await self.wait(6)
        return reply[1:]

    async def wr(self, addr, value):
        await self.spi([4, addr, value >> 8, value & 255])

    async def rd(self, addr):
        return int.from_bytes((await self.spi([5, addr, 0, 0]))[1:], "big")

    async def load(self, bank, words):
        payload = b"".join(w.to_bytes(4 if bank == 2 else 2, "big") for w in words)
        await self.spi(bytes([(16, 17, 32)[bank], 0, 0]) + payload)

    async def fetch(self, count, addr=0):
        data = (await self.spi(bytes([33, addr >> 8, addr & 255]) + bytes(4 * count)))[
            2:
        ]
        return [int.from_bytes(data[i : i + 4], "big") for i in range(0, len(data), 4)]

    async def reset(self, idle):
        self.ui, self.idle = 4, idle
        for _ in range(5):
            await self.tick(reset=True)
        await self.wait(4)

    async def boot(
        self, *images, idle=0, own=1, tx=(), crc=None, mem=(), capture=0, hot=False
    ):
        if not hot:
            await self.reset(idle)
        self.ui = 4
        await self.wr(0, own)
        await self.wr(2, 0x1D00)
        for bank, words in enumerate(images):
            await self.load(bank, words)
        if crc:
            width, polynomial, init, reflected = crc
            await self.wr(3, polynomial)
            await self.wr(5, init)
            await self.wr(7, (reflected << 8) | (width - 1))
        if capture:
            await self.wr(8, capture)
        if mem:
            await self.load(2, mem)
        if tx:
            assert len(tx) <= 4
            await self.spi([48, len(tx), *tx])
        self.mask = (1 << len(images)) - 1
        await self.spi([3, self.mask])
        self.ui = 12
        await self.wait(2)

    async def pop(self, bank=0):
        count, *data = await self.spi([50 + bank, 0, 0, 0, 0, 0])
        assert count <= 4 and not any(data[count:])
        return bytes(data[:count])

    async def check(self, error=False, running=0):
        a, b, faults, system = status = await self.spi([2, 0, 0, 0, 0])
        assert faults == 0 and system & 7 == error * 4, status.hex()
        for i, v in enumerate([a, b]):
            expected = 1 if running >> i & 1 else 2 if self.mask >> i & 1 else 0
            assert v & 3 == expected, status.hex()


class Model(Port):
    exhaustive = True

    def __init__(self):
        self.chip = GoldenModel()

    async def edge(self, ui, uio, rst_n):
        return self.chip.step(ui, uio, rst_n)


def maxim(data):
    residue = 0
    for octet in data:
        residue ^= octet
        for _ in range(8):
            residue = (residue >> 1) ^ (0x8C if residue & 1 else 0)
    return residue


async def onewire(b):
    # DS18B20 power-on scratchpad, with a one-bit fault in its CRC byte.
    packet = bytes.fromhex("50 05 4b 46 7f ff 0c 10 1c")
    assert maxim(packet[:-1]) == packet[-1] and maxim(b"123456789") == 0xA1
    for error in (0, 2, 1):
        await b.boot(image("onewire_master"), idle=1, crc=(8, 0x31, 0, True))
        data = packet[:-1] + bytes([packet[-1] ^ (error == 2)])
        response = [x for byte in data for x in bits(byte)]
        slot = -1
        prev = 0
        start = released = 0
        command = []
        for t in range(36000 if error == 1 else 355000):
            assert not b.out & b.oe and b.oe in (0, 1)
            if b.oe and not prev:
                if slot > 0:
                    assert 60 * 48 <= t - start <= 120 * 48
                    assert t - released >= 48
                elif slot == 0:
                    assert t - released >= 480 * 48
                slot += 1
                start = t
            if prev and not b.oe:
                released = t
                width = t - start
                if slot == 0:
                    assert 480 * 48 <= width <= 960 * 48
                elif slot <= 16:
                    assert 48 <= width <= 15 * 48 or 60 * 48 <= width <= 120 * 48
                    command.append(int(width <= 15 * 48))
                else:
                    assert 48 <= width < 15 * 48
            prev = b.oe
            low = slot == 0 and error != 1 and 30 * 48 <= t - released < 150 * 48
            if slot > 16:
                if slot == 17 and start == t:
                    assert [little(command[:8]), little(command[8:])] == [0xCC, 0xBE]
                assert slot <= 88
                low = not response[slot - 17] and 5 * 48 <= t - start < 50 * 48
            await b.tick(int(not (b.oe or low)))
        assert slot == (0 if error == 1 else 88) and not b.oe
        await b.check(bool(error))
        assert await b.pop() == bytes([error])
        if error != 1:
            assert await b.fetch(9) == list(data)


async def dht(b):
    for fault in (0, 2, 1):
        await b.boot(image("dht_rx"), idle=1)
        await b.wait(8)
        assert b.oe == 1
        start = b.cycles
        while b.oe:
            assert b.out == 0 and b.cycles - start < 2 * 48000
            await b.tick(0)
        assert b.cycles - start >= 48000
        # 62.5 %RH and a negative temperature, including carry out of sum.
        data = [0x02, 0x71, 0x80, 0x91]
        data.append((sum(data) & 255) ^ (fault == 2))
        if fault != 1:
            intervals = [(1, 30), (0, 80), (1, 80)]
            for byte in data:
                for bit in msb(byte):
                    intervals.extend([(0, 50), (1, 70 if bit else 27)])
            for level, us in intervals + [(0, 50)]:
                await b.wait(us * 48, level)
                assert not b.oe
        await b.wait(4200, 1)
        await b.check(bool(fault))
        assert await b.pop() == bytes([fault])
        if fault != 1:
            assert await b.fetch(5) == data


def edges(words, baseline=0):
    t = baseline
    events = []
    for word in words:
        assert word >> 16 < 65535, "saturated timestamp"
        t += 1 + (word >> 16)
        events.append((t, word & 65535))
    return events


def infer(words):
    """Only observation is an SRAM dump. Assume idle-high, start-low,
    integral NRZ cells, MSB-first octets, repeated header and long idle gaps.
    """
    from math import gcd

    events = edges(words)
    spans = [y[0] - x[0] for x, y in zip(events, events[1:])]
    period = gcd(*spans)
    assert period > 1
    starts = [events[0][0]] + [
        t for (t, p), gap in zip(events[1:], spans) if gap > 10 * period and not p & 1
    ]
    headers = [
        number([sample(events, t + period * i + period // 2, 0) for i in range(1, 9)])
        for t in starts
    ]
    assert len(headers) >= 2 and len(set(headers)) == 1
    return period, headers[0]


def sample(events, t, pin):
    return next((p >> pin & 1 for x, p in reversed(events) if x <= t), 1)


def framed(hex_body):
    body = bytes.fromhex(hex_body)
    crc = 0xA7
    for byte in body:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ (0x9B if crc & 128 else 0)) & 255
    return body + bytes([crc])


def nrz(frame, period=64):
    return list(wave([0, *(x for v in frame for x in msb(v)), 1], period))


async def flagship(b):
    b.trace = []
    b.half = 24
    acts = [b.cycles]
    await b.reset(7)
    await b.wr(8, 1)
    await b.spi([3, 32])
    assert (await b.spi([2, 0, 0, 0, 0])) == bytes([4, 4, 0, 1])
    training = nrz(framed("d3aa55")) + [1] * 768 + nrz(framed("d369c3"))
    for bit in training:
        await b.tick(6 | bit)
        assert not b.oe
    count = await b.rd(20)
    assert 0x8000 < count < 0x8200
    raw = await b.fetch(count & 1023)
    period, header = infer(raw)
    assert (period, header) == (64, 0xD3)
    acts.append(b.cycles)
    relay = image(
        "mitm_relay_c0", PERIOD=period, PHASE_DELAY=period // 2 - 4, TARGET=header
    )
    control = []
    for shift in (0, -1, 1):
        if shift:
            b.half = 3
        await b.boot(
            relay,
            image("mitm_glitch_c1", OFFSET=4 * period + period // 2 - 9 + shift),
            idle=7,
            own=0x0402,
            crc=(8, 0x9B, 0xA7, False),
            capture=7,
            hot=not shift,
        )
        active = b.cycles
        if not shift:
            acts.append(active)
        frames = [framed("d235ff"), framed("d335ff")]
        source = [1] * 96 + nrz(frames[0]) + [1] * 192 + nrz(frames[1]) + [1] * 192
        expected = [1] * 37 + source[:-37]
        centre = 96 + 34 * 64 + 192 + 37 + 20 * 64 + 32
        expected[centre + shift] = 0
        packed, tap = [], []
        for t, bit in enumerate(source):
            assert not b.out & b.oe and not b.oe & ~6
            line = int(not b.oe & 6)
            if b.oe & 4:
                tap.append(t)
            assert line == expected[t], (t, line, expected[t])
            packed.append(bit | line * 6)
            await b.tick(packed[-1])
        assert tap == [centre + shift]
        if not shift:
            acts.append(b.cycles)
        await b.check()
        assert await b.pop() == b"\0\0"
        count = await b.rd(20)
        assert 0 < count < 512
        words = await b.fetch(count)
        events = edges(words, 2)
        assert events == [
            (t, p) for t, p in enumerate(packed) if t and p != packed[t - 1]
        ]
        assert [(t, p) for t, p in events if abs(t - tap[0]) <= 1] == [
            (tap[0], 1),
            (tap[0] + 1, 7),
        ]
        decoded = []
        for pin in (0, 1):
            for offset in (96, 96 + 34 * 64 + 192):
                first = offset + pin * 37 + 32
                cells = [sample(events, first + 64 * i, pin) for i in range(34)]
                assert cells[0] == 0 and cells[-1] == 1
                decoded.append(
                    bytes(number(cells[i : i + 8]) for i in (1, 9, 17, 25)).hex()
                )
        assert decoded == [
            frames[0].hex(),
            "d335ff50",
            frames[0].hex(),
            "d335ff50" if shift else "d335ef50",
        ]
        control.append(
            dict(
                shift=shift,
                active_start=active,
                tap=tap[0],
                centre=centre,
                end=b.cycles,
                decoded=decoded,
                dmem=words,
                events=events,
            )
        )
    assert all(row[1] for row in b.trace if acts[1] <= row[0] < control[0]["end"])
    return dict(
        columns=["cycle", "rst_n", "ui_in", "uio_in", "uo_out", "uio_out", "uio_oe"],
        encoding="Hold each row up to the next cycle index (exclusive). Inputs before rising edge, outputs after. Clock implicit.",
        cycles=b.cycles,
        rows=b.trace,
        act_starts=acts,
        nominal_hz=48000000,
        period_ps=20830,
        discovery=dict(raw=raw, period=period, header=header),
        trials=control,
    )


async def ws2812b(b):
    pixels = [(255, 0, 0x96), (0x21, 0xAA, 0x55), (0x80, 0xFE, 1)]
    data = [x for r, g, blue in pixels for x in (g, r, blue)]
    await b.boot(image("ws2812b_tx"), tx=data[:4])
    line = []
    b.monitor = lambda out, oe: line.append(out & oe)
    for payload in (data[4:7], data[7:]):
        await b.wait(1150)
        await b.spi([48, len(payload), *payload])
    await b.wait(5000)
    b.monitor = None
    await b.check()
    pulses = runs(line)
    assert pulses[0][0] == 0 and len(pulses) == 1 + 16 * len(data)
    raw = []
    for i in range(1, len(pulses), 2):
        (one, high), (zero, low) = pulses[i : i + 2]
        assert (one, zero) == (1, 0)
        bit = int(high > 28)
        assert high == (38 if bit else 19)
        assert abs(high / 48 - (0.8 if bit else 0.4)) < 0.15
        if i == len(pulses) - 2:
            assert low > 50 * 48
        else:
            assert high + low == 60 and abs(low / 48 - (0.45 if bit else 0.85)) < 0.15
        raw.append(bit)
    stream = [number(raw[i : i + 8]) for i in range(0, len(raw), 8)]
    assert list(zip(stream[1::3], stream[::3], stream[2::3])) == pixels


async def pulse_width(b):
    data = (
        bytes(range(256)) if b.exhaustive else bytes.fromhex("00 ff 01 80 55 aa 7f fe")
    )
    await b.boot(image("pw_codec_c0"), image("pw_codec_c1"), own=0x200)
    await b.wait(24)
    line = []
    for byte in data:
        for bit in msb(byte):
            for t in range(72):
                await b.tick(int(t < (40 if bit else 16)))
                assert b.oe == 2
                line.append(b.out >> 1)
    for _ in range(500):
        await b.tick(0)
        line.append(b.out >> 1)
    pulses = runs(line)
    assert len(pulses) == 1 + 16 * len(data)
    result = []
    for i in range(1, len(pulses), 16):
        widths = pulses[i : i + 16 : 2]
        assert all(x == 1 and w in (12, 28) for x, w in widths)
        assert all(pulses[j][1] + pulses[j + 1][1] == 48 for j in range(i, i + 14, 2))
        result.append(little([int(w == 28) for _, w in widths]))
    assert result == [255 - x for x in data]
    await b.check(running=3)


async def manchester(b):
    payload = bytes.fromhex("f003")
    frame = b"\x55\xd5" + payload
    halves = [v for octet in frame for bit in msb(octet) for v in (1 - bit, bit)]
    await b.boot(image("manchester_tx"), image("manchester_rx"), tx=payload)
    line = []
    for _ in range(2200):
        await b.tick(b.out & b.oe)
        line.append(b.out & b.oe)
    first = line.index(1)
    assert line[first : first + 2048] == list(wave(halves, 32))
    decoded = []
    for i in range(first, first + 2048, 64):
        assert line[i + 16] != line[i + 48]
        decoded.append(line[i + 48])
    assert bytes(number(decoded[i : i + 8]) for i in range(0, 32, 8)) == frame
    await b.check()
    assert await b.pop(1) == payload
    for skew, bad in [(0, False), (-0.015, False), (0.015, False), (0, True)]:
        await b.boot(image("manchester_rx"), own=0)
        await b.wait(64)
        signal = halves.copy()
        if bad:
            signal[37] = signal[36]
        for x in wave(signal, 32 / (1 + skew)):
            await b.tick(x)
        await b.wait(128, 0)
        await b.check(bad)
        assert await b.pop() == (b"" if bad else payload)


def nec_symbols(packet):
    return (
        [1] * 16
        + [0] * 8
        + [
            x
            for octet in packet
            for bit in bits(octet)
            for x in [1] + [0] * (3 if bit else 1)
        ]
        + [1]
    )


async def nec(b, tick=96):
    payload = b"\x34\xa2"
    packet = [v for x in payload for v in (x, x ^ 255)]
    symbols = nec_symbols(packet)
    await b.boot(
        image("nec_ir_tx", TICK=tick), image("nec_ir_rx", TICK=tick), tx=payload
    )
    line = []
    for _ in range((len(symbols) + 4) * tick):
        await b.tick(b.out & b.oe)
        line.append(b.out & b.oe)
    observed = runs(line)[1:-1]
    assert observed == [(level, n * tick) for level, n in runs(symbols)]
    assert len(observed) == 67
    await b.check()
    assert await b.pop(1) == payload
    if tick == 27000:
        assert observed[:2] == [(1, 432000), (0, 216000)]
        assert set(observed[2:]) == {(1, 27000), (0, 27000), (0, 81000)}
        return
    for i in (1, 3):
        broken = packet.copy()
        broken[i] ^= 1
        await b.boot(image("nec_ir_rx", TICK=tick), own=0)
        await b.wait(64)
        for v in nec_symbols(broken):
            await b.wait(tick, v)
        await b.wait(200, 0)
        await b.check(True)
        assert not await b.pop()


def can_frame(identifier, data, bad_crc=False):
    body = [0] + msb(identifier, 11) + [0] * 3 + msb(len(data), 4)
    body.extend(x for v in data for x in msb(v))
    # Long division by x^15 + ... + 1, independent of the serial LFSR.
    dividend = number(body) << 15
    while dividend.bit_length() > 15:
        dividend ^= 0xC599 << (dividend.bit_length() - 16)
    wire, positions = [], []
    for bit in body + msb(dividend ^ bad_crc, 15):
        wire.append(bit)
        if wire[-5:] == [bit] * 5:
            positions.append(len(wire))
            wire.append(1 - bit)
    return wire + [1] * 10, positions


async def can20a(b):
    profile = (15, 0x4599, 0, False)
    tests = [
        (0x03F, bytes.fromhex("00 ff 83 7c 1f f0 00 00"), 0),
        (0x52A, b"", 0),
        (0x70, b"\xff\x00", 1),
        (0x000, b"\x3e", 2),
        (0x7FF, b"\x81", 3),
    ]
    for identifier, data, fault in tests:
        mem = [identifier, len(data), *data]
        raw, stuffs = can_frame(identifier, data, fault == 1)
        if fault == 2:
            raw[stuffs[0]] ^= 1
        if fault == 3:
            raw[-3] = 0
        ack = len(raw) - 9
        if not fault:
            # Observe the full waveform, including every inserted bit. Target
            # only drives during the ACK slot, never during CRC or EOF.
            missing = not data
            await b.boot(image("can20a_tx"), idle=1, mem=mem, crc=profile)
            for _ in range(200):
                await b.tick(1)
                if b.oe:
                    break
            assert b.oe
            for t, expected in enumerate(wave(raw, 96)):
                assert b.oe == 1 - expected and not b.out, (t, expected)
                await b.tick(expected & int(missing or t // 96 != ack))
            await b.wait(32, 1)
            await b.check(missing)
            assert await b.pop() == bytes([missing])
        await b.boot(image("can20a_rx"), idle=1, crc=profile)
        await b.wait(48)
        dominant = []
        for t, x in enumerate(wave(raw, 96)):
            assert b.oe in (0, 1) and not b.out
            if b.oe:
                dominant.append(t)
            await b.tick(x & (1 - b.oe))
        await b.wait(100, 1)
        if fault in (1, 2):
            assert not dominant
        else:
            assert dominant == list(range(ack * 96, ack * 96 + 96))
        await b.check(bool(fault))
        assert await b.pop() == bytes([fault])
        if not fault:
            assert [x & 65535 for x in await b.fetch(len(mem))] == mem


def hdlc_body(data):
    crc = 0xFFFF
    for x in data:
        crc ^= x
        for _ in range(8):
            crc = (crc >> 1) ^ (0x8408 if crc & 1 else 0)
    return data + (65535 - crc).to_bytes(2, "little")


def stuff_ones(data):
    seq = "".join(f"{v:08b}"[::-1] for v in data)
    return list(map(int, seq.replace("11111", "111110")))


async def hdlc(b):
    assert hdlc_body(b"123456789")[-2:] == b"\x6e\x90"
    profile = (16, 0x1021, 0xFFFF, True)
    flag = bits(126)
    for data in (b"\xff\x7e\xf8\x3f", b"\x00\x81"):
        packet = hdlc_body(data)
        wire = flag + stuff_ones(packet) + flag
        await b.boot(image("hdlc_tx"), idle=1, tx=data, crc=profile)
        line = []
        for _ in range(48 * (len(wire) + 4)):
            await b.tick()
            line.append(b.out if b.oe else 1)
        start = line.index(0)
        assert line[start : start + len(wire) * 48] == list(wave(wire, 48))
        assert all(line[start + len(wire) * 48 :])
        await b.check()
        for fault in (0, 1, 2):
            inner = stuff_ones(packet[:-1] + bytes([packet[-1] ^ (fault == 1)]))
            if fault == 2:
                inner = inner[:4] + [0] + [1] * 7 + [0]
            await b.boot(image("hdlc_rx"), idle=1, own=0, crc=profile)
            await b.wait(48)
            for x in flag + inner + flag:
                await b.wait(48, x)
            await b.wait(96, 1)
            await b.check(bool(fault))
            assert await b.pop() == bytes([fault])
            if not fault:
                assert await b.fetch(len(packet)) == list(packet)


async def clocked(b, peer, clocks=4000):
    """Peer yields its drive for a low phase, consumes resolved rising edges."""
    drive = next(peer)
    prev = last = 0
    n = 0
    for _ in range(clocks):
        pins = (b.out & b.oe) | (drive & ~b.oe)
        clk = pins & 1
        if clk and not prev:
            assert b.oe & 1 and not ((pins ^ last) & 0xFE)
            n += 1
            try:
                pending = peer.send((pins, b.oe))
            except StopIteration as done:
                # Require the final falling edge and no trailing clocks.
                falls = 0
                for _ in range(100):
                    await b.tick(pins)
                    falls += int(b.out & 1 == 0)
                    assert not (falls and b.out & 1)
                assert falls
                return done.value
        elif prev and not clk:
            drive = pending
        prev, last = clk, pins
        await b.tick(pins)
    raise AssertionError(f"stalled after {n} rising edges")


def swd_target(ack, value, corrupt):
    header = []
    for _ in range(8):
        pins, oe = yield 2
        assert not (pins & oe & 2)
        header.append(pins >> 1)
    assert header[0] == header[7] == 1 and header[6] == 0 and sum(header[1:6]) % 2 == 0
    req = little(header[1:5])
    for level in [1, *bits(ack, 3)]:
        pins, oe = yield level << 1
        assert oe == 1
    received = None
    if ack == 1 and header[2]:
        for level in [*bits(value, 32), (value.bit_count() & 1) ^ corrupt]:
            pins, oe = yield level << 1
            assert oe == 1
    pins, oe = yield 2
    assert oe == 1
    if ack == 1 and not header[2]:
        payload = []
        for _ in range(33):
            pins, oe = yield 2
            assert not (pins & oe & 2)
            payload.append(pins >> 1)
        assert sum(payload) % 2 == 0
        received = little(payload[:-1])
    pins, oe = yield 2
    assert oe == 3 and pins == 1
    return req, received


async def swd(b):
    for req, ack, bad in [
        (2, 1, 0),
        (15, 1, 0),
        (0, 1, 0),
        (9, 1, 0),
        (1, 1, 0),
        (6, 2, 0),
        (13, 4, 0),
        (7, 1, 1),
    ]:
        value = 0x92345678 ^ req
        payload = value.to_bytes(4, "little")
        await b.boot(
            image("swd_master"), idle=2, own=3, tx=[req], mem=[] if req & 2 else payload
        )
        decoded, write = await clocked(b, swd_target(ack, value, bad))
        assert decoded == req
        await b.check(ack != 1 or bad)
        assert await b.pop() == bytes([ack | bad << 3])
        if ack == 1 and req & 2 and not bad:
            assert await b.fetch(4) == list(payload)
        if ack == 1 and not req & 2:
            assert write == value


def tap(idcode, user):
    # State transitions indexed by TMS. Begin in an arbitrary non-reset state.
    fsm = [
        (1, 0),
        (1, 2),
        (3, 9),
        (4, 5),
        (4, 5),
        (6, 8),
        (6, 7),
        (4, 8),
        (1, 2),
        (10, 0),
        (11, 12),
        (11, 12),
        (13, 15),
        (13, 14),
        (11, 15),
        (1, 2),
    ]
    state, ir, reg = 6, 1, 0
    updates, shifts = [], 0
    reset_seen = False
    while True:
        pins, oe = yield ((reg & 1) << 3 if state in (4, 11) else 0)
        assert oe == 7
        tms, tdi = (pins >> 1) & 1, (pins >> 2) & 1
        if state == 0:
            ir, reset_seen = 1, True
        if state == 10:
            reg, shifts = 1, 0
        if state == 3:
            assert ir in (1, 9)
            reg, shifts = (idcode if ir == 1 else user), 0
        if state in (4, 11):
            width = 4 if state == 11 else 32 if ir == 1 else 16
            reg = (reg >> 1) | (tdi << (width - 1))
            shifts += 1
        if state == 15 and reset_seen:
            assert shifts == 4
            ir = reg
        if state == 8 and reset_seen:
            updates.append((ir, shifts, reg))
        state = fsm[state][tms]
        if len(updates) == 2 and state == 1:
            return updates


async def jtag(b):
    await b.boot(image("jtag_tap_master"), own=7, tx=[1, 9, 0x5A, 0xC3])
    assert await clocked(b, tap(0x4BA00477, 0xF291)) == [(1, 32, 0), (9, 16, 0xC35A)]
    await b.check()
    assert await b.pop() == bytes.fromhex("77 04 a0 4b")
    assert await b.fetch(2) == [0x91, 0xF2]


def phy(bank):
    fields = []
    for _ in range(46):
        pins, oe = yield 2
        assert oe == 3
        fields.append(pins >> 1)
    assert fields[:34] == [1] * 32 + [0, 1]
    op = number(fields[34:36])
    key = (number(fields[36:41]), number(fields[41:]))
    if op == 1:
        payload = []
        for _ in range(18):
            pins, oe = yield 2
            assert oe == 3
            payload.append(pins >> 1)
        assert payload[:2] == [1, 0]
        bank[key] = number(payload[2:])
    else:
        assert op == 2
        for x in [1, 0] + msb(bank[key], 16) if key in bank else [1, 1]:
            pins, oe = yield x << 1
            assert oe == 1
    return op, key


async def mdio(b):
    bank = {(1, 2): 0x2001}
    for op, addr, reg in [(1, 17, 30), (2, 17, 30), (2, 1, 2), (2, 4, 31)]:
        await b.boot(
            image("mdio_master"), own=3, idle=2, tx=[op, addr, reg], mem=[0xA05F]
        )
        key = (addr, reg)
        assert await clocked(b, phy(bank)) == (op, key)
        assert bank[17, 30] == 0xA05F and b.oe == 1
        await b.check(key not in bank)
        expected = bank[key].to_bytes(2, "big") if op == 2 and key in bank else b""
        assert await b.pop() == expected


async def ps2(b):
    for bad in (False, True):
        await b.boot(image("ps2_host"), idle=3, own=3)
        symbol = bits(0x83)
        await b.wait(400)
        for v in [0, *symbol, (1 - sum(symbol)) % 2 ^ bad, 1]:
            await b.wait(840, 1 | v << 1)
            await b.wait(1680, v << 1)
            await b.wait(840, 1 | v << 1)
            assert not b.oe
        await b.check(bad)
        assert await b.pop() == (b"" if bad else b"\x83")
    for nak in (0, 1):
        await b.boot(image("ps2_host"), idle=3, own=3, tx=[0xED])
        inhibit = 0
        for _ in range(12000):
            assert not b.out & b.oe
            if b.oe & 1:
                inhibit += 1
            elif inhibit:
                assert b.oe == 2 and inhibit >= 4800
                break
            await b.tick(3 ^ b.oe)
        else:
            raise AssertionError("no request to send")
        await b.wait(1600, 1)
        observed = []
        for i in range(11):
            for t in range(3360):
                assert b.oe in (0, 2) and not b.out & b.oe
                data = int(not b.oe) if i < 10 else nak
                if i >= 9 and t > 40:
                    assert not b.oe
                if t == 1680:
                    observed.append(data)
                await b.tick((data << 1) | (t >= 1680))
        await b.wait(64, 3)
        assert observed[:8] == bits(0xED) and sum(observed[:9]) % 2 == 1
        assert observed[-2:] == [1, nak]
        await b.check(bool(nak))


async def i2s(b):
    audio = [0x8000, 0x7FFF, 0xA501, 0x003E]
    await b.boot(image("i2s_tx"), image("i2s_rx"), own=7, mem=audio)
    rising, ws, sd = [], [], []
    prev = 0
    for t in range(3300):
        pins = b.oe & b.out
        if pins & 1 and not prev & 1:
            assert b.oe == 7 and (prev ^ pins) == 1
            rising.append(t)
            ws.append((pins >> 1) & 1)
            sd.append(pins >> 2)
        prev = pins
        await b.tick(pins)
    assert len(rising) == 65 and all(y - x == 48 for x, y in zip(rising, rising[1:]))
    assert ws == [(i // 16) % 2 for i in range(65)]
    assert [number(sd[i : i + 16]) for i in range(1, 65, 16)] == audio
    await b.check()
    assert await b.fetch(4, 16) == audio
    await b.boot(image("i2s_rx"), idle=2, own=0)
    await b.wait(32)
    for _ in range(20):  # WS fails to change on the last left bit
        await b.wait(24, 0)
        await b.wait(24, 1)
    await b.check(True)


def uart_decode(line, period, count, stop):
    pos = 0
    decoded = []
    for _ in range(count):
        frame = []
        for _ in range(9 + stop):
            chunk = line[pos : pos + period]
            assert len(chunk) == period and len(set(chunk)) == 1
            frame.append(chunk[period // 2])
            pos += period
        assert frame[0] == 0 and all(frame[9:])
        decoded.append(little(frame[1:9]))
    assert all(line[pos:])
    return decoded


async def lighting_bus(b, program, payload, size, period, stop, count):
    await b.boot(image(program), idle=1, tx=payload)
    line = []
    for _ in range(size):
        await b.tick()
        line.append(b.out if b.oe else 1)
    await b.check()
    first = line.index(0)
    rising = line.index(1, first)
    data = line.index(0, rising)
    return rising - first, data - rising, uart_decode(line[data:], period, count, stop)


async def lin(b):
    identifier, data = 0x01, [0xFF, 0x80, 0x96]
    low, high, frame = await lighting_bus(
        b, "lin_master", [identifier, *data], 195000, 2500, 1, 6
    )
    assert low >= 13 * 2500 and high >= 2500
    sync, pid, *body, checksum = frame
    assert sync == 0x55 and pid & 63 == identifier and body == data
    assert (pid & 0x57).bit_count() % 2 == 0 and (pid & 0xBA).bit_count() % 2 == 1
    total = pid + sum(body)
    assert total > 255 and checksum == 254 - (total - 1) % 255


async def dmx512(b):
    channels = [0, 255, 0x80, 0x55]
    low, high, slots = await lighting_bus(b, "dmx512_tx", channels, 18000, 192, 2, 5)
    assert low >= 92 * 48 and high >= 12 * 48
    assert slots == [0] + channels


def test_nec_real_time():
    asyncio.run(nec(Model(), 27000))


def test_inference_generalizes():
    for header, period in [(0x40, 53), (0xAE, 81), (0x00, 127)]:
        observed = []
        for body in ("55aa", "6969"):
            observed.extend(
                nrz(framed(f"{header:02x}" + body), period) + [1] * period * 14
            )
        prev, last = 1, -1
        raw = []
        for t, pin in enumerate(observed):
            if pin != prev:
                raw.append(((t - last - 1) << 16) | pin)
                prev, last = pin, t
        assert infer(raw) == (period, header)


def test_images():
    files = sorted(PROGRAMS.glob("*.asm"))
    assert len(files) >= 23
    for path in files:
        image(path.stem)
    image("dht_rx", START=222)


def test_onewire():
    asyncio.run(onewire(Model()))


def test_dht():
    asyncio.run(dht(Model()))


def test_flagship():
    asyncio.run(flagship(Model()))


def test_lin():
    asyncio.run(lin(Model()))


def test_ps2():
    asyncio.run(ps2(Model()))


def test_can20a():
    asyncio.run(can20a(Model()))


def test_swd():
    asyncio.run(swd(Model()))


def test_hdlc():
    asyncio.run(hdlc(Model()))


def test_nec():
    asyncio.run(nec(Model()))


def test_mdio():
    asyncio.run(mdio(Model()))


def test_manchester():
    asyncio.run(manchester(Model()))


def test_dmx512():
    asyncio.run(dmx512(Model()))


def test_i2s():
    asyncio.run(i2s(Model()))


def test_pulse_width():
    asyncio.run(pulse_width(Model()))


def test_ws2812b():
    asyncio.run(ws2812b(Model()))


def test_jtag():
    asyncio.run(jtag(Model()))
