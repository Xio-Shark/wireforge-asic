# WireForge architecture

**One program owns the timing of each side of a link.** A UART receiver
cannot stop sampling while an SPI peripheral shifts its reply. WireForge
gives each side its own instruction SRAM and deadline timer. A word crosses
between the cores through a FIFO. Neither core needs a host round trip.

![Two cores, three single-port memories, fixed management SPI and programmable pins](images/wireforge_arch.svg)

The [top level](../src/project.v) connects two instances of the same
[16-bit core](../src/wf_core.v). All emulated protocols run entirely in
firmware. The only fixed protocol interface is a separate Mode 0 management
SPI slave. It can load a halted core, change configuration, inspect status
and move data. Protocol SPI on UIO has its own firmware-defined timing and
can use any of the four modes.

## Input timing on the frozen tile

The [V2 snapshot](SIGNOFF.md) `m5_v2-wngI5hIV` uses 1,432 rising-edge DFFs
and [ISA v0.3](ISA.md). All 16 inputs have unconditional 2-FF synchronizers.
`ui_in[7:0]` enters `host.sync1_q` then `host.sync2_q`. The UIO bank goes
through `uio_sync1_q` and `uio_sync2_q`. Each first-stage Q feeds only its
matching second stage. A pad sampled at k reaches the second stage at k+1
and is consumed at k+2. The host uses two consecutive synchronized
deselected samples to qualify a fresh frame. SYS_CFG bits 3:0 always read zero.
Independent chains impose no cross-bit coherence guarantee.

## From an instruction to a pin

The synchronous output of each 512 × 16 IMEM doubles as the execute-stage
instruction. A held word preserves EX during stalls. A taken branch costs
a refill clock, so the inner loop can often do useful work between pin
updates. Four 16-bit registers serve as shift registers, counters or data.
The [ISA](ISA.md) specifies every latency and flag effect.

For example, [UART TX](../programs/uart_tx.asm) loads a period of 48 clocks,
synchronizes the deadline and drives the start bit. Between data bits the
core can shift the byte and decrement the loop counter. `WAIT_DL` advances
the deadline from its previous target. A late loop raises `FAULT_DL` and
resynchronizes from the current counter. A stall still consumes time while
the core is active.

- **Streams.** Each direction has a [four-word FIFO](../src/wf_fifo.v).
  `XPUT` enqueues in one clock. A peer `XGET` can take the word on the next
  clock. Both check pre-edge occupancy. At full occupancy a simultaneous
  pop cannot rescue a push. At empty occupancy there is no same-edge bypass.
- **Events.** Both cores can observe the same latched event. A new set
  takes priority over a concurrent clear. A matching capture sample sets
  EVT3 even if the SRAM port is busy.
- **CRC.** The [shared engine](../src/wf_crc.v) accepts one bit per update,
  with width 1–32, polynomial, seed and reflection selected by the host.
  Reads see the old state. Core 0 wins simultaneous updates. In the
  USB loopback, RX defers checksum processing until TX finishes.
- **Pins.** Core 0 wins overlapping assignments. The ownership masks
  gate outputs and enables. An unauthorized UIO drive sets `FAULT_OWN`.
  The first sampled reset releases UIO and deasserts IRQ_N. Initialize
  SRAM before use. See the [datasheet](info.md) for input timing.

## Two experiments with the same datapath

![Bridge transaction and three captured open-drain pulses aligned to clock 1445](images/wireforge_mitm_timing.svg)

**Bridge.** With both cores running, [core 0](../programs/bridge_uart_spi_c0.asm)
packs two 1 Mbaud UART bytes into one word. [Core 1](../programs/bridge_uart_spi_c1.asm)
holds chip select across 16 bits at 2 MHz and returns the sampled word.
The test peer replies with its previous register value. The first write
`92 A5` returns `96 00`. Reading with `12 00` then returns `96 A5`.
The host stays idle throughout the exchange. Wait for a reply before
sending the next request.

