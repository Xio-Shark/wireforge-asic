"""WireForge v0.3 stretch firmware. External peers use pin levels and clocks."""

from pathlib import Path

import pytest

import asm
import host_rp2350 as wf
from golden import GoldenModel
from test_toolchain import connect  # bit-level Mode 0 transport for the real host driver


PROGRAMS = Path(__file__).resolve().parents[1] / "programs"
IDLE = 0x0C
IMAGES = (
    "usb_ls_tx",
    "usb_ls_rx",
    "bridge_uart_spi_c0",
    "bridge_uart_spi_c1",
    "mitm_relay_c0",
    "mitm_glitch_c1",
)


def image(name, **defines):
    return asm.assemble((PROGRAMS / f"{name}.asm").read_text(), defines)


@pytest.mark.parametrize("name", IMAGES)
def test_image(name):
    words = image(name)
    assert 0 < len(words) <= 512
    assert asm.assemble(asm.disassemble(words)) == words


def device(*names, ownership=(0, 0)):
    chip = GoldenModel()
    chip.set_ownership(*ownership)
    for i, name in enumerate(names):
        words = image(name)
        chip.imem[i][: len(words)] = words
    return chip


def tick(chip, pins):
    # DL_SYNC clears FAULT_DL, so check every clock, even between packets.
    outputs = chip.step(IDLE, pins)
    for core in chip.cores:
        assert not core.faults, (chip.cycle, core.index, core.fault_pc, core.faults)
    return outputs


def bits(value, width=8):
    return [(value >> i) & 1 for i in range(width)]


def unpack(lsb_first):
    return sum(bit << i for i, bit in enumerate(lsb_first))


# USB 1.1, chapters 7 and 8. Values are UIO[1:0] = {D-, D+}.
J, K, SE0, SE1 = 2, 1, 0, 3
OUT, IN, SETUP = 0xE1, 0x69, 0x2D
DATA0, DATA1 = 0xC3, 0x4B
TOKENS = (OUT, IN, SETUP)
EOP = [SE0, SE0, J]


def usb_checksum(field, width):
    """MSB-first long division, independent of the model's reflected shift unit."""
    mask = (1 << width) - 1
    generator = {5: 0x25, 16: 0x18005}[width]
    dividend = mask << len(field)
    for i, bit in enumerate(field):
        dividend ^= bit << (len(field) + width - 1 - i)
    for i in reversed(range(len(field))):
        if dividend & (1 << (i + width)):
            dividend ^= generator << i
    return bits(dividend ^ mask, width)[::-1]


def usb_fields(pid, payload):
    if pid in TOKENS:
        assert 0 <= payload < 2048
        field = bits(payload, 11)
        width = 5
    else:
        assert pid in (DATA0, DATA1) and len(payload) <= 8
        field = [b for octet in payload for b in bits(octet)]
        width = 16
    return bits(0x80) + bits(pid) + field + usb_checksum(field, width)


def usb_encode(raw):
    line, ones, wire = J, 0, []
    for bit in raw:
        if not bit:
            line ^= 3
        wire.append(line)
        ones = ones + 1 if bit else 0
        if ones == 6:
            line ^= 3
            wire.append(line)
            ones = 0
    return wire + EOP


def usb_decode(wire):
    """Decode sampled symbols of a canonical low-speed token or data packet."""
    assert wire[-3:] == EOP
    prev, raw = J, []
    for symbol in wire[:-3]:
        assert symbol in (J, K)
        raw.append(int(prev == symbol))
        prev = symbol
    decoded, run = [], 0
    for bit in raw:
        if run == 6:
            assert not bit, "missing stuffed transition"
        else:
            decoded.append(bit)
        run = run + 1 if bit else 0
    assert run < 6 and decoded[:8] == bits(0x80)
    assert len(decoded) >= 32 and len(decoded) % 8 == 0
    pid = unpack(decoded[8:16])
    assert pid >> 4 == (pid & 15) ^ 15
    if pid in TOKENS:
        assert len(decoded) == 32
        payload = unpack(decoded[16:27])
        width = 5
    else:
        assert pid in (DATA0, DATA1) and len(decoded) <= 96
        payload = bytes(unpack(decoded[i : i + 8]) for i in range(16, len(decoded) - 16, 8))
        width = 16
    assert usb_checksum(decoded[16:-width], width) == decoded[-width:], "bad CRC"
    return pid, payload


