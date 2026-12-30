# SPDX-License-Identifier: Apache-2.0
"""Encode the P3 gate trace or verify the published copy without private inputs."""
import argparse
import base64
import hashlib
import json
import math
import struct
from bisect import bisect_right
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "artifacts/v2-p3/flagship_4act_trace.json"
OUTPUT = ROOT / "docs/demo/trace_data.js"
TRACE_SHA = "93e9e02f19024edfca09f48555882e6c366f7ec645218feda06705468adc1768"
PREFIX = "const WF_TRACE="
# Little-endian uint32: delta, rst_n, ui_in, uio_in, uo_out, uio_out, uio_oe.
WIDTHS = (12, 1, 4, 3, 2, 6, 4)


def check(ok, why):
    if not ok:
        raise ValueError(why)


def compact(obj):
    return json.dumps(obj, separators=(",", ":"))


def pack(rows):
    buf = bytearray()
    last = 0
    for cycle, *pins in rows:
        value = offset = 0
        for field, width in zip([cycle - last, *pins], WIDTHS, strict=True):
            check(0 <= field < (1 << width), "trace field overflow")
            value |= field << offset
            offset += width
        buf.extend(struct.pack("<I", value))
        last = cycle
    return base64.b64encode(buf).decode()


def unpack(encoded):
    rows = []
    clock = 0
    for (value,) in struct.iter_unpack("<I", base64.b64decode(encoded, validate=True)):
        fields = []
        for width in WIDTHS:
            fields.append(value & ((1 << width) - 1))
            value >>= width
        clock += fields[0]
        rows.append([clock, *fields[1:]])
    return rows


def decode_spi(rows):
    """Sample MOSI and MISO on rising SCLK under CS_N, MSB first."""
    prev = rows[0][2]
    frames = []
    for c, _, ui, _, uo, _, _ in rows:
        if prev & 4 and not ui & 4:
            start, tx, rx, bits = c, bytearray(), bytearray(), 0
        if not (ui & 4 or prev & 1) and ui & 1:
            if bits % 8 == 0:
                tx.append(0)
                rx.append(0)
            tx[-1] = tx[-1] * 2 + (ui >> 1 & 1)
            rx[-1] = rx[-1] * 2 + (uo & 1)
            bits += 1
        if ui & 4 and not prev & 4:
            check(bits and bits % 8 == 0 and c - start in (bits * 48, bits * 6), "SPI framing")
            frames.append([start, c, tx.hex(), rx.hex()])
        prev = ui
    return frames


def check_frames(events, trial, period):
    """Recover both 32-bit frames on both wires from sampled pad transitions."""
    clocks = [c for c, _ in events]
    decoded = []
    for pin in (0, 1):
        # Idle high, one low start cell, 32 MSB-first cells and a high stop.
        after = 0
        for _ in range(2):
            start = next(c for c, pins in events if c >= after and not (pins >> pin & 1))
            center = start + period // 2
            bits = [events[bisect_right(clocks, center + i * period) - 1][1] >> pin & 1
                    for i in range(34)]
            check(bits[0] == 0 and bits[-1] == 1, "start/stop cells")
            decoded.append(f"{int(''.join(map(str, bits[1:-1])), 2):08x}")
            after = start + 34 * period
    check(decoded == trial["decoded"], "receiver bytes")
    check(center + 20 * period == trial["centre"], "downstream sample")


def validate(trace):
    freeze = json.loads((ROOT / "scripts/m5_v2.json").read_text())
    check(trace["snapshot"] == freeze["snapshot"] and trace["sha256"] == freeze["netlist"],
          "frozen netlist")
    check(hashlib.sha256((compact(trace) + "\n").encode()).hexdigest() == TRACE_SHA,
          "reconstructed P3 JSON hash")
    rows = trace["rows"]
    check(len(rows) == 26554 and trace["cycles"] == 308297, "trace population")
    _, load, relay, proof = trace["act_starts"]
    frames = decode_spi(rows)
    check(len(frames) == 44, "SPI population")
    loads = [(tx[:2], (len(tx) - 6) // 4) for start, _, tx, _ in frames
             if load <= start < relay and tx[:2] in ("10", "11")]
    check(loads == [("10", 53), ("11", 8)], "IMEM bursts")
    check(all(r for c, r, *_ in rows if load <= c < proof), "hot load reset")
    words = [trace["discovery"]["raw"], *(t["dmem"] for t in trace["trials"])]
    bursts = [[v for (v,) in struct.iter_unpack(">I", bytes.fromhex(rx[6:]))]
              for _, _, tx, rx in frames if tx.startswith("21")]
    check(bursts == words and list(map(len, words)) == [42, 70, 70, 70], "DMEM readback")
    edges = [(c, u) for (c, _, _, u, *_), prev in zip(rows[1:], rows) if u != prev[3]]
    discovery = [(c, u) for c, u in edges if c < load]
    spans = [(w >> 16) + 1 for w in words[0]]
    origin = discovery[0][0] - spans[0]
    elapsed = origin
    for word, edge in zip(words[0], discovery, strict=True):
        elapsed += (word >> 16) + 1
        check((elapsed, word & 7) == edge, "discovery alignment")
    period = math.gcd(*spans[1:])
    check(period == trace["discovery"]["period"], "inferred period")
    for trial in trace["trials"]:
        base = trial["active_start"]
        events = [[c - base, u] for c, u in edges if base <= c < base + proof - relay]
        elapsed = 2
        for word, event in zip(trial["dmem"], events, strict=True):
            elapsed += (word >> 16) + 1
            check([elapsed, word & 7] == event, "relay DMEM timestamp")
        check(events == trial["events"], "relay edges")
        check_frames(events, trial, period)
        check([c + 1 - base for c, *_, oe in rows if base <= c < trial["end"] and oe & 4]
              == [trial["tap"]] == [trial["centre"] + trial["shift"]], "tap timing")
    return frames, origin


def render(trace):
    frames, origin = validate(trace)
    payload = dict(trace_sha256=TRACE_SHA, row_count=len(trace["rows"]), frames=frames,
                   origin=origin, trace={**trace, "rows": pack(trace["rows"])})
    return PREFIX + compact(payload) + ";\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify without rewriting")
    args = parser.parse_args()
    if SOURCE.exists() or not args.check:
        raw = SOURCE.read_bytes()
        check(hashlib.sha256(raw).hexdigest() == TRACE_SHA, "source trace SHA-256")
        expected = render(json.loads(raw))
        if not args.check:
            OUTPUT.parent.mkdir(exist_ok=True)
            OUTPUT.write_text(expected, encoding="ascii")
        check(OUTPUT.read_bytes() == expected.encode(), "demo differs from gate trace")
    data = OUTPUT.read_text(encoding="ascii")
    trace = json.loads(data.removeprefix(PREFIX).removesuffix(";\n"))["trace"]
    trace["rows"] = unpack(trace["rows"])
    check(OUTPUT.read_bytes() == render(trace).encode(), "non-canonical demo or bad metadata")
    print(f"PASS trace SHA-256 {TRACE_SHA} | 308297 clocks, 26554 rows, 44 SPI frames, DMEM 42+70+70+70")


if __name__ == "__main__":
    main()