**Inline injection.** A different pair of images implements a custom,
MSB-first link. The [relay](../programs/mitm_relay_c0.asm) receives UIO0,
repeats it on UIO1 and verifies the upstream CRC-8. A header of `D3`
causes EVT0 after the first payload byte. The [tap](../programs/mitm_glitch_c1.asm)
consumes the event on the next clock and pulls UIO2 low for one clock.
UIO1 and UIO2 share a pulled-up node. Both drivers use open drain.

The single-frame test starts at active clock 96. Center sampling and
retiming move the downstream start to 133. With `OFFSET=279` the receiver
samples cell 20 at `133 + 20 × 64 + 32 = 1445`. It sees `EF` in place of
`FF` while the original CRC remains `50`. Offsets 278 and 280 preserve
the byte. The [measurements](VERIFICATION.md#one-clock-on-the-wire) use
ideal digital feedback. Actual pulse recovery depends on the receiver.

The [four-act explorer](demo/index.html) uses a different pair of images.
After a non-target frame the second input starts at 2464. Its downstream
sample is at `2464 + 37 + 20 × 64 + 32 = 3813`. Both frames fit in one
70-record capture. The [catalog](FLEXIBILITY.md) gives all 27 entries,
34 firmware images and the limits of the post-freeze challenges.

## Why the queue belongs on capture

The host cannot delay the next SPI bit. Capture cannot resample a past
edge. Only the SRAM **write** can wait. The [arbiter](../src/wf_dmem_cap.v)
grants each valid host word immediately, then serves capture, core 0 and
core 1 in that order. A core that loses arbitration stalls. A granted core
access completes on its next active clock. There is no fairness guarantee
under sustained higher-priority traffic.

| On a shared clock | Result |
| --- | --- |
| Host request and new edge | The host gets DMEM. Capture advances its count, timestamp and trigger immediately. |
| Waiting record and new edge without host traffic | Retire the oldest record and accept its replacement, even at occupancy four. |
| Host read hits a pending record | Forward the pre-edge word. A sample arriving on that edge is visible on a subsequent request. |
| Host write hits a pending or arriving record | Mark it superseded. It can neither bypass nor overwrite the newer host value. |
| STOP or sample 512 | Stop sampling and drain pending records. RE-ARM starts a new epoch and discards the old queue. |

The trace uses 32 bits per edge in DMEM. The four slots each store 12 pin
bits and two low delta bits. One register holds the high 14 bits for the
head. The [proof](FORMAL.md#why-four-slots-preserve-time) derives a
144-clock request spacing bound from SPI timing. It covers the entire
512-record epoch, including the case of an edge on every clock.

## Three single-port memories on the bottom edge

![Scaled die outline with all 116 Metal4 stripes and two equal channels](images/wireforge_floorplan.svg)

The drawing uses the final DEF `SPECIALNETS` centerlines and widths,
[placement configuration](../src/config.json) and LEF footprints.
Coordinates are lower-left corners in micrometres. FS mirrors each macro
about its horizontal axis. The arrangement is symmetric about the DMEM
centerline, with unequal die-edge margins.

| Bank | Capacity | Origin (µm) | Width × height (µm) | Custom VPWR / VGND pairs |
| --- | --- | --- | --- | ---: |
| imem0 | 512 × 16 | (3.36, 3.78) | 236.80 × 191.34 | 11 |
| dmem | 512 × 32 | (632.80, 3.78) | 416.64 × 191.34 | 19 |
| imem1 | 512 × 16 | (1442.08, 3.78) | 236.80 × 191.34 | 11 |

Both channels measure 392.64 µm between LEF outlines. The 44.96 µm
base grid leaves 17 regular stripes per net after macro alignment.
The 41 custom stripes per net land on SRAM power columns. The
[physical report](SIGNOFF.md) traces connectivity through extension,
geometry checks and the final nine SRAM terminals.