def test_usb_if_vectors():
    # https://usb.org/sites/default/files/crcdes.pdf, bits in transmission order.
    assert usb_fields(OUT, 0x3A | 10 << 7)[-5:] == [1, 1, 1, 0, 0]
    assert usb_fields(IN, 0x70 | 4 << 7)[-5:] == [0, 1, 1, 1, 0]
    assert usb_fields(DATA0, bytes(range(4)))[-16:] == list(map(int, "1111011101011110"))
    assert usb_fields(DATA1, bytes.fromhex("23456789"))[-16:] == list(map(int, "0111000000111000"))
    assert usb_encode(bits(0x80))[:-3] == [K, J, K, J, K, J, K, K]


def usb_device(name, pid):
    chip = device(name, ownership=(3 if name == "usb_ls_tx" else 0, 0))
    width, poly = (5, 0x05) if pid in TOKENS else (16, 0x8005)
    chip.write_csr(wf.CRC_POLY_LO, poly)
    chip.write_csr(wf.CRC_INIT_LO, (1 << width) - 1)
    chip.write_csr(wf.CRC_CFG, 0x100 | (width - 1))
    return chip


def descriptor(pid, payload):
    return [pid, payload] if pid in TOKENS else [pid, len(payload), *payload]


PACKETS = [
    (OUT, 0x3A | 10 << 7),
    (IN, 0x70 | 4 << 7),
    (SETUP, 0),
    (IN, 0x7FF),
    (DATA0, b""),
    (DATA1, bytes.fromhex("23456789")),
    (DATA0, bytes(range(8))),
    (DATA1, b"\xff" * 8),
    (IN, 0x40C),
    (DATA0, b"\xf9"),  # exactly six ones at end of CRC
]


@pytest.mark.parametrize("pid,payload", PACKETS)
def test_usb_tx(pid, payload):
    chip = usb_device("usb_ls_tx", pid)
    words = descriptor(pid, payload)
    chip.dmem[: len(words)] = words
    chip.control(1)
    levels = []
    for _ in range(4000):
        _, out, oe = tick(chip, J)
        assert oe in (0, 3)
        if oe:
            levels.append(out)
        elif levels:
            break
    assert levels and not oe
    tick(chip, J)
    assert chip.cores[0].done and not chip.irq_sw_sticky
    expected = usb_encode(usb_fields(pid, payload))
    assert levels == [symbol for symbol in expected for _ in range(32)]
    assert usb_decode(levels[16::32]) == (pid, payload)


def receive(pid, wire, skew=0):
    chip = usb_device("usb_ls_rx", pid)
    chip.dmem[:] = [0xDEADBEEF] * 512
    chip.control(1)
    for _ in range(64):
        tick(chip, J)
    clocks = 32 / (1 + skew)
    for i, symbol in enumerate(wire):
        for _ in range(round((i + 1) * clocks) - round(i * clocks)):
            assert tick(chip, symbol)[2] == 0
    for _ in range(1024):
        if chip.cores[0].done:
            break
        tick(chip, J)
    assert chip.cores[0].done
    assert chip.dmem[12:32] == [0xDEADBEEF] * 20
    assert chip.dmem[128:] == [0xDEADBEEF] * (512 - 128)
    return chip


@pytest.mark.parametrize("pid,payload", PACKETS)
@pytest.mark.parametrize("skew", [-0.015, 0, 0.015])
def test_usb_rx(pid, payload, skew):
    wire = usb_encode(usb_fields(pid, payload))
    chip = receive(pid, wire, skew)
    assert list(chip.cores[0].rx) == [0] and not chip.irq_sw_sticky
    expected = descriptor(pid, payload)
    assert chip.dmem[: len(expected)] == expected
    assert chip.crc.state == (0x06 if pid in TOKENS else 0xB001)


@pytest.mark.parametrize("pid,payload", [(IN, 0x40C), (DATA0, b"\xff" * 8)])
def test_usb_pair_loaded_over_spi(pid, payload):
    # The receiver waits until EOP to take over the single shared CRC unit.
    chip = GoldenModel()
    host, _ = connect(chip)
    host.control(reset=3, clear_faults=True)
    host.set_ownership(3, 0)
    if pid in TOKENS:
        host.configure_crc(5, 0x05, 0x1F, True)
    else:
        host.configure_crc(16, 0x8005, 0xFFFF, True)
    host.load_imem(0, image("usb_ls_tx"))
    host.load_imem(1, image("usb_ls_rx"))
    words = descriptor(pid, payload)
    host.wr_dmem(0, words)
    host.control(run=3)
    line = []
    for _ in range(5000):
        _, out, oe = chip.outputs()
        if oe:
            assert oe == 3 and not chip.cores[1].oe
            line.append(out)
        tick(chip, out if oe else J)
        if all(c.done for c in chip.cores):
            break
    assert all(c.done for c in chip.cores)
    assert usb_decode(line[16::32]) == (pid, payload)
    assert host.pop_rx(1) == b"\x00" and not host.status()["irq_sw_sticky"]
    assert host.rd_dmem(0, len(words)) == words
    # Unlike the descriptor, the trailing bytes were never written by the host.
    raw = usb_fields(pid, payload)
    assert host.rd_dmem(len(words), 2) == [unpack(raw[-16:-8]), unpack(raw[-8:])]


