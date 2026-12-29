# WireForge

**A dual-core protocol emulator for the Jane Street ASIC competition**  
Xio-Shark · Tiny Tapeout 8 × 4 · IHP SG13CMOS5L · 48 MHz · 4 KiB single-port SRAM

Load two programs. Send `92 A5` over UART. WireForge clocks a 16-bit SPI
transaction and returns `96 00` over UART without host intervention.
Load a different pair and the chip becomes an inline relay that can change
one sampled bit while recording both sides of the wire.

In the routed simulation, a **one-clock pulse at cycle 1415** changed
`D335FF50` to `D335EF50`. Moving the pulse one clock in either direction
left the frame intact. The trace captured the pulse in all three cases.

![Bridge exchange and three single-clock pulses aligned to the same receiver sample](docs/images/wireforge_mitm_timing.svg)

[Datasheet](docs/info.md) · [Architecture](docs/ARCHITECTURE.md) ·
[ISA v0.2](docs/ISA.md) · [Firmware](programs/README.md) ·
[Verification](docs/VERIFICATION.md) · [Formal](docs/FORMAL.md) ·
[Physical sign-off](docs/SIGNOFF.md)

## What stays fixed

Two 16-bit cores fetch from independent 512-word IHP SRAMs. Each has a
24-bit deadline timer. `XPUT` enqueues a word in one cycle and the peer
can consume it with `XGET` on the next clock. Shared logic provides four
events, a programmable CRC and a timestamped edge recorder.

The fixed Mode 0 management SPI port loads code and moves data. **Every
emulated wire protocol runs in firmware**, including the separate SPI
master and slave. A single 512 × 32 SRAM holds payloads and traces.
Its arbiter serves host words first, then capture through a four-entry
queue, then core 0 and core 1.

![Dual-core microarchitecture with three IHP SRAM banks](docs/images/wireforge_arch.svg)

## Eleven firmware images exercised at the pins

The two full gate-level runs loaded all eleven sources over SPI. Sizes
are assembled 16-bit words per core. Rates are nominal digital test
conditions. The [firmware guide](programs/README.md) gives ownership
masks, descriptors, wiring and limits.

| Image | Words | Routed functional test |
| --- | ---: | --- |
| [uart_tx](programs/uart_tx.asm) | 17 | 8N1, 417 or 48 clocks per bit |
| [uart_rx](programs/uart_rx.asm) | 31 | Nominal 115,200 baud and 1 Mbaud, ±1% RX skew |
| [spi_master](programs/spi_master.asm) | 49 | Modes 0–3 at 1, 2 and 4 MHz |
| [spi_slave](programs/spi_slave.asm) | 47 | Modes 0–3, 6/12/24 clocks per half-period |
| [i2c_master](programs/i2c_master.asm) | 78 | Repeated START, 197-clock stretch, three NACK sites |
| [usb_ls_tx](programs/usb_ls_tx.asm) | 91 | 1.5 Mbit/s packets, stuffing, CRC5/16 and EOP |
| [usb_ls_rx](programs/usb_ls_rx.asm) | 147 | Loopback, ±1.5% skew and bad CRC rejection |
| [bridge_uart_spi_c0](programs/bridge_uart_spi_c0.asm) | 54 | Pack two UART bytes and send the reply at 1 Mbaud |
| [bridge_uart_spi_c1](programs/bridge_uart_spi_c1.asm) | 30 | Four 16-bit exchanges in Mode 0 at 2 MHz |
| [mitm_relay_c0](programs/mitm_relay_c0.asm) | 51 | Relay and check custom CRC-8, record both sides |
| [mitm_glitch_c1](programs/mitm_glitch_c1.asm) | 8 | EVT0-triggered open-drain pulse, offsets 279/280/281 |

USB coverage stops at packets. The tests assume ideal digital levels.
Enumeration, electrical compliance and operation on a physical board
remain unverified.

## Evidence for the frozen design

**RTL freeze approved** for `m4_final-ngxkviv8`. Formal run `m4-gMnyN5az`
and GLS run `m4_final-W6Us2ROP` use the same routed implementation.
[Full output hashes and corner tables](docs/SIGNOFF.md) ·
[Machine-readable formal receipt](formal/result.json)

