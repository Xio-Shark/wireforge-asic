# WireForge V2-P3 · Reprogramming a frozen design

**All 16 challenges passed on the same frozen post-route netlist and both RTL simulators.** The two cores drove a strip of LEDs, transacted with a debugger, decoded stuffed frames and turned a captured wire format into an autonomous relay. Each test uses the [v0.3 ISA](ISA.md) and the Mode 0 management port. The largest new image occupies **101 of 512 words**. No HDL, core firmware, existing test, assembler, model or build rule changed in P3.

The [P2 manifest](../scripts/m5_v2.json) selects `m5_v2-wngI5hIV`. Its exported post-route `tt_um_xioshark_wireforge.v` has SHA-256
`355760909853ec1925964f623b26f5ccb91e42fa69c430ca0c549a14b71bf1ff`.
The frozen input inventory hashes to
`54f084f48f89621da45284da47b25b1fe68aa47cdc6ce7f56b7e19e7dacd75cb`.
All seven local Verilog sources, including `sram_bb.v`, and `pdn_cfg.tcl` match that inventory individually. The local `src/config.json` already included `CTS_SINK_CLUSTERING_SIZE=6` at P3 entry. The snapshot input predates that line and P2 applied the setting during implementation. P3 left both files alone and used the existing export.

<details>
<summary>Eight input hashes checked against the P2 inventory</summary>

```text
13a89126b778c82e5aafa40d900dc16b5e22b45fc86878f5d2de3d4aa97b9597  src/project.v
617effe309f2ff80debc3494cdbc7a263690664260284f67d37fa5cfed727426  src/sram_bb.v
36d7fd4592ac6fc3d38aa8d3ba4a80671cd07a391c787d82a6c12db7f227d021  src/wf_core.v
c97713c82a69d86dd0c75e2f8afd1b49b8910f7354cf226b753aa347b82b9fe7  src/wf_crc.v
e8c7a1389bb677da5a6a06a93f8b85e987ce0194b5e9389f957379dda4d73058  src/wf_dmem_cap.v
f6fa467412f7a3ed8438ee7972bad447afc9d19f0f7715c84c1dc53a87edcded  src/wf_fifo.v
de59b13cab02f938fa30e85c4a9e0437190821ba3cd01f83458cad4aa8915e68  src/wf_host_spi.v
73b46e84d805e0fc4228aeded7c6c6065b5a90b1cc50297d3a9326710b12d094  src/pdn_cfg.tcl
```

</details>

## Evidence

| Check | Observed result |
|---|---|
| Assemble → disassemble → reassemble, no raw words | 23/23 new and 11/11 original images identical |
| Python tool suite | 529 passed, including 510 pre-existing and 19 new tests |
| Pins only, fresh Icarus RTL build | `TESTS=16 PASS=16 FAIL=0 SKIP=0` |
| Pins only, fresh Verilator RTL build | `TESTS=16 PASS=16 FAIL=0 SKIP=0` |
| Frozen functional GLS | `GLS TESTS=16 PASS=16 FAIL=0 SKIP=0 images=23 clocks=2532455` |
| Original pins-only Verilator suite | `TESTS=20 PASS=20 FAIL=0 SKIP=0` |
| Existing formal evidence checked by `formal/check.py` | `m5_v2-zSiHUzhZ 16 SBY tasks, 70 covers, 364 observations, 1432 DFFs, ABC-free SAT 2/2 and both negative controls verified` |

The local gate receipt (`post_freeze_gls_summary.json`) records run `p3-BcHOY5X8` (417.872 s, eight workers), 34 input hashes and 62 SPI image loads. Each family's cycle count matched on all three simulators, totaling **2,532,455 clocks per simulator**. An independent readback check also reassembled every loaded variant and compared the actual wire bytes for all six flagship IMEM transfers.