@pytest.mark.parametrize("pid,payload", [(SETUP, 0x7FF), (DATA1, b"\xff" * 8)])
def test_usb_bad_crc(pid, payload):
    raw = usb_fields(pid, payload)
    raw[-1] ^= 1
    wire = usb_encode(raw)
    with pytest.raises(AssertionError, match="bad CRC"):
        usb_decode(wire)
    chip = receive(pid, wire)
    assert list(chip.cores[0].rx) == [2] and chip.irq_sw_sticky


@pytest.mark.parametrize(
    "fault,status",
    [
        ("sync", 1),
        ("pid", 1),
        ("partial", 1),
        ("oversize", 1),
        ("se1", 1),
        ("seven", 3),
        ("final_stuff", 3),
        ("short_se0", 4),
        ("no_j", 4),
    ],
)
def test_usb_bad_framing(fault, status):
    raw = usb_fields(DATA0, b"\xf9")
    if fault == "sync":
        raw[7] = 0
    elif fault == "pid":
        raw[15] ^= 1
    elif fault == "partial":
        raw.pop()
    elif fault == "oversize":
        raw = usb_fields(DATA0, bytes(8)) + [0] * 8
    wire = usb_encode(raw)
    if fault == "se1":
        wire[19] = SE1
    elif fault == "seven":
        wire[-4] = wire[-5]
    elif fault == "final_stuff":
        assert raw[-6:] == [1] * 6 and wire[-4] != wire[-5]
        del wire[-4]
    elif fault == "short_se0":
        del wire[-2]
    elif fault == "no_j":
        wire[-1] = K
    with pytest.raises(AssertionError):
        usb_decode(wire)
    chip = receive(DATA0, wire)
    assert list(chip.cores[0].rx) == [status] and chip.irq_sw_sticky


@pytest.mark.parametrize("words", [[0xFF, 1], [OUT, 0x800], [DATA1, 9]])
def test_usb_reject_descriptor_before_drive(words):
    chip = usb_device("usb_ls_tx", words[0])
    chip.dmem[:2] = words
    chip.control(1)
    for _ in range(100):
        assert tick(chip, J)[2] == 0
    assert chip.cores[0].done and chip.irq_sw_sticky


class RegisterSlave:
    """Mode 0 peer. Reply with status then the register value before any write."""

    def __init__(self):
        self.registers = {}
        self.transfers = []
        self.previous = 0x20
        self.miso = 0

    def observe(self, clock, out, oe):
        sclk, mosi, cs = 4, 8, 32
        pins = (out & oe) | (cs & ~oe)
        changed = self.previous ^ pins
        self.previous = pins
        assert not oe & ~0x2E
        if changed & cs:
            assert not pins & sclk and oe == 0x2E
            if pins & cs:
                assert len(self.edges) == 32 and len(self.received) == 16
                assert clock - self.edges[-1] == 12
                assert all(b - a == 12 for a, b in zip(self.edges, self.edges[1:]))
                value = unpack(self.received[8:][::-1])
                self.transfers.append((self.command, value))
                if self.command & 0x80:
                    self.registers[self.command & 127] = value
            else:
                self.start = clock
                self.edges, self.received = [], []
                self.response = bits(0x96)[::-1]
                self.miso = self.response[0]
            return
        if pins & cs:
            assert not pins & sclk
            return
        if pins & sclk:
            assert not changed & mosi
        if changed & sclk:
            self.edges.append(clock)
            if pins & sclk:
                assert clock - self.start >= 12
                self.received.append(int(bool(pins & mosi)))
                if len(self.received) == 8:
                    self.command = unpack(self.received[::-1])
                    self.response += bits(self.registers.get(self.command & 127, 0))[::-1]
            elif len(self.received) < 16:
                self.miso = self.response[len(self.received)]