| Measurement | Result | Scope |
| --- | --- | --- |
| STA, 20.83 ns | Worst setup **+2.602642 ns**, hold **+0.066515 ns** | Three corners under sign-off constraints, zero setup/hold/cap/fanout/slew violations |
| Implementation | 27,982 standard cells, 1,418 rising-edge DFFs, 3 SRAMs | No falling-edge registers |
| Routing and GDS | 0 overflow, 0 detailed DRC and antenna violations | KLayout 328 rules, 0 markers |
| Netgen LVS | **MATCH** | DEF-extracted, hierarchical/black-box LVS |
| NL vs powered NL | 97,004 instances, 74,723 non-power port connections | 0 differences |
| [Metal4 grid](docs/images/wireforge_floorplan.svg) | 116 stripes, 58 per net | 41 custom + 17 regular per net, 9/9 SRAM terminals connected |
| Typical static IR drop | VPWR 0.147 mV, VGND 0.123 mV | Worst tile estimates |
| Offline TT Precheck | 10/10 | Hosted Precheck pending |
| Toolchain and RTL | 324 Python tests, 15/15 RTL | Icarus and cocotb for RTL |
| Differential | 2,081,600 clocks, 0 mismatches | 100 seeded program pairs |
| Mutation testing | 43/43 combined, 42/43 pins only | Each of Verilator and Icarus, `H04-cs-reset` survives pins only |
| Formal | 7 safety groups, 65/65 covers | BMC and unbounded induction, plus 650-step SPI replay |
| Gate equivalence | 1,418/1,418 next states, 364/364 observations | Reset and step, 0 unresolved |
| Baseline GLS | 7/7, 638,510 clocks | Pin lockstep subset |
| Full functional GLS | 15/15, 1,307,117 clocks **per mode** | Eight-worker and single-process runs, zero skips, no SDF |

**Board limits.** With zero minimum input delay, UIO-to-DMEM hold stays
positive but fast-corner UIO-to-flags slack reaches **−0.073426 ns**.
Use synchronized AUX inputs for asynchronous levels. Registered MISO
arrives at 3.359556 ns in the slow corner after its launching clock.
Start management SPI at **1 MHz** and measure before increasing it.
8 MHz is the ideal simulation ceiling. Official GitHub Actions, dynamic
SDF simulation and board validation remain separate acceptance steps.

## Two defects the model agreed with

- **[Step 643](docs/FORMAL.md#the-fault-that-differential-testing-missed).**
  SymbiYosys caught a host clear erasing a simultaneous ownership fault.
  Both RTL and model had the same priority error. Reset now wins first,
  followed by new causes, then clearing old state. The original
  [counterexample](formal/ownership.vcd.gz) and both replay branches are preserved.
- **[B-01](docs/VERIFICATION.md#b-01--contention-on-single-port-dmem).**
  An independent red-team test exposed a lost read bit and a dropped
  write during capture. The fix moved buffering to the recorder and
  registered MISO. The test driver uses 150 clocks between read headers.
  A legal 148-clock replay passed. The proof derives a conservative
  144-clock bound for capacity and timestamp integrity. An out-of-contract
  128-clock replay lost timestamp bits even with only four queued records.

## Reproduce locally

With Git, Python 3.10+, Make, Icarus, Verilator and the
[test dependencies](test/README.md) available, run from the repository root:

```sh
bash scripts/release_audit.sh
```

This checks the public file set, datasheet, links and artwork, lints the
RTL, reconstructs the formal receipt and runs the Python and RTL suites.
The [test guide](test/README.md) separates these checks from a fresh
physical build or gate simulation. To change a protocol, start with the
[assembler and RP2350 driver](tools/README.md).

## Authorship and licensing

AI tools assisted architecture, RTL, firmware, tests and writing. The
[engineering disclosure](docs/VERIFICATION.md#ai-assisted-engineering-disclosure)
explains how counterexamples, independent peers and gate checks were used
to challenge generated work. Design and documentation are available under
[Apache-2.0](LICENSE). See [third-party credits and adaptations](docs/VERIFICATION.md#third-party-licenses--attributions).