The [wire peers](../tools/test_post_freeze.py) use their own framing, state machines, timing rules and checksum calculations. The [cocotb adapter](../test/test_post_freeze.py) drives the public inputs and samples the public outputs after each rising clock. Even the Python ISA model receives instructions via SPI. Peers never read a PC, register, FIFO or SRAM through an internal handle. They observe pads or issue documented host commands. A CRC failure must produce the expected status and IRQ without any architectural fault.

All rates below use the nominal 48 MHz clock. The simulator period is 20,830 ps. The default Icarus regression also passed 20/20 in an isolated copy. P3 covers **functional digital simulation** with ideal wiring, pull-ups and external peers. The earlier timing and equivalence work belongs to [P2 signoff](SIGNOFF.md). No SDF sweep, board measurement, standards certification or fabricated-silicon result is implied for these programs.

## Catalog and peer checks

The 27 entries comprise 16 post-freeze challenges and 11 original images. Seven new challenges use image pairs, giving **34 assembly files** in total. File names in the tables omit `.asm`. “Unknown” means specified for this exercise after the hardware freeze. The last entry deliberately extends the original inline demo. Only that exercise infers parameters from an unidentified input.

### 16 post-freeze challenges

All new images live under [programs/post_freeze](../programs/post_freeze/). Counts are 16-bit instructions **per image**, in the order shown. The final column includes the negative controls actually exercised. A dash indicates a positive waveform or state check only.