def uart_frame(value, period=48, stop=1):
    symbols = [0, *bits(value), stop]
    return [
        bit
        for i, bit in enumerate(symbols)
        for _ in range(round((i + 1) * period) - round(i * period))
    ]


def bridge_exchange(chip, slave, request, expected, idle=64):
    tx, streams = [], []
    starts = []
    for rx in [1] * idle + request + [1] * 1600:
        _, out, oe = tick(chip, rx | slave.miso << 4)
        slave.observe(chip.cycle, out, oe)
        tx.append(int(not (oe & 2) or bool(out & 2)))
        streams.extend(chip.xputs)
        if not tx[-1] and (not starts or len(tx) - 1 >= starts[-1] + 480):
            starts.append(len(tx) - 1)
        if len(starts) == 2 and len(tx) == starts[1] + 480:
            break  # the next request may start immediately after the stop bit
    if expected is None:
        assert all(tx) and not streams
        return
    command, value = slave.transfers[-1]
    assert streams == [(1, command << 8 | value), (0, 0x9600 | expected)]
    assert len(starts) == 2 and starts[0] >= idle + len(request)
    for start, byte in zip(starts, (0x96, expected)):
        assert tx[start : start + 480] == uart_frame(byte)


@pytest.mark.parametrize("idle", range(4090, 4111))
@pytest.mark.parametrize("period", [47.52, 48, 48.48])
@pytest.mark.parametrize("command,value", [(0x03, 0x03), (0x92, 0xA5)])
def test_bridge_idle_boundary(idle, period, command, value):
    chip = device("bridge_uart_spi_c0", "bridge_uart_spi_c1", ownership=(2, 0x2C))
    slave = RegisterSlave()
    chip.control(3)
    request = uart_frame(command, period) + uart_frame(value, period)
    bridge_exchange(chip, slave, request, 0, idle)
    assert slave.transfers == [(command, value)]
    assert slave.registers == ({0x12: 0xA5} if command == 0x92 else {})
    assert not chip.irq_sw_sticky


@pytest.mark.parametrize("period", [47.52, 48, 48.48])
def test_zero_host_bridge(period):
    chip = device("bridge_uart_spi_c0", "bridge_uart_spi_c1", ownership=(2, 0x2C))
    slave = RegisterSlave()
    chip.control(3)
    requests = [(0x92, 0xA5), (0xFF, 0x81), (0x12, 0), (0x92, 0xFF), (0x7F, 0), (0x12, 0)]
    for (command, value), expected in zip(requests, [0, 0, 0xA5, 0xA5, 0x81, 0xFF]):
        request = uart_frame(command, period) + uart_frame(value, period)
        bridge_exchange(chip, slave, request, expected, idle=0 if slave.transfers else 64)
    assert slave.transfers == requests
    assert slave.registers == {0x12: 0xFF, 0x7F: 0x81}
    assert not chip.irq_sw_sticky
    assert all(c.run and not c.tx and not c.rx and not c.xrx for c in chip.cores)


@pytest.mark.parametrize(
    "invalid",
    [
        [0] * 4,
        uart_frame(0x90),
        uart_frame(0x90) + uart_frame(0xFF, stop=0),
    ],
)
def test_bridge_discards_incomplete_request_and_recovers(invalid):
    chip = device("bridge_uart_spi_c0", "bridge_uart_spi_c1", ownership=(2, 0x2C))
    slave = RegisterSlave()
    chip.control(3)
    bridge_exchange(chip, slave, invalid, None)
    assert not slave.transfers and chip.irq_sw_sticky
    bridge_exchange(chip, slave, uart_frame(0x80) + uart_frame(0x37), 0)
    assert slave.transfers == [(0x80, 0x37)]


def frame_crc(data):
    state = 0xA7
    for octet in data:
        state ^= octet
        for _ in range(8):
            state = ((state << 1) ^ (0x9B if state & 0x80 else 0)) & 255
    return state


def capture_trace(host, port):
    status = host.status()
    assert all(c["done"] and not c["faults"] for c in status["cores"])
    assert not status["cap_armed"] and not status["cap_full"]
    count = host.rd_csr(wf.DBG_CAP_CNT)
    assert 0 < count < 512
    records = host.rd_dmem(0, count)
    assert port.frames[-1] == b"\x21\0\0" + bytes(4 * count)
    elapsed, trace = 0, []
    for word in records:
        elapsed += (word >> 16) + 1  # delta counts intervening non-edge clocks
        trace.append((elapsed, word & 0xFFFF))
    return trace


@pytest.mark.parametrize("period", [63.36, 64.0, 64.125, 64.64])
@pytest.mark.parametrize(
    "header,last,bad_crc,shift",
    [
        (0xD3, 0xFF, False, 0),
        (0xD3, 0xFF, False, -1),
        (0xD3, 0xFF, False, 1),
        (0xD3, 0x10, False, 0),
        (0xD2, 0xFF, False, 0),
        (0xD3, 0xEF, False, 0),
        (0xD2, 0xFF, True, 0),
    ],
)
def test_inline_relay_capture(header, last, bad_crc, shift, period):
    chip = device("mitm_relay_c0", ownership=(2, 4))
    host, port = connect(chip)
    overrides = {"OFFSET": 279 + shift} if shift else {}
    host.load_imem(1, image("mitm_glitch_c1", **overrides))
    host.configure_crc(8, 0x9B, 0xA7)
    host.configure_capture(7)
    body = bytes([header, 0x35, last])
    frame = body + bytes([frame_crc(body) ^ bad_crc])
    symbols = [0] + [b for byte in frame for b in bits(byte)[::-1]] + [1]
    start = 96
    upstream = [1] * start + [
        b for i, b in enumerate(symbols)
        for _ in range(round((i + 1) * period) - round(i * period))
    ] + [1] * 2000
    downstream, events, tap, consumed = [], [], [], []
    chip.control(3)
    for t, source in enumerate(upstream):
        _, out, oe = chip.outputs()
        assert not out & oe and not oe & ~6  # neither tap ever drives high
        level = int(not (oe & 6))
        downstream.append(level)
        if oe & 4:
            tap.append(t)
        previous = chip.events
        tick(chip, source | level * 6)
        if chip.event_pulse & 1:
            events.append(t)
        if previous & 1 and not chip.events & 1:
            consumed.append(t)

    # Feedback sees the output register on the following edge.
    selected = header == 0xD3
    trigger = start + 16 * 64 + 41
    assert events == ([trigger] if selected else [])
    assert consumed == [t + 1 for t in events]
    first = start + 37
    target = first + 20 * 64 + 32 + shift
    assert tap == ([target] if selected else [])
    expected = [1] * first + [b for b in symbols for _ in range(64)]
    expected += [1] * (len(upstream) - len(expected))
    if selected:
        expected[target] = 0
    assert downstream == expected

    # Independent device samples the resolved wire, using its own start detector.
    origin = downstream.index(0)
    samples = downstream[origin + 32 : origin + 34 * 64 : 64]
    assert samples[0] == 0 and samples[-1] == 1
    received = bytes(unpack(samples[i : i + 8][::-1]) for i in (1, 9, 17, 25))
    pulse_on_high = selected and bool(last & 0x10)
    flipped = pulse_on_high and shift == 0
    assert received == frame[:2] + bytes([last ^ (0x10 if flipped else 0), frame[3]])
    assert (frame_crc(received[:-1]) != received[-1]) == (flipped or bad_crc)
    assert chip.irq_sw_sticky == bad_crc and host.pop_rx(0) == bytes([bad_crc])

    # Compare every normal edge and both edges of the one-clock disturbance
    # to the predicted timeline, including the first delta from CAP_CTL.
    packed = [source | bus * 6 for source, bus in zip(upstream, expected)]
    arm = 4 - 2  # CAP_CTL at clock 4 consumes pad sample 2.
    transitions = [
        (t - arm, packed[t]) for t in range(arm + 1, len(packed)) if packed[t] != packed[t - 1]
    ]
    trace = capture_trace(host, port)
    assert trace == transitions
    if pulse_on_high:
        assert [(t + arm, pins) for t, pins in trace if target <= t + arm <= target + 1] == [
            (target, upstream[target]),
            (target + 1, upstream[target] | 6),
        ]


def test_relay_no_frame_and_stale_event():
    chip = device("mitm_relay_c0", "mitm_glitch_c1", ownership=(2, 4))
    chip.write_csr(wf.CAP_MASK, 7)
    chip.events = 1  # a previous run left EVT0 set across core reset
    chip.control(3)
    for _ in range(4200):
        assert tick(chip, 7)[2] == 0
    assert all(c.done for c in chip.cores)
    assert not chip.events and chip.irq_sw_sticky
    assert list(chip.cores[0].rx) == [1]
    assert chip.read_csr(wf.DBG_CAP_CNT) == 0