| # | Family and image(s) | Words | Independent peer and observations | Negative or boundary input |
|---|---|---:|---|---|
| 1 | [WS2812B](https://cdn-shop.adafruit.com/datasheets/WS2812B.pdf) · `ws2812b_tx` | 21 | Three RGB pixels reconstructed from 72 GRB pulses while SPI refills the four-byte FIFO. Every 60-clock cell has 19/41 or 38/22 high/low clocks. Final low exceeds 50 µs. | Black component, full scale, alternating bits |
| 2 | [DS18B20](https://www.analog.com/media/en/technical-documentation/data-sheets/ds18b20.pdf) · `onewire_master` | 57 | Slave checks open-drain reset, presence window, `CC BE` and all 72 read slots. Nine bytes in DMEM. Hardware CRC-8/MAXIM uses normal CSR polynomial `31`, seed zero, reflected. | Corrupt ninth byte, absent slave |
| 3 | [NEC IR](https://www.renesas.com/us/en/document/apn/1184-remote-control-ir-receiver-decoder) · `nec_ir_tx`, `nec_ir_rx` | 38, 57 | Envelope decoder and two-core loopback. Leader 16/8 units, 32 LSB-first bits with 1/1 or 1/3 mark/space, final mark. Address `34`, command `A2`. | Address and command inverses corrupted separately |
| 4 | [Manchester](https://onlinedocs.microchip.com/oxy/GUID-3A005322-7241-4A38-9889-70DEE3EF1259-en-US-3/GUID-717B7771-EAB8-42FF-B9B3-9F88A9897C7C.html) · `manchester_tx`, `manchester_rx` | 23, 30 | IEEE polarity, 1 rises at center. Independent half-cell decoder and dual-core loopback of `55 D5 F0 03`. RX reacquires each midpoint. | External source at −1.5%, nominal and +1.5%, missing midpoint |
| 5 | Synthetic pulse transcoder · `pw_codec_c0`, `pw_codec_c1` | 20, 19 | A uses 16/40 high in 72 clocks, MSB first. C0 timestamps edges. C1 inverts bytes and sends 12/28 high in 48 clocks, LSB first. No host clocks during conversion. | Python streams 00–FF including timer wrap. RTL/GLS use `00 FF 01 80 55 AA 7F FE`. |
| 6 | [CAN 2.0A](https://engweb.eng.wayne.edu/~ad5781/CANWeb/CAN_Spec_BOSCH.pdf) · `can20a_tx`, `can20a_rx` | 77, 101 | 500 kbit/s wired AND, SOF, 11-bit ID, RTR/IDE/r0 zero, DLC 0 and 8, dynamic complementary stuffing through CRC-15, delimiters, 96-clock ACK and seven EOF bits. Peer uses polynomial long division. | Missing ACK, bad CRC, bad stuffing, dominant EOF bit |
| 7 | [SWD](https://developer.arm.com/documentation/ddi0413/c/debug-access-port/sw-dp/overview-of-protocol-operation) · `swd_master` | 76 | Target decodes all eight request bits, checks release on turnaround and even parity on 32-bit DP/AP transfers in both directions. | WAIT, FAULT and bad read parity |
| 8 | [JTAG TAP](https://www.ti.com/lit/an/ssya002c/ssya002c.pdf) · `jtag_tap_master` | 64 | Independent 16-state TAP starts in Pause-DR. TMS reset, four-bit IR scans, IDCODE `4BA00477`, user DR reads `F291` while writing `C35A`. | — |
| 9 | [PS/2](https://www.infineon.com/dgdl/Infineon-PS2D_001-13681-Software+Module+Datasheets-v01_02-EN.pdf?fileId=8ac78c8c7d0d8da4017d0fab8b401c89) · `ps2_host` | 55 | Pulled-up CLK and DATA. Device clocks 11-bit input `83`, then a separate request-to-send fixture checks ≥100 µs inhibit, host `ED`, odd parity, stop and ACK. | Bad parity, missing ACK |
| 10 | [I²S](https://www.nxp.com/docs/en/user-manual/UM11732.pdf) · `i2s_tx`, `i2s_rx` | 36, 30 | 1 MHz BCLK. Monitor and second core decode two stereo pairs `8000 7FFF A501 003E` with WS leading each MSB by one BCLK. | Stuck word select |
| 11 | [LIN 2.x](https://www.lin-cia.org/fileadmin/microsites/lin-cia.org/resources/documents/LIN_2.2A.pdf) · `lin_master` | 62 | 19.2 kbaud. Slave checks 14-bit break, delimiter, `55`, protected ID `C1` from ID 1, three data octets, enhanced checksum including PID. | Multiple end-around carries |
| 12 | [HDLC](https://www.rfc-editor.org/rfc/rfc1662.html#section-5) · `hdlc_tx`, `hdlc_rx` | 36, 58 | 1 Mbit/s, LSB first, `7E` flags, zero after five ones through FCS. Reflected CCITT polynomial `1021`, seed `FFFF`, complemented low-byte-first FCS, good residue `F0B8`. | Embedded flag byte, corrupted FCS, seven-one abort |
| 13 | [Clause 22 MDIO](https://docs.nxp.com/bundle/AN14509/page/topics/mdio_interface.html) · `mdio_master` | 61 | PHY bank checks 32 ones, ST=01, read/write OP, 5+5 addresses, Z0/10 turnaround and 16 data bits. Write and read back `A05F` at PHY 17 register 30. | Missing PHY leaves turnaround high |
| 14 | [DHT](https://www.sparkfun.com/datasheets/Sensors/Temperature/DHT22.pdf) · `dht_rx` | 46 | DHT22 start, 80/80 µs response, 40 MSB-first bits, 27/70 µs highs sampled at 48 µs and modulo-256 sum. Raw sensor bytes retained. | Wrong sum, no response |
| 15 | [DMX512-A](https://onlinedocs.microchip.com/oxy/GUID-D6315DA4-4399-4D39-80F4-F1F66A173640-en-US-4/GUID-46D5720E-2D42-46A1-80A1-032BECE501E7.html) · `dmx512_tx` | 29 | Receiver checks break 100 µs, MAB 16 µs, start code zero and four 250 kbaud 8N2 slots at 192 clocks/bit. | Channels `00 FF 80 55` |
| 16 | Unknown NRZ · `mitm_relay_c0`, `mitm_glitch_c1` | 53, 8 | SRAM-only inference, hot load, two frames in one run, one-clock aligned tap and simultaneous capture. | Non-target header and ±1-clock tap displacement |

**Fixture limits.** The real NEC unit is 27,000 clocks or 562.5 µs. The Python model runs the full 9 ms / 4.5 ms leader and 562.5 / 1,687.5 µs spaces. Both RTL simulators and GLS set `TICK=96` for the same ratios. This is the IR envelope before carrier modulation. The Manchester frame is a custom payload with IEEE line coding. CAN and HDLC exercise TX and RX separately against external peers because the LFSR is shared. CAN uses CRC-15 polynomial `4599` and seed zero. The fixture covers single standard data frames with a common bit period. Multi-master arbitration loss, error confinement and retransmission are outside the test. SWD returns ACK status to the host for retry policy. The transceiver-facing protocols assume appropriate external electrical interfaces.

A separate Python model run also covered the longer DHT11 start (`START=222`, ≥18 ms), all 16 SWD request nibbles, 36 CAN TX/RX pairs covering DLC 0–8, and 256 single-byte HDLC RX payloads. These supplementary results are separate from the simulator counts.

### 11 original images

The [original programs](../programs/README.md) are unchanged. The [original protocol regression](../test/test_protocols.py) provides the peer checks below.

| # | Image | Words | Peer or check |
|---|---|---:|---|
| 17 | `uart_tx` | 17 | 8N1 waveform at two baud rates |
| 18 | `uart_rx` | 31 | External UART with ±1% skew |
| 19 | `spi_master` | 49 | Four modes, 1/2/4 MHz slave peer |
| 20 | `spi_slave` | 44 | Four modes, early CS release |
| 21 | `i2c_master` | 78 | Repeated START, stretching, NACK |
| 22 | `bridge_uart_spi_c0` | 54 | UART input, autonomous register transactions |
| 23 | `bridge_uart_spi_c1` | 30 | SPI register peer, idle boundary |
| 24 | `usb_ls_tx` | 91 | Low-speed tokens and data, NRZI and stuffing |
| 25 | `usb_ls_rx` | 147 | CRC5/16, bad CRC and ±1.5% skew |
| 26 | `mitm_relay_c0` | 52 | Single-frame CRC-8 relay and capture |
| 27 | `mitm_glitch_c1` | 8 | EVT0 tap, timing offsets and non-target control |

## Four acts on one powered tile

[Interactive 4-Act Waveform Explorer](demo/index.html) · [Lossless gate data](demo/trace_data.js) · [Relay](../programs/post_freeze/mitm_relay_c0.asm) · [Tap](../programs/post_freeze/mitm_glitch_c1.asm)

1. **Listen.** With both cores halted, the host writes `CAP_MASK=1` and arms capture with `WR_CTRL=20` (hex). The Mode 0 clock is 48 chip clocks per bit, nominally 1 MHz. Status `04 04 00 01` confirms two halted cores and armed capture. The recorder stores 42 transitions in 512×32 DMEM. The host retrieves them with `RD_DMEM` before reusing the memory. Python receives only these 42 words. It accumulates `(word >> 16) + 1` and takes the GCD of the inter-edge spans. The result is **64 clocks per bit**. After idle gaps it samples the eight cells following each start bit. Both observations give **D3**.
2. **Load.** The inferred period sets the relay deadline and sampling phase. The common header becomes the comparison constant. SPI commands `10` and `11` load the 53- and 8-word programs. The host grants UIO1 to core 0 and UIO2 to core 1, sets capture mask 7, configures CRC-8 with polynomial `9B` and seed `A7`, then releases both cores. No global or core reset separates discovery and this run.
3. **Relay.** UIO0 is the source. UIO1 and the UIO2 tap share a pulled-up downstream line. CS stays high throughout both frames. The relay forwards `D235FF0E` intact, then recognizes `D3` on the second frame and fires EVT0. At the receiver's sampling instant only, the tap pulls down a transmitted one. Both input CRCs pass. The downstream target changes from `D335FF50` to `D335EF50` with the original CRC byte still on the wire.
4. **Prove it from SRAM.** The relay arms capture once for the pair. After halt, SPI returns 70 records. The test compares every packed transition and timestamp to the actual pin sequence, then samples each line separately. The second start is at active clock 2,464, and the relay delay is 37 clocks. Cell 20 is sampled at `2464 + 37 + 20 × 64 + 32 = 3813`. The packed input changes from 7 to 1 there and back to 7 at 3,814. UIO0 remains high throughout that pulse.

| Tap offset | Low sample, active clock | Upstream, frame 2 | Downstream, frame 2 | Downstream, frame 1 |
|---|---:|---|---|---|
| −1 | 3,812 | D335FF50 | D335FF50 | D235FF0E |
| 0 | 3,813 | D335FF50 | **D335EF50** | D235FF0E |
| +1 | 3,814 | D335FF50 | D335FF50 | D235FF0E |

The two controls each start a separate run after the four acts. They move a real one-clock pulse off the center sample. The receiver model samples once per bit. No claim is made about analog filtering or oversampling. Inference assumes a clean integer-clock NRZ grid, idle high, a low start, MSB-first octets, a repeated header, sufficiently long frame gaps and enough transition diversity to expose the unit interval. It does not infer the CRC or assign semantic meaning to an arbitrary header.

### Reading the trace

The [generator](../scripts/build_demo_data.py) delta-encodes the clock and
packs all six original fields into one little-endian 32-bit value per row.
`python3 -B scripts/build_demo_data.py --check` restores the original JSON
byte stream from the published data alone, checks its digest, decodes
rising-edge SPI traffic and compares every DMEM burst and timestamp.
With the original P3 JSON present, omit `--check` to rebuild the data file.

The trace SHA-256 is `93e9e02f19024edfca09f48555882e6c366f7ec645218feda06705468adc1768`. Decoding SCLK, CS, MOSI and MISO from the pins recovers 44 SPI transactions, including four DMEM bursts of 42, 70, 70 and 70 words.

The JSON stores 308,297 clocks as 26,554 lossless change rows, including reset, discovery, all SPI transfers and the two controls. `act_starts` gives absolute clocks 0, 76,583, 135,775 and 140,607. Each `rows` entry uses `columns` order. Hold values until the next row's cycle, exclusive, or `cycles` for the final row. Inputs precede the rising edge and outputs follow it. Thus the tap OE asserted at absolute clock 139,587 drives the input sampled at 139,588. `trials[].events` and `tap` use clocks relative to `active_start`. For relay capture add 2 to the sum of elapsed intervals because the arm at active edge 4 sees pad sample 2. `decoded` lists upstream frames 1 and 2, then downstream frames 1 and 2.

```python
import json
from pathlib import Path

trace = json.loads(Path("artifacts/v2-p3/flagship_4act_trace.json").read_text())
rows = trace["rows"]
for i, (start, *pins) in enumerate(rows):
    end = rows[i+1][0] if i+1 < len(rows) else trace["cycles"]
    for clock in range(start, end):
        rst_n, ui, uio, uo, out, oe = pins
        if oe & 4:
            print(clock, "tap enabled")
```

## Where the design stops

### 1. Direct 10BASE-T and high-speed differential PHYs

The [IEEE 10BASE-T interpretation](https://ieee802.org/3/interp/interp-1-1196.pdf) specifies a 2.2–2.8 V peak differential signal, nominally about ±2.5 V. Two digital outputs do not provide a compliant line driver, isolation, termination, receiver thresholds or clock recovery. At 10 Mbit/s Manchester can reach 20 million transitions/s. Each 50 ns half-cell gives 2.4 core clocks. A sample at edge k reaches software at k+2. Even a three-clock sample-and-loop sequence observes only 16 million samples/s, slower than those half-cells. The two-flop pipeline accepts a sample every clock. Latency constrains turnaround, while software sets the effective sampling rate. A loop sampling at 16 MHz has an 8 MHz Nyquist frequency, below the 10 MHz fundamental of alternating half-cell levels. Use an external PHY.

### 2. Full USB enumeration, hubs and endpoints

The original low-speed packet pair fits in **91 + 147 = 238 words** at 32 clocks per bit. It implements NRZI, stuffing, token CRC5, data CRC16 and EOP. The two independent instruction stores have 421 and 365 words left. DMEM has 2,048 bytes and the current receiver already uses addresses 0–11 and 32–127. CRC configuration is shared and host-programmed.

Consider a [USB 2.0](https://www.usb.org/document-library/usb-20-specification) host provisioned for 127 addresses. A fixed allocation of three pipe records per address, each with just eight bytes for endpoint identity, interval, toggle, retry state, queue pointer and length, costs **127 × 3 × 8 = 3,048 bytes** before descriptors or hub state. A simple unrolled address dispatcher using `MOVI`, `CMP`, `BR Z` per address would take 381 words, bringing RX to 528 before a single handler. Those totals depend on the chosen implementation. Sparse tables and loops can support a smaller, restricted host. General descriptor parsing, hub control, scheduling, retries and endpoint state belong on the RP2350. The packet demo alone establishes none of those services.

### 3. Fast closed-loop slaves and wide buses

At 48 MHz each clock is 20.83 ns. Two input stages cost 41.67 ns from a sampled pad edge to use by the core. In the [SPI slave](../programs/spi_slave.asm), a waiting edge at k becomes visible at k+2. A timeout check at k+3 and a shift at k+4 leave two clocks to the opposite edge at 4 MHz (six clocks per half-period). At 6 MHz there are only four clocks, consuming all setup margin even before pad delay and asynchronous phase uncertainty. **4 MHz is the demonstrated operating point** for this loop. Other algorithms have different budgets.

At 12 Mbit/s a lane gets four clocks per bit. Above that, a closed-loop per-bit sample, decision, drive and loop no longer fit this budget. [100 Mbit/s RMII](https://www.ti.com/lit/pdf/snla076) transfers two bits every 20 ns on a 50 MHz reference, only 0.96 core clocks per transfer. A 25 MHz DDR lane has the same 20 ns edge interval. Independent synchronizers also give no simultaneous cross-lane sampling guarantee. Aggregate parallel throughput can exceed 12 Mbit/s in simpler open-loop uses. These particular interfaces need synchronous shift registers, SERDES or a dedicated bridge. Likewise `XPUT` accepts one word in one cycle and `XGET` can see it on the **next** clock. The transcoder eliminates host round trips while retaining that one clock of FIFO latency.

## Reproduce

Run from the repository root with the existing Python, cocotb and simulator environment. The normal Makefile continues to select the original suite. The last command needs SSH access to the configured build host, its archived P2 export, OSS CAD Suite and pinned IHP PDK.

```sh
export PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
pytest tools/ -q
make -C test SIM=icarus PROBES=0 COCOTB_TEST_MODULES=test_post_freeze
make -C test SIM=verilator PROBES=0 COCOTB_TEST_MODULES=test_post_freeze
make -C test SIM=verilator PROBES=0
python3 -B formal/check.py
scripts/dev172_post_freeze_gls.sh
```

The [GLS runner](../scripts/dev172_post_freeze_gls.sh) checks the frozen inputs and the original and copied netlists with `sha256sum -c`. It builds one isolated Icarus process per family, eight at a time by default, with `-DGL_TEST`, IHP cell models and checked SRAM models. It rejects skipped, missing, duplicate or failed cases, checks local inputs again and saves the two JSON files under `artifacts/v2-p3/`. Each load record includes the bank, defines, word count and SHA-256 of the big-endian instruction bytes. The receipt binds the trace by its own SHA-256. Generated evidence is local to the run under the repository's ignored `artifacts/` directory.
